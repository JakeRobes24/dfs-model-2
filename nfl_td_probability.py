"""Research-only NFL count-event probability; not an availability model."""
import numpy as np

DISPERSION_GRID=(0.,.1,.25,.5,1.,2.)

def event_probability(mu,dispersion=0.):
    mu=np.asarray(mu,dtype=float)
    if not np.isfinite(mu).all() or (mu<0).any() or not np.isfinite(dispersion) or dispersion<0:
        raise ValueError('invalid count mean or dispersion')
    log_zero=-mu if dispersion==0 else -np.log1p(dispersion*mu)/dispersion
    return -np.expm1(log_zero)

def brier(y,p):
    y,p=np.asarray(y,dtype=float),np.asarray(p,dtype=float)
    if y.shape!=p.shape or not y.size or not np.isfinite(y).all() or not np.isfinite(p).all() or (y<0).any() or (p<0).any() or (p>1).any():
        raise ValueError('invalid event outcomes or probabilities')
    return float(np.mean(((y>0).astype(float)-p)**2))

def fit_dispersion(calibration_means,calibration_actuals):
    """Freeze on earlier calibration only; never refit on evaluation outcomes."""
    return min(DISPERSION_GRID,key=lambda a:(brier(calibration_actuals,event_probability(calibration_means,a)),a))
