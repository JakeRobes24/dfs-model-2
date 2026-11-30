import pytest
from nba_season_uncertainty_core import fit,interval,measure,evaluate

def row(day='2025-12-01',actual=22,sd=4):
    return dict(day=day,game=day,team='1',id='2',minutes=dict(forecast=20,actual=actual,sd=sd),fd=dict(forecast=20,actual=actual,sd=sd))

def test_target_actual_not_used_in_interval():
    params=fit([row(actual=i%10+15) for i in range(100)],'minutes','band_individual')
    assert interval(row(actual=50),'minutes','band_individual',params)==interval(row(actual=0),'minutes','band_individual',params)

def test_sparse_band_falls_back_and_fd_can_be_negative():
    params=fit([row(actual=-5)]*100,'fd','band')
    r=row();r['fd']['forecast']=0
    lo,hi=interval(r,'fd','band',params)
    assert lo==hi==-25
    assert measure(-25,lo,hi)['coverage']==1

def test_proper_interval_and_ceiling_loss():
    m=measure(25,10,20)
    assert m['interval_score']==60 and m['upper_loss']==4.5 and m['upper_exceed']==1

def test_chronological_support():
    with pytest.raises(ValueError):evaluate([row()]*100,[row()]*100)

def test_nonfinite_forecast_rejected():
    params=fit([row()]*100,'fd','band')
    r=row();r['fd']['forecast']=float('nan')
    with pytest.raises(ValueError):interval(r,'fd','band',params)
