import copy
import json
import pytest
from nfl_receiving_efficiency_transfer import evaluate, forecast, replay, SPECS


def fixture():
    return {str(year):[dict(id=f'00-{i:07d}',position=pos,team='KC' if i%2 else 'BUF',
        traded=False,t=40+i,r=25+i,y=200+i*10,a=180+i*12,w=10)
        for i,pos in enumerate(('RB','WR','TE')*6)] for year in (2023,2024,2025,2026)}


def test_constant_seasons_favor_no_shrinkage():
    a=evaluate(fixture())
    assert a['research_only']
    for k in SPECS:
        r=a['result'][k]
        assert r['fit']==0
        assert r['train_n']==36
        assert r['test']['frozen']['mae']==0


def test_evaluation_cannot_change_fit():
    a=fixture()
    before=evaluate(a)
    for row in a['2026']:
        row.update(y=900,a=1200,r=20)
    after=evaluate(a)
    for k in SPECS:
        assert before['result'][k]['fit']==after['result'][k]['fit']
        assert before['result'][k]['train_mae']==after['result'][k]['train_mae']


def test_rate_shrinkage():
    row=dict(prior_n=25,prior=10,pos_mean=5)
    assert forecast(row,25)==7.5
    assert forecast(row,None)==5
    assert forecast(row,0)==10


def test_exact_replay_and_tampering(tmp_path):
    a=fixture()
    p=tmp_path/'archive.json'
    result=evaluate(a)['result']
    p.write_text(json.dumps(dict(seasons=a,result=result)))
    assert replay(p)['archived_results_matched']
    result['catch_rate']['test']['raw']['mae']=1
    p.write_text(json.dumps(dict(seasons=a,result=result)))
    with pytest.raises(ValueError,match='Archive mismatch'):
        replay(p)


@pytest.mark.parametrize('problem',['duplicate','bad_catches','noninteger','bad_position','missing_season','missing_team','zero_catch_yards'])
def test_invalid_archive(problem):
    a=fixture()
    row=a['2025'][0]
    if problem=='duplicate': a['2025'].append(copy.copy(row))
    elif problem=='bad_catches': row['r']=100
    elif problem=='noninteger': row['t']=40.5
    elif problem=='bad_position': row['position']='QB'
    elif problem=='missing_season': del a['2024']
    elif problem=='missing_team': row['team']=''
    else: row['r']=0
    with pytest.raises(ValueError):
        evaluate(a)


def test_explicit_zero_and_missing_player_not_imputed():
    a=fixture()
    a['2026'][0].update(t=0,r=0,y=0,a=0)
    a['2026'].pop(1)
    result=evaluate(a)['result']
    assert result['yards_per_target']['test']['raw']['n']==16
