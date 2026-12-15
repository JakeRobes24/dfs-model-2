import pytest
from nfl_player_team_workload_transfer import compare_workloads, mae, METRIC_MAP


def fixture():
    teams, workload = [], {2025: [], 2026: []}
    for season, end in ((2025,18),(2026,10)):
        for pair in (('KC','BUF'),('PHI','DAL')):
            for week in range(1,end+1):
                game=f'{season}_{week:02d}_{pair[0]}_{pair[1]}'
                for team, opp, passing in ((pair[0],pair[1],40),(pair[1],pair[0],30)):
                    teams.append(dict(season=season, week=week, game_id=game,
                        team=team, opponent=opp, plays=60, passPlays=passing,
                        rushPlays=60-passing, epaSum=0., epaPlays=60,
                        passEpaSum=0., passEpaPlays=passing, rushEpaSum=0.,
                        rushEpaPlays=60-passing, successes=30, successPlays=60))
                    if week>=5:
                        for metric in METRIC_MAP:
                            workload[season].append(dict(player_id=team+'-p',
                                team=team,position='RB',signal_game=f'{season}_{week-1:02d}_{pair[0]}_{pair[1]}',
                                game=game,week=str(week),metric=metric,actual='10',
                                last_game='12',four_game='10'))
    return teams, workload[2025], workload[2026]


def test_fixed_team_transfer_and_no_promotion():
    teams, train, test=fixture()
    result=compare_workloads(teams,train,test)
    assert result['research_only']
    assert set(result['summary'])==set(METRIC_MAP)
    assert not result['excluded']
    for metric,s in result['summary'].items():
        assert s['fit']==0
        assert s['test_baseline']==s['test_fitted']==0
        assert s['test_last_game']==2
    for r in result['detail']:
        assert r['team_prior'][-1]==r['signal_game']
        assert all(int(g.split('_')[1])<int(r['week']) for g in r['team_prior']+r['def_prior'])
        assert r['team_blend']==(r['team_baseline']+r['team_opponent'])/2


def test_evaluation_outcomes_do_not_refit():
    teams, train, test=fixture()
    a=compare_workloads(teams,train,test)
    for r in test:
        r['actual']='99'
    b=compare_workloads(teams,train,test)
    assert {m:s['fit'] for m,s in a['summary'].items()}=={m:s['fit'] for m,s in b['summary'].items()}


def test_stale_signal_is_excluded_not_imputed():
    teams, train, test=fixture()
    r=test[0]
    r['signal_game']=r['signal_game'].replace('_04_', '_03_')
    result=compare_workloads(teams,train,test)
    assert result['excluded']=={'2026|carries|signal_not_latest_team_game':1}
    assert result['summary']['carries']['test_n']==23


def test_missing_team_forecast_is_excluded():
    teams, train, test=fixture()
    r=test[0]
    r.update(game='2026_05_KC_NYJ')
    result=compare_workloads(teams,train,test)
    assert result['excluded']=={'2026|carries|no_team_forecast':1}


@pytest.mark.parametrize('problem',['duplicate','future_signal','wrong_team','negative','nan'])
def test_invalid_workload_fails_closed(problem):
    teams, train, test=fixture()
    if problem=='duplicate':
        test.append(dict(test[0]))
    elif problem=='future_signal':
        test[0]['signal_game']=test[0]['game']
    elif problem=='wrong_team':
        test[0]['team']='NYJ'
    elif problem=='negative':
        test[0]['actual']='-1'
    else:
        test[0]['four_game']='nan'
    with pytest.raises(ValueError):
        compare_workloads(teams,train,test)


def test_relative_multiplier_only():
    row=dict(actual=12,four_game=10,ratio=1.2)
    assert mae([row],0)==2
    assert mae([row],1)==0
    assert mae([row],.5)==pytest.approx(1)
