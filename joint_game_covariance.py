"""Research-only joint residual covariance and shared Gaussian outcome draws."""
import numpy as np


def game_correlation(size, edges, *, eigen_floor=1e-8):
    """Contract all specified off-diagonals uniformly if needed for PSD.

    Unspecified pairs remain zero assumptions, not measured independence.
    Returns matrix and multiplier; no outcome or target statistic is used.
    """
    if type(size) is not int or size < 1 or not 0 < eigen_floor < 1:
        raise ValueError('Invalid matrix size or floor')
    r=np.eye(size); seen=set()
    for i,j,rho in edges:
        if (type(i) is not int or type(j) is not int or not 0<=i<j<size
                or (i,j) in seen or not np.isfinite(rho) or abs(rho)>=1):
            raise ValueError('Invalid or duplicate correlation edge')
        seen.add((i,j)); r[i,j]=r[j,i]=rho
    low=float(np.linalg.eigvalsh(r)[0])
    multiplier=1. if low>=eigen_floor else (1-eigen_floor)/(1-low)
    return np.eye(size)+multiplier*(r-np.eye(size)),multiplier


def shared_draws(means, scales, correlation, *, count=10000, seed=20261130):
    """One column per player, one common draw per scenario; preserve marginals."""
    mu=np.asarray(means,dtype=float); sd=np.asarray(scales,dtype=float)
    r=np.asarray(correlation,dtype=float)
    if (mu.ndim!=1 or sd.shape!=mu.shape or r.shape!=(len(mu),len(mu))
            or not len(mu) or not np.isfinite(mu).all() or not np.isfinite(sd).all()
            or (sd<=0).any() or not np.isfinite(r).all()
            or not np.allclose(r,r.T,atol=1e-10) or not np.allclose(np.diag(r),1,atol=1e-10)
            or type(count) is not int or not 1<=count<=100000
            or type(seed) is not int or seed<0):
        raise ValueError('Invalid joint draw inputs')
    eig,vec=np.linalg.eigh(r)
    if eig[0]<-1e-9:raise ValueError('Correlation matrix is not PSD')
    root=vec*np.sqrt(np.maximum(eig,0))
    z=np.random.default_rng(seed).standard_normal((count,len(mu)))
    return mu+(z@root.T)*sd


def subset_moments(means,scales,correlation,indices,weights=None):
    """Evaluate a fixed subset from the full game matrix, not a new pair fit."""
    ix=list(indices)
    if not ix or len(ix)!=len(set(ix)) or any(type(i) is not int or not 0<=i<len(means) for i in ix):
        raise ValueError('Invalid subset indices')
    w=np.ones(len(ix)) if weights is None else np.asarray(weights,dtype=float)
    if w.shape!=(len(ix),) or not np.isfinite(w).all():raise ValueError('Invalid subset weights')
    mu=np.asarray(means)[ix]; sd=np.asarray(scales)[ix]*w
    r=np.asarray(correlation)[np.ix_(ix,ix)]
    return float(w@mu),float(np.sqrt(max(0,sd@r@sd)))
