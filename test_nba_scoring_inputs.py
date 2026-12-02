import json
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from model import optimizer_pool_report
from nba_frozen_research import mark_conditional_pool
from nba_scoring_inputs import capture_scoring_inputs, replay_scoring_inputs
from slate_import import reconcile_exports
from slate_research import DFF, PROPSIMS, historical_context, score_slate
from test_nba_csv_pipeline_integration import synthetic_exports


def test_replay_same_engine_and_original_cutoff_with_full_pool():
    contest, daily = synthetic_exports()
    pool, _, _ = reconcile_exports(contest, daily)
    now = datetime(2026, 11, 24, 21, tzinfo=timezone.utc)
    target, uncertain = pool.iloc[0], pool.iloc[1]
    history = historical_context(pool, pd.DataFrame(), [], now.date())
    points = [dict(fanduel_id=target.fanduel_id, source=source,
                   points=target.projected_fd_points+2,
                   observed_at=now.isoformat(), published_at=now.isoformat(),
                   retrieved_at=now.isoformat(), projection_basis='unconditional')
              for source in (DFF, PROPSIMS)]
    points.append(dict(points[0], points=100,
                       published_at=(now+timedelta(minutes=1)).isoformat()))
    notes = [dict(fanduel_id=uncertain.fanduel_id, source='Official fixture',
                  independent_group='nba', official=True, status='questionable',
                  starter='', role='', minutes=None, observed_at=now.isoformat())]
    manual = pd.DataFrame([dict(player=pool.iloc[2].fanduel_name, source='Manual fixture',
                                minutes=32., observed_at=pd.Timestamp(now))])
    manual_history = pd.DataFrame([dict(player=pool.iloc[3].fanduel_name,
                                        season_mpg=31., last5_mpg=31., last10_mpg=None)])
    raw = capture_scoring_inputs(contest,daily,now.date(),now,history,notes,points,
                                 manual_minutes=manual, manual_history=manual_history,
                                 model_revision='a'*40)
    expected, expected_audit = score_slate(pool,history,notes,points,now,
                                         manual_minutes=manual,manual_history=manual_history)
    expected = mark_conditional_pool(expected)
    restored, restored_audit = replay_scoring_inputs(raw,contest,daily,now.date(),
                                                    expected_model_revision='a'*40)
    fields = ['fanduel_id','adjusted_minutes','adjusted_fd_points','eligible',
              'projection_source_count','blend_status','minutes_method','questionable_hold']
    pd.testing.assert_frame_equal(expected[fields], restored[fields], check_dtype=False)
    pd.testing.assert_frame_equal(expected_audit,restored_audit,check_dtype=False)
    assert restored.loc[restored.fanduel_id.eq(target.fanduel_id),'projection_source_count'].item()==2
    assert optimizer_pool_report(restored).set_index('fanduel_id').loc[
        uncertain.fanduel_id,'solver_decision']=='questionable_scenario_hold'
    with pytest.raises(ValueError,match='original inputs'):
        replay_scoring_inputs(raw,contest,daily+b'\n',now.date())
    with pytest.raises(ValueError,match='revision mismatch'):
        replay_scoring_inputs(raw,contest,daily,now.date(),expected_model_revision='b'*40)
    data = json.loads(raw)
    data['policy_sha256']='wrong'
    with pytest.raises(ValueError,match='policy'):
        replay_scoring_inputs(json.dumps(data).encode(),contest,daily,now.date())


def test_receipt_rejects_naive_cutoff_and_nonfinite_input():
    contest,daily=synthetic_exports()
    now=datetime(2026,11,24,21)
    with pytest.raises(ValueError,match='aware'):
        capture_scoring_inputs(contest,daily,now.date(),now,pd.DataFrame(),[],[])
    with pytest.raises(ValueError,match='Infinite'):
        capture_scoring_inputs(contest,daily,now.date(),now.replace(tzinfo=timezone.utc),
                               pd.DataFrame(),[],[{'points':float('inf')}])
