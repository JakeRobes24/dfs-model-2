import numpy as np
import pytest
from nfl_td_probability import event_probability,brier,fit_dispersion,DISPERSION_GRID

def test_poisson_and_dispersion():
    mu=np.array([0.,.5,2.]);p=event_probability(mu)
    assert p==pytest.approx(1-np.exp(-mu))
    assert np.all(event_probability(mu,.5)<=p)
    assert event_probability([2],1)==pytest.approx([2/3])

@pytest.mark.parametrize('mu,d', [([-1],0),([float('nan')],0),([1],-1),([1],float('inf'))])
def test_bad_inputs(mu,d):
    with pytest.raises(ValueError):event_probability(mu,d)

def test_event_scoring():
    assert brier([0,1,2],[0,1,1])==0
    assert brier([0,1],[.5,.5])==.25
    with pytest.raises(ValueError):brier([0,1],[1.1,.5])

def test_fit_uses_given_calibration():
    y=[0,0,0,1];mu=[1,1,1,1]
    a=fit_dispersion(mu,y)
    assert a in DISPERSION_GRID
    assert a==2
