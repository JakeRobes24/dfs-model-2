import pytest
from nba_season_absence_core import allocate,evaluate

def test_conserves_budget_and_caps():
    a,left=allocate(20,{'a':47,'b':40},{'a':4,'b':1})
    assert a==pytest.approx({'a':1,'b':8})
    assert left==pytest.approx(11)
    assert sum(a.values())+left==pytest.approx(20)

def test_unknown_weight_and_invalid_input():
    a,left=allocate(12,{'a':20,'b':25},{'a':1})
    assert a==pytest.approx({'a':12,'b':0}) and left==pytest.approx(0)
    with pytest.raises(ValueError):allocate(-1,{'a':20},{'a':1})
    with pytest.raises(ValueError):allocate(1,{'a':20},{'a':1},cap=float('nan'))

def test_fit_is_frozen():
    def row(day,actual):
        return dict(day=day,game=day,baseline=20,rate=1,actual_minutes=actual,
                    actual_fd=actual,proportional=8,position=4)
    train=[row('2026-01-01',22)]*30
    a=evaluate(train,[row('2026-11-01',22)]*30)
    b=evaluate(train,[row('2026-11-01',15)]*30)
    assert a['weights']==b['weights']=={'proportional':.25,'position':.5}
    with pytest.raises(ValueError):evaluate(train,train)
