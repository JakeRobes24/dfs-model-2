import pytest
from nba_season_component_core import predict,fit_reference,evaluate,WEIGHTS

def row(day='2025-12-01',actual_points=12):
    v=dict(points=12,rebounds=5,assists=3,steals=1,blocks=0,turnovers=2,opp=10,m=25)
    return dict(day=day,game=day,id='1',team='2',position='G',minutes=25,prior={k:n*6 for k,n in v.items()},actual=dict(v,points=actual_points))

def test_zero_shrinkage_factorization_equals_personal_rate():
    r=row();ref=fit_reference([r]);w=dict.fromkeys(WEIGHTS,0)
    assert predict(r,ref,w)==pytest.approx(predict(r,ref,w,factorized=True))
    assert predict(r,ref,w)['points']==12

def test_forecast_independent_of_target_values():
    r=row();ref=fit_reference([r]);w=dict.fromkeys(WEIGHTS,60)
    assert predict(r,ref,w,factorized=True,shot_weight=30,conversion_weight=30)==predict(row(actual_points=99),ref,w,factorized=True,shot_weight=30,conversion_weight=30)

def test_split_frozen_and_earlier_only():
    tr=[row()]*100+[row('2026-01-03')]*100;te=[row('2026-11-01')]*100
    a=evaluate(tr,te);b=evaluate(tr,[row('2026-11-01',99)]*100)
    assert (a['weights'],a['shot_weight'],a['conversion_weight'])==(b['weights'],b['shot_weight'],b['conversion_weight'])
    assert a['reference_n']==100 and a['tune_n']==100
    with pytest.raises(ValueError):evaluate(tr,[row('2026-01-01')]*100)

def test_invalid_prior_rejected():
    r=row();ref=fit_reference([r]);w=dict.fromkeys(WEIGHTS,0)
    r['prior']['opp']=0
    with pytest.raises(ValueError):predict(r,ref,w)
