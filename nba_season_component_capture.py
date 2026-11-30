"""Freeze season-scale component transfer before tip, with no live score changes.

Uses fixed pooled reference because official history lacks comparable historical
position labels. This is a new prospective transfer, not exact reproduction of
the position-specific retrospective replay.
"""
from datetime import date
import json
import math
import numpy as np
import pandas as pd
from nba_window_shadow import _capture_day,_row_predictions
from nba_distribution_review import timestamp
from nba_season_component_core import predict,WEIGHTS

DECLARED=date(2026,11,30)
VERSION='2026-11-30-season-component-pooled-v1'
REFERENCE={'ALL':{'n':4515,'rates':{'points':0.49088379153314216,'rebounds':0.17862202732332602,'assists':0.1122280317085512,'steals':0.034491482543430596,'blocks':0.018848035081801315,'turnovers':0.057809074042840275,'opp':0.42045876201720356},'conversion':1.1674956877532192}}
STRENGTHS=dict(zip(WEIGHTS,(30,60,30,240,30,120)))
POLICIES={
    'Season component transfer — personal':'shadow_season_personal_fd',
    'Season component transfer — pooled':'shadow_season_pooled_fd',
    'Season component transfer — factorized':'shadow_season_factorized_fd',
}
FROZEN_FIELDS=('shadow_season_version','shadow_season_captured_at','shadow_season_components_json',*POLICIES.values())

def _forecast(row,day):
    if _row_predictions(row,day) is None:return None
    try:
        logs=json.loads(row.shadow_hw_history_json)[-6:]
        prior={k:sum(r['reboundsTotal' if k=='rebounds' else k] for r in logs) for k in WEIGHTS}
        prior['m']=sum(r['minutes'] for r in logs)
        prior['opp']=sum(r['fieldGoalsAttempted']+.44*r['freeThrowsAttempted'] for r in logs)
        # Identical pre-tip reviewed minutes, to isolate rate effects.
        inputs=dict(prior=prior,minutes=float(row.adjusted_minutes),position='ALL')
        forecasts=[predict(inputs,REFERENCE,dict.fromkeys(WEIGHTS,0)),
                   predict(inputs,REFERENCE,STRENGTHS),
                   predict(inputs,REFERENCE,STRENGTHS,factorized=True,shot_weight=30,conversion_weight=120)]
        totals=[sum(p[k]*w for k,w in WEIGHTS.items()) for p in forecasts]
        if not all(math.isfinite(x) and 0<x<=150 for x in totals):return None
        details=json.dumps(dict(zip(('personal','pooled','factorized'),forecasts)),sort_keys=True,separators=(',',':'),allow_nan=False)
        return (details,*totals)
    except (ValueError,TypeError,KeyError,OverflowError,AttributeError):return None

def freeze_season_components(frame):
    day=_capture_day(frame)
    out=frame.copy()
    if day is None or day<DECLARED:return out
    values=[_forecast(r,day) or (None,)*4 for r in frame.itertuples()]
    out['shadow_season_version']=VERSION
    out['shadow_season_captured_at']=out.replay_captured_at_utc
    for i,k in enumerate(FROZEN_FIELDS[2:]):out[k]=[v[i] for v in values]
    return out

def compare_frozen_season_components(frame):
    reports=[{'Policy':p,'Paired players':0} for p in POLICIES]
    required={*FROZEN_FIELDS,'verified_outcome','nba_source','actual_points','actual_minutes','daily_points'}
    if not required<=set(frame):return pd.DataFrame(reports)
    frame=frame.reset_index(drop=True)
    day=_capture_day(frame)
    if day is None or day<DECLARED:return pd.DataFrame(reports)
    expected=freeze_season_components(frame)
    cols=list(POLICIES.values())
    n=frame[['daily_points','adjusted_fd_points','actual_points','actual_minutes',*cols]].apply(pd.to_numeric,errors='coerce')
    eligible=frame.eligible.astype(str).str.lower().eq('true')
    base=(eligible & frame.verified_outcome.eq('played') & frame.nba_source.fillna('').astype(str).str.strip().ne('') & n.actual_minutes.between(10,60) & np.isfinite(n[['daily_points','adjusted_fd_points','actual_points']]).all(axis=1))
    supported=(eligible & frame.shadow_season_version.eq(VERSION) & frame.shadow_season_captured_at.map(timestamp).notna() & frame.shadow_season_captured_at.map(timestamp).eq(frame.replay_captured_at_utc.map(timestamp)) & frame.shadow_season_components_json.eq(expected.shadow_season_components_json))
    for k in cols:supported &= np.isfinite(n[k]) & np.isclose(n[k],pd.to_numeric(expected[k],errors='coerce'),rtol=1e-9,atol=1e-8)
    sample=n.loc[base & supported]
    for report,k in zip(reports,cols):
        report.update({'Eligible pre-tip players':int(eligible.sum()),'Frozen supported players':int(supported.sum()),'Eligible played with baseline':int(base.sum()),'Paired players':len(sample)})
        if len(sample):
            err=sample[k]-sample.actual_points
            incumbent=(sample.adjusted_fd_points-sample.actual_points).abs()
            report.update({'DAILY MAE':(sample.daily_points-sample.actual_points).abs().mean(),'Reviewed MAE':incumbent.mean(),'Shadow MAE':err.abs().mean(),'MAE improvement vs reviewed':(incumbent-err.abs()).mean(),'Shadow bias':err.mean()})
    return pd.DataFrame(reports)
