import pytest
from nfl_redzone_budget_core import predict,metrics,evaluate

def row(year,actual=2):
    return dict(season=year,week=5,game='g',position='WR',personal=1,team_budget=3,actual_rz=actual)

def test_blend():
    assert predict(row(2025),.5)==2
    with pytest.raises(ValueError):predict(row(2025),1.1)

def test_fit_frozen():
    train=[row(2025)]*100
    a=evaluate(train+[row(2026,1)]*50);b=evaluate(train+[row(2026,3)]*50)
    assert a['weight']==b['weight']==.5
    assert a['test']['selected']['mae']==1

def test_equal_week_metric():
    a=row(2025,1);b=dict(row(2025,3),week=6)
    assert metrics([a,a,a,b],0)['equal_week_mae']==1
    assert metrics([a,a,a,b],0)['mae']==.5

def test_invalid_values():
    with pytest.raises(ValueError):predict(dict(row(2025),personal=float('nan')),0)
    with pytest.raises(ValueError):metrics([row(2025,-1)],0)
