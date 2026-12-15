from datetime import datetime, timedelta
from hashlib import sha256
import copy
import pandas as pd
import pytest
from nba_observed_freshness import scoring_observations
from slate_research import DFF, ROTOGRINDERS, NBA_HOUSE, RW_MINUTES, ET, historical_context, score_slate
from slate_import import reconcile_exports
from test_nba_csv_pipeline_integration import synthetic_exports

NOW = datetime(2026,12,7,16,33,tzinfo=ET)
SLATE = NOW.date()

def pool_fixture():
    pool, _, _ = reconcile_exports(*synthetic_exports())
    return pool, pool.iloc[0], historical_context(pool,pd.DataFrame(),[],SLATE)

def approved_points(player):
    rows=[]
    for source, points in [(DFF,51),(ROTOGRINDERS,53)]:
        digest=sha256(source.encode()).hexdigest()
        rows.append(dict(fanduel_id=player.fanduel_id,player=player.fanduel_name,team=player.team,game=player.game,source=source,points=points,projection_basis='unconditional',fallback_basis_attested=False,published_at=(NOW-timedelta(minutes=10)).isoformat(),observed_at=(NOW-timedelta(minutes=10)).isoformat(),numerical_capture=dict(url=source,sha256=digest,slate_date=SLATE.isoformat(),retrieved_at=NOW.isoformat()),operator_consensus_review=dict(decision='reviewed_ordinary_fd_points',slate_date=SLATE.isoformat(),fanduel_id=player.fanduel_id,source=source,capture_sha256=digest,points=points,reason='Synthetic reviewed fixture only')))
    return rows

def test_reviewed_points_reach_native_blend_without_fallback_attestation():
    pool,player,history=pool_fixture(); raw=approved_points(player)
    assert list(scoring_observations(raw))==[]
    admitted=list(scoring_observations(raw,slate=SLATE,as_of=NOW))
    assert len(admitted)==2 and all(r['fallback_basis_attested'] is False for r in admitted)
    scores,_=score_slate(pool,history,[],admitted,NOW)
    row=scores.set_index('fanduel_id').loc[player.fanduel_id]
    assert row.projection_source_count==2 and row.adjusted_fd_points==pytest.approx(50.8)

@pytest.mark.parametrize('failure',['single','missing_review','mismatched_hash','future','stale','wrong_date','disagreement','duplicate','conditional','wrong_identity'])
def test_reviewed_points_guard(failure):
    _,player,_=pool_fixture(); raw=approved_points(player)
    if failure=='single': raw=raw[:1]
    elif failure=='missing_review': raw[1].pop('operator_consensus_review')
    elif failure=='mismatched_hash': raw[1]['operator_consensus_review']['capture_sha256']='a'*64
    elif failure=='future': raw[1]['numerical_capture']['retrieved_at']=(NOW+timedelta(seconds=1)).isoformat()
    elif failure=='stale': raw[1]['published_at']=(NOW-timedelta(hours=7)).isoformat()
    elif failure=='wrong_date': raw[1]['numerical_capture']['slate_date']='2026-12-06'
    elif failure=='disagreement': raw[1]['points']=raw[1]['operator_consensus_review']['points']=56
    elif failure=='duplicate': raw.append(copy.deepcopy(raw[1]))
    elif failure=='conditional': raw[1]['conditional_on_playing']=True
    elif failure=='wrong_identity': raw[1]['team']='BOS'
    assert list(scoring_observations(raw,slate=SLATE,as_of=NOW))==[]

def approved_minutes(player):
    return pd.DataFrame([dict(player=player.fanduel_name,fanduel_id=player.fanduel_id,team=player.team,game=player.game,slate_date=SLATE.isoformat(),source=source,minutes=value,observed_at=NOW.isoformat(),timing_basis='operator_review_cutoff',review_status_cutoff=(NOW-timedelta(minutes=30)).isoformat(),review_evidence_sha256='a'*64,review_reason='Synthetic fixture, provider publication unknown') for source,value in [(RW_MINUTES,34),(NBA_HOUSE,36)]])

def test_reviewed_minutes_reach_native_score():
    pool,player,history=pool_fixture(); scores,_=score_slate(pool,history,[],[],NOW,manual_minutes=approved_minutes(player)); row=scores.set_index('fanduel_id').loc[player.fanduel_id]
    assert row.minutes_method=='independent_source_consensus' and row.adjusted_minutes==35
    assert row.adjusted_fd_points==pytest.approx(player.projected_fd_points*35/30)

@pytest.mark.parametrize('failure',['single','wrong_team','duplicate','disagreement','unknown_role_boundary','new_role_news','wrong_date','wrong_source'])
def test_reviewed_minutes_group_fails_closed(failure):
    pool,player,history=pool_fixture(); m=approved_minutes(player); notes=[]
    if failure=='single': m=m.iloc[:1]
    elif failure=='wrong_team': m.loc[1,'team']='BOS'
    elif failure=='duplicate': m=pd.concat([m,m.iloc[[1]]],ignore_index=True)
    elif failure=='disagreement': m.loc[1,'minutes']=39
    elif failure=='unknown_role_boundary': m.loc[1,'review_status_cutoff']=''
    elif failure=='new_role_news': notes=[dict(fanduel_id=player.fanduel_id,source='Official fixture',independent_group='nba',official=True,status='available',starter='',role='',minutes=None,observed_at=(NOW-timedelta(minutes=5)).isoformat())]
    elif failure=='wrong_date': m.loc[1,'slate_date']='2026-12-06'
    elif failure=='wrong_source': m.loc[1,'source']='Unverified source'
    scores,_=score_slate(pool,history,notes,[],NOW,manual_minutes=m); row=scores.set_index('fanduel_id').loc[player.fanduel_id]
    assert row.adjusted_minutes==30 and row.minutes_method=='DAILY_only_unverified'
