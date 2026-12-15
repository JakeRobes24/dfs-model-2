import pytest
from nba_hoopr_role_transfer import predict,score,evaluate

def row(day='2026-01-01',last=True,target=False,actual=15):
    return dict(m6=25,m2=28,start_mean=32,bench_mean=18,last_role=last,target_role=target,actual_minutes=actual,actual_fd=actual,rate6=1,day=day,game=day)

def test_target_role_not_used_by_persistence():
    a=row();b=dict(a,target_role=True)
    assert predict(a,.5)==predict(b,.5)
    assert predict(a,.5,True)!=predict(b,.5,True)

def test_fit_frozen_and_chronological():
    train=[row(actual=32,target=True) for _ in range(100)]
    test=[row('2026-11-01',actual=15) for _ in range(50)]
    a=evaluate(train,test);b=evaluate(train,[dict(r,actual_minutes=40) for r in test])
    assert a['weights']==b['weights']
    assert a['test_switch']['baseline']['n']==50
    with pytest.raises(ValueError):evaluate(test,train)

def test_zero_weight_uses_recency_control():
    a=row();assert predict(a,0)==25.75
    assert score([a],0)['minutes_mae']==10.75
