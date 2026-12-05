import numpy as np
import pandas as pd
import pytest
from nfl_marginal_scale import fit_scales,predict_scale,fit_correlations


def test_scales_use_frozen_forecast_band_and_preserve_mean():
    x=pd.DataFrame({'position':['WR']*80,'forecast':[5]*40+[20]*40,'residual':[-2,2]*20+[-8,8]*20})
    fit=fit_scales(x); lo=predict_scale(fit,'WR',5); hi=predict_scale(fit,'WR',20)
    assert lo[0]==5 and hi[0]==20 and lo[1]==hi[1]
    assert lo[2]<lo[1]<hi[2]
    assert lo[3]=='low' and hi[3]=='high'


def test_sparse_band_falls_back():
    x=pd.DataFrame({'position':['WR']*40,'forecast':[5]*39+[20],'residual':[-2,2]*20})
    fit=fit_scales(x)
    assert predict_scale(fit,'WR',1)[1]==predict_scale(fit,'WR',1)[2]
    with pytest.raises(ValueError):predict_scale(fit,'QB',10)


def test_calibration_only_pair_support():
    x=pd.DataFrame({'category':['a']*40,'game':np.repeat(np.arange(20),2),'e1':np.arange(40),'e2':np.arange(40)})
    r=fit_correlations(x)
    assert r['a']==pytest.approx(.99*20/50)
    assert not fit_correlations(x.iloc[:20])
