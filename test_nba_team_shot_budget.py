import pytest
from nba_team_shot_budget import build,evaluate,score


def records():
    rows=[]
    for d in range(1,9):
        for team in ('AAA','BBB'):
            for i in range(5):
                rows.append(dict(game_date=f'2026-11-{d:02}',game='AAA@BBB',team=team,
                    nba_id=str(i+(0 if team=='AAA' else 10)),source='https://www.nba.com/game/test/box-score',
                    minutes=48,fieldGoalsAttempted=10+d+i,freeThrowsAttempted=2))
    return rows


def test_target_box_not_used_for_forecast():
    raw=records();before,_=build(raw);r=next(x for x in before if x['date']=='2026-11-05' and x['team']=='AAA')
    for x in raw:
        if x['game_date']=='2026-11-05':x['fieldGoalsAttempted']+=5
    after,_=build(raw);a=next(x for x in after if x['date']=='2026-11-05' and x['team']=='AAA')
    assert (r['own'],r['allowed'])==(a['own'],a['allowed'])
    assert [p['share'] for p in r['players']]==[p['share'] for p in a['players']]
    assert a['actual']>r['actual']
    assert max(r['own_dates']+r['opp_dates'])<r['date']


def test_missing_or_duplicate_box_not_accepted():
    raw=records();raw.append(dict(raw[0]));_,excluded=build(raw)
    assert excluded['invalid_or_nonregulation_team_box']==1
    assert excluded['missing_other_team_box']==1


def test_budget_baseline_and_insufficient_sample():
    rows,_=build(records());r=rows[0]
    assert sum(p['share'] for p in r['players'])==pytest.approx(1)
    assert all(p['share']*r['own']==pytest.approx(p['baseline']) for p in r['players'])
    assert score(rows,0)['team']['n']==8
    with pytest.raises(ValueError,match='Insufficient'):evaluate(rows)
