"""Prior-only position/forecast-band variance estimates for joint research draws."""
import numpy as np
import pandas as pd


def fit_scales(calibration, *, minimum=30, shrink=30.):
    if type(minimum) is not int or minimum<2 or not np.isfinite(shrink) or shrink<0:
        raise ValueError('Invalid support policy')
    if calibration.empty or not np.isfinite(calibration[['forecast','residual']]).all().all():
        raise ValueError('Complete finite calibration rows required')
    out={}
    for pos,g in calibration.groupby('position'):
        if len(g)<minimum:raise ValueError('Insufficient position support')
        center=float(g.residual.mean()); var=float(np.mean((g.residual-center)**2))
        if var<=0:raise ValueError('Zero residual variance')
        threshold=float(g.forecast.median()); bands={}
        for name,b in [('low',g[g.forecast<threshold]),('high',g[g.forecast>=threshold])]:
            n=len(b); local=float(np.mean((b.residual-center)**2)) if n>=minimum else var
            w=n/(n+shrink) if n>=minimum else 0.
            bands[name]=dict(n=n,scale=float(np.sqrt((1-w)*var+w*local)))
        out[pos]=dict(n=len(g),bias=center,scale=float(np.sqrt(var)),threshold=threshold,bands=bands)
    return out


def predict_scale(fit, position, forecast):
    if position not in fit or not np.isfinite(forecast):raise ValueError('Unsupported position or forecast')
    p=fit[position]; band='low' if forecast<p['threshold'] else 'high'
    return forecast+p['bias'],p['scale'],p['bands'][band]['scale'],band


def fit_correlations(cal_pairs, *, minimum_games=20, minimum_pairs=40, shrink=30.):
    """Use calibration data only, without evaluation-pair coverage selection."""
    result={}
    for name,g in cal_pairs.groupby('category'):
        n=g.game.nunique()
        if n<minimum_games or len(g)<minimum_pairs:continue
        a,b=g.e1.to_numpy(),g.e2.to_numpy()
        if not (np.isfinite(a).all() and np.isfinite(b).all()):raise ValueError('Invalid residual pair')
        w=1/g.groupby('game').game.transform('size').to_numpy();w/=w.sum()
        a=a-np.dot(w,a);b=b-np.dot(w,b)
        den=np.sqrt(np.dot(w,a*a)*np.dot(w,b*b))
        if den>0:result[name]=float(np.clip(np.dot(w,a*b)/den,-.99,.99)*n/(n+shrink))
    return result
