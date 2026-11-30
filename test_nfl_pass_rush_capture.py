import pytest
from nfl_pass_rush_capture import forecasts,valid_counts
from nfl_pass_rush_grade import aggregate,metrics

def qb(a=30,c=20,y=220,t=2,i=1):
    return dict(attempts=a,completions=c,passing_yards=y,passing_tds=t,passing_interceptions=i)

def rb(n=10,y=40,t=1):
    return dict(carries=n,rushing_yards=y,rushing_tds=t)

def test_shared_workload_and_separate_count_event():
    f=forecasts('RB',rb(15,50,.5),[rb()]*4,rb(100,400,2))
    assert all(x['components']['carries']==15 for x in f.values())
    assert f['personal']['components']['rushing_yards']==60
    assert f['pooled']['components']['rushing_tds']==pytest.approx(15*(4+80*.02)/120)
    from math import expm1
    assert f['pooled']['probabilities']['rushing_tds']==pytest.approx(-expm1(-15*(4+160*.02)/200))

def test_passing_and_invalid_history():
    f=forecasts('QB',qb(),[qb()]*4,qb(100,60,700,5,3))
    assert f['pooled']['components']['passing_yards']==pytest.approx(30*(880+80*7)/200)
    assert forecasts('QB',qb(),[qb(5,3,30,0,0)]*4,qb(100,60,700,5,3)) is None
    assert forecasts('QB',qb(),[qb()]*3,qb(100,60,700,5,3)) is None
    assert not valid_counts(qb(10,9,30,0,2),'QB',True)

def test_grading_common_support_and_scope():
    f=forecasts('QB',qb(),[qb()]*4,qb(100,60,700,5,3))
    p=dict(position='QB',actual=qb(),subtotal=15.8,forecasts=f)
    g=dict(schema='nfl-pass-rush-grade-v1',season=2026,week=13,single_game=False,scope='timed',pairs=[p],metrics=metrics([p]))
    a=aggregate([g])
    assert a[0]['review_status']=='insufficient_prospective_evidence'
    assert a[0]['metrics']['QB']['daily']['attempts_mae']==0
    with pytest.raises(ValueError):aggregate([g,g])
