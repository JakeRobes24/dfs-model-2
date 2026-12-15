import pytest
import numpy as np
from nba_season_joint import fit_marginals,fit_correlations,game_groups,scores,evaluate,marginal

def row(day,g,t,i,forecast,actual):
    return dict(day=day,game=g,team=t,id=i,fd=dict(forecast=forecast,actual=actual))

def test_fit_uses_reference_only_and_forecast_bands():
    rows=[row('2025-12-01',str(i),'a','p',10,10+i%5) for i in range(100)]
    f=fit_marginals(rows)
    assert marginal(row('2026-01-01','x','a','p',10,100),f)==pytest.approx((12,np.std(np.arange(5))))
    assert marginal(row('2026-01-01','x','a','p',50,-100),f)[0]==52

def test_symmetric_pair_correlation_order_invariant():
    fit={'all':(0,1)}
    rows=[row('2026-01-01',str(i),'a',p,10,10+(-1)**i) for i in range(30) for p in ['p','q']]
    a=fit_correlations(rows,fit);b=fit_correlations(rows[::-1],fit)
    assert a['same']['rho']==pytest.approx(b['same']['rho'])
    assert a['same']['rho']==pytest.approx(.99*30/80)

def test_invalid_group_and_chronology():
    r=row('2026-01-01','1','a','p',10,11)
    with pytest.raises(ValueError,match='Duplicate'):game_groups([r,r])
    with pytest.raises(ValueError,match='Chronology'):evaluate([r],[r],[r])

def test_normal_scoring():
    assert scores(10,10,2)['coverage']==1
    assert scores(10,10,2)['crps']<scores(20,10,2)['crps']
    with pytest.raises(ValueError):scores(0,0,0)
