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
