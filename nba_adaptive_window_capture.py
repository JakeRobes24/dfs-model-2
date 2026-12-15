"""Freeze a fixed adaptive NBA minutes challenger; no live score modification.

The historical six-game result motivates this prospective test, not adoption.
Use existing validated eight-game capture and compare on the same six most
recent observations. A conservative fixed 20% anchor is a new test parameter.
"""
from datetime import date
import json
from statistics import mean
import numpy as np
import pandas as pd
from nba_window_shadow import _capture_day, _row_predictions
from nba_distribution_review import timestamp

DECLARED = date(2026,11,30)
VERSION = '2026-11-30-adaptive-minutes-v1'
POLICIES = {
    'Six-game minutes anchor (20%)': 'shadow_adaptive_control_fd',
    'Adaptive six-game minutes anchor (20%)': 'shadow_adaptive_minutes_fd',
}
FROZEN_FIELDS = ('shadow_adaptive_version','shadow_adaptive_captured_at',
                 'shadow_adaptive_shift','shadow_adaptive_control_minutes',
                 'shadow_adaptive_minutes',*POLICIES.values())


def _predict(row,day):
    # Reuse strict name/team/ID, chronology, complete history, status and
    # incumbent projection checks. Eight-game support remains mandatory.
    if _row_predictions(row,day) is None:
        return None
    logs=json.loads(row.shadow_hw_history_json)[-6:]
    older=mean(r['minutes'] for r in logs[:4])
    recent=mean(r['minutes'] for r in logs[-2:])
    six=mean(r['minutes'] for r in logs)
    shifted=abs(recent-older)>=4
    adaptive=(six+recent)/2 if shifted else six
    reviewed=float(row.adjusted_minutes)
    rate=float(row.adjusted_fd_points)/reviewed
    control=.8*reviewed+.2*min(six,48)
    adjusted=.8*reviewed+.2*min(adaptive,48)
    return (float(shifted),control,adjusted,control*rate,adjusted*rate)


def freeze_adaptive_minutes(frame):
    day=_capture_day(frame)
    if day is None or day<DECLARED:
        return frame.copy()
    out=frame.copy()
    values=[_predict(r,day) or (None,)*5 for r in out.itertuples()]
    out['shadow_adaptive_version']=VERSION
    out['shadow_adaptive_captured_at']=out.replay_captured_at_utc
    for i,key in enumerate(FROZEN_FIELDS[2:]):
        out[key]=[r[i] for r in values]
    return out


def compare_frozen_adaptive_minutes(frame):
    """Grade exact saved forecasts, not newly invented retrospective values.

    Common support includes played outcomes, complete baselines and every
    shadow field. Missing players are counted separately, not imputed.
    Capture-day evidence alone is not independent timestamp certification.
    """
    required={*FROZEN_FIELDS,'verified_outcome','nba_source','actual_points',
              'actual_minutes','daily_points'}
    if not required<=set(frame):
        return pd.DataFrame([{'Policy':p,'Paired players':0} for p in POLICIES])
    frame=frame.reset_index(drop=True)
    day=_capture_day(frame)
    if day is None or day<DECLARED:
        return pd.DataFrame([{'Policy':p,'Paired players':0} for p in POLICIES])
    expected=freeze_adaptive_minutes(frame)
    keys=['actual_points','actual_minutes','daily_points','adjusted_minutes',
          'adjusted_fd_points',*FROZEN_FIELDS[2:]]
    x=frame[keys].apply(pd.to_numeric,errors='coerce')
    eligible=frame.eligible.astype(str).str.lower().eq('true')
    baseline=(eligible & frame.verified_outcome.eq('played') &
              frame.nba_source.fillna('').astype(str).str.strip().ne('') &
              x.actual_minutes.between(10,60) &
              np.isfinite(x[['actual_points','daily_points','adjusted_minutes','adjusted_fd_points']]).all(axis=1))
    supported=(eligible & frame.shadow_adaptive_version.eq(VERSION) &
               frame.shadow_adaptive_captured_at.map(timestamp).notna() &
               frame.shadow_adaptive_captured_at.map(timestamp).eq(frame.replay_captured_at_utc.map(timestamp)))
    for key in FROZEN_FIELDS[2:]:
        supported &= np.isfinite(x[key]) & np.isclose(x[key],pd.to_numeric(expected[key],errors='coerce'),rtol=1e-9,atol=1e-8)
    sample=x.loc[baseline & supported]
    report=[]
    for (label,points),minutes in zip(POLICIES.items(),('shadow_adaptive_control_minutes','shadow_adaptive_minutes')):
        r={'Policy':label,'Eligible pre-tip players':int(eligible.sum()),
           'Frozen supported players':int(supported.sum()),
           'Eligible played with baseline':int(baseline.sum()),'Paired players':len(sample),
           'Shifted paired players':int(sample.shadow_adaptive_shift.eq(1).sum())}
        if len(sample):
            err=sample[points]-sample.actual_points
            incumbent=(sample.adjusted_fd_points-sample.actual_points).abs()
            r.update({'DAILY MAE':(sample.daily_points-sample.actual_points).abs().mean(),
                      'Reviewed MAE':incumbent.mean(),'Shadow MAE':err.abs().mean(),
                      'MAE improvement vs reviewed':(incumbent-err.abs()).mean(),'Shadow bias':err.mean(),
                      'Reviewed minutes MAE':(sample.adjusted_minutes-sample.actual_minutes).abs().mean(),
                      'Shadow minutes MAE':(sample[minutes]-sample.actual_minutes).abs().mean()})
            shifted=sample.shadow_adaptive_shift.eq(1)
            if shifted.any():
                r['Shifted reviewed MAE']=incumbent[shifted].mean()
                r['Shifted shadow MAE']=err[shifted].abs().mean()
        report.append(r)
    return pd.DataFrame(report)
