from datetime import date,timedelta
import pytest
from nba_hoopr_participation import build_participation,prediction,score,evaluate

def fixture():
    dates={str(i):{'day':date(2026,10,1)+timedelta(days=i)} for i in range(8)}
    teams={'1':list(dates)}
    boxes={g:{'1':{'p':{'minutes':30.},'q':None if i==2 else {'minutes':20.}}}
           for i,g in enumerate(dates)}
    return dates,teams,boxes

def test_explicit_dnp_and_absence_are_distinct_and_prior_only():
    d,t,b=fixture()
    b['6']['1']['q']=None
    del b['6']['1']['p']
    rows,_=build_participation(d,t,b,2027)
    p=next(r for r in rows if r['id']=='p' and r['game']=='6')
    q=next(r for r in rows if r['id']=='q' and r['game']=='6')
    assert p['actual_minutes'] is None and p['status']=='unresolved'
    assert q['actual_minutes']==0 and q['status']=='explicit_dnp'
    assert prediction(q,0)[1]==pytest.approx(q['minutes6'])
    assert score([p,q],0)['resolved']==1
    b['6']['1']['q']={'minutes':40.}
    after,_=build_participation(d,t,b,2027)
    new=next(r for r in after if r['id']=='q' and r['game']=='6')
    assert prediction(q,.5)==prediction(new,.5)

def test_future_player_cannot_enter_prior_universe():
    d,t,b=fixture()
    b['6']['1']['new']={'minutes':40.}
    rows,_=build_participation(d,t,b,2027)
    assert not any(r['id']=='new' for r in rows)

def test_incomplete_prior_window_not_imputed():
    d,t,b=fixture()
    del b['3']
    rows,excluded=build_participation(d,t,b,2027)
    assert not rows and excluded['incomplete_prior_team_window']==2

def test_training_weight_independent_of_holdout_outcomes():
    d,t,b=fixture()
    rows,_=build_participation(d,t,b,2027)
    train=[dict(r,day='2025-10-10') for r in rows]*40
    test=rows*40
    a=evaluate(train,test)
    changed=[dict(r,actual_minutes=0.,actual_played=False,status='explicit_dnp') for r in test]
    assert a['weight']==evaluate(train,changed)['weight']

def test_all_unresolved_not_zero_error():
    d,t,b=fixture()
    b['6']['1']={}
    rows,_=build_participation(d,t,b,2027)
    report=score([r for r in rows if r['game']=='6'],0)
    assert report['resolved']==0 and report['unresolved']==2
    assert 'minutes_mae' not in report


def test_production_factors_reproduce_prior_average_and_ignore_target():
    from nba_hoopr_participation import production_prediction
    d,t,b=fixture()
    for game in b.values():
        for p in game['1'].values():
            if p is not None:p['fd']=1.25*p['minutes']
    rows,_=build_participation(d,t,b,2027)
    q=next(r for r in rows if r['id']=='q' and r['game']=='6')
    assert production_prediction(q,0,0,0)[3]==pytest.approx(q['fd6'])
    b['6']['1']['q']=None
    changed,_=build_participation(d,t,b,2027)
    new=next(r for r in changed if r['id']=='q' and r['game']=='6')
    assert production_prediction(q,.25,.5,.5)==production_prediction(new,.25,.5,.5)
    assert new['actual_fd']==0

def test_production_missing_recent_played_games_fall_back_not_zero_rate():
    from nba_hoopr_participation import production_prediction
    r=dict(p6=2/3,p2=0,played_minutes6=24,rate6=1.2,
           recent_played_minutes=None,rate2=None)
    assert production_prediction(r,.25,1,1)==pytest.approx((.5,24,1.2,14.4))

def test_production_unresolved_not_imputed_and_separate_played_metrics():
    from nba_hoopr_participation import production_score,production_support
    r=dict(day='2026-11-01',p6=.5,p2=.5,played_minutes6=20,rate6=1.5,fd6=15,
           status='played',actual_played=True,actual_minutes=20,actual_fd=30)
    rows=[r,dict(r,status='explicit_dnp',actual_played=False,actual_minutes=0,actual_fd=0),
          dict(r,status='unresolved',actual_played=None,actual_minutes=None,actual_fd=None)]
    result=production_score(production_support(rows),0,0,0)
    assert result['resolved']==2 and result['unresolved']==1 and result['explicit_dnp']==1
    assert result['fd_mae']==15 and result['played_fd_mae']==0

def test_production_weights_only_fit_earlier_season():
    from nba_hoopr_participation import evaluate_production
    d,t,b=fixture()
    for game in b.values():
        for p in game['1'].values():
            if p is not None:p['fd']=p['minutes']
    rows,_=build_participation(d,t,b,2027)
    train=[dict(r,day='2025-10-10') for r in rows]*40
    holdout=rows*40
    changed=[dict(r,actual_fd=200.) for r in holdout]
    assert evaluate_production(train,holdout)['weights']==evaluate_production(train,changed)['weights']


def test_directional_fit_uses_only_first_older_dates_and_keeps_equal_support():
    from nba_hoopr_participation import evaluate_directional_participation

    def rows(year, n):
        for i in range(n):
            for p2, played in ((0.,False),(1.,True)):
                row = dict(day=(date(year,1,1)+timedelta(days=i)).isoformat(),
                           p6=.5,p2=p2,played_minutes6=20,rate6=1.,fd6=10,
                           actual_minutes=20 if played else 0,actual_fd=20 if played else 0,
                           actual_played=played,status='played' if played else 'explicit_dnp')
                yield from [row]*11

    older, later = list(rows(2025,20)), list(rows(2026,10))
    report = evaluate_directional_participation(older,later)
    assert report['weights'] == {'declining':1.,'improving':1.,'unchanged':.25}
    changed = [dict(r,actual_played=not r['actual_played'],actual_fd=40) for r in later]
    assert report['weights'] == evaluate_directional_participation(older,changed)['weights']
    assert sum(w['fixed']['resolved'] for k,w in report['holdouts'].items()
               if k != 'earlier_holdout') == len(later)
    for window in report['holdouts'].values():
        assert window['baseline']['resolved'] == window['directional']['resolved']
        assert window['directional']['participation_brier'] == 0
