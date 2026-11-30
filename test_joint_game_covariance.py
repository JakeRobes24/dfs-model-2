import numpy as np
import pytest
from joint_game_covariance import game_correlation,shared_draws,subset_moments

def test_psd_contracts_preserves_diagonal_and_unknown_pairs():
    r,k=game_correlation(4,[(0,1,.95),(0,2,.95),(1,2,-.95)])
    assert 0<k<1 and np.linalg.eigvalsh(r).min()>-1e-9
    assert np.allclose(np.diag(r),1) and r[0,3]==0
    assert r[0,1]==pytest.approx(.95*k)

def test_common_draws_and_weighted_moments():
    r,k=game_correlation(3,[(0,1,.3)])
    mu=[10,15,5];sd=[3,4,2]
    x=shared_draws(mu,sd,r,count=20000,seed=42)
    assert np.array_equal(x,shared_draws(mu,sd,r,count=20000,seed=42))
    a=x[:,0]*1.5+x[:,1];b=x[:,0]+x[:,2]
    m,s=subset_moments(mu,sd,r,[0,1],[1.5,1])
    assert m==30 and a.mean()==pytest.approx(m,abs=.15) and a.std()==pytest.approx(s,abs=.15)
    assert np.corrcoef(a,b)[0,1]>.5

def test_invalid_edges_and_non_psd_rejected():
    with pytest.raises(ValueError):game_correlation(2,[(0,1,.2),(0,1,.3)])
    with pytest.raises(ValueError):shared_draws([1,2],[1,1],[[1,2],[2,1]])
