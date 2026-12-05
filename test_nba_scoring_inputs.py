import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

import pandas as pd
import pytest

from model import optimizer_pool_report
from nba_frozen_research import mark_conditional_pool
from nba_scoring_inputs import MINUTES_UPLOAD, POINTS_UPLOAD, capture_scoring_inputs, replay_scoring_inputs
from slate_execution import pack
from slate_import import reconcile_exports
from slate_research import DFF, ET, PROPSIMS, historical_context, score_slate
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


def test_uploaded_numerical_votes_reach_solver_after_recovery_and_expire(monkeypatch):
    from streamlit.testing.v1 import AppTest

    now = datetime(2026, 11, 30, 14, tzinfo=ET)
    current = now

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return current.astimezone(tz) if tz else current.replace(tzinfo=None)

    contest, daily = synthetic_exports(missing_daily=True)
    pool, contest_id, _ = reconcile_exports(contest, daily)
    player = pool.loc[pool.fanduel_id.eq('99999-1000')].iloc[0]
    stamp = (now - timedelta(minutes=10)).isoformat()
    dated = dict(published_at=stamp, retrieved_at=now.isoformat(), observed_at=stamp,
                 projection_basis='unconditional')
    prop = dict(dated, player=player.fanduel_name, team=player.team, game=player.game,
                source=PROPSIMS, points=60, paired_minutes=32)
    points = pd.DataFrame([dict(dated, fanduel_id=player.fanduel_id, points=62, paired_minutes=32)])
    minutes = pd.DataFrame([dict(dated, player=player.fanduel_name, source='RotoWire', minutes=32)])
    raw_points, raw_minutes = (frame.to_csv(index=False).encode() for frame in (points, minutes))
    monkeypatch.setattr('site_ui.datetime', Clock)
    monkeypatch.setattr('site_ui.public_research', lambda *_: ([], [prop], []))
    monkeypatch.setattr('site_ui.public_rotations', lambda *_: ([], 'Fixture rotations'))
    monkeypatch.setattr('site_ui.extended_rotations', lambda *_: ([], 'Fixture extended rotations'))
    monkeypatch.setattr('slate_research.get_reference_research', lambda *_: ({}, {}))
    monkeypatch.setattr('site_ui.public_slate_schedule', lambda _: [
        dict(awayTeam={'teamTricode': away}, homeTeam={'teamTricode': home}, gameStatus=1,
             gameTimeUtc=(now + timedelta(hours=7)).isoformat())
        for away, home in (game.split('@') for game in pool.game.unique())])
    monkeypatch.setattr('slate_execution_ui._model_revision', lambda: 'a' * 40)
    path = str(Path(__file__).with_name('app_staging.py'))

    def uploads(app, stem):
        return next(widget for widget in app.file_uploader if widget.key.startswith(stem))

    def saved_csv(app, name):
        return pd.read_csv(BytesIO(app.session_state['nba_execution'][1][name]), dtype={'fanduel_id': str})

    def decision(app):
        return saved_csv(app, 'nba_solver_pool.csv').set_index('fanduel_id').loc[player.fanduel_id]

    first = AppTest.from_file(path, default_timeout=12).run()
    first.file_uploader(key='slate_contest').upload('2026-11-30-contest.csv', contest, 'text/csv')
    first.file_uploader(key='slate_daily').upload('daily.csv', daily, 'text/csv').run()
    assert decision(first).solver_decision == 'missing_or_invalid_projection'
    uploads(first, 'slate_reviewed_points').upload('LE.csv', raw_points, 'text/csv')
    uploads(first, 'slate_manual_minutes').upload('minutes.csv', raw_minutes, 'text/csv').run()
    assert not first.exception and decision(first).adjusted_fd_points == pytest.approx(61)
    first.button(key='slate_optimize').click().run()
    assert player.fanduel_id in set(saved_csv(first, 'nba_candidates.csv').fanduel_id)
    checkpoint = pack(first.session_state['nba_execution'])

    monkeypatch.setattr('slate_execution_ui._model_revision', lambda: 'b' * 40)
    fresh = AppTest.from_file(path, default_timeout=12).run()
    fresh.file_uploader(key='nba_checkpoint_upload').upload('checkpoint.zip', checkpoint, 'application/zip').run()
    fresh.button(key='nba_checkpoint_recover').click().run()
    fresh.button(key='nba_checkpoint_continue').click().run()
    manifest, files = fresh.session_state['nba_execution']
    assert not fresh.exception and manifest['model_version'] == 'b' * 40
    assert (files[POINTS_UPLOAD], files[MINUTES_UPLOAD]) == (raw_points, raw_minutes)
    assert (files['contest.csv'], files['daily.csv']) == (contest, daily)
    assert decision(fresh).solver_decision == 'selectable' and decision(fresh).adjusted_fd_points == pytest.approx(61)
    assert pd.isna(saved_csv(fresh, 'nba_reviewed_scores.csv').set_index('fanduel_id').at[
        player.fanduel_id, 'projected_fd_points'])

    fresh.date_input(key=f'slate_date_{contest_id}').set_value(now.date() + timedelta(days=1)).run()
    assert not fresh.exception and POINTS_UPLOAD not in fresh.session_state['nba_execution'][1]
    assert decision(fresh).solver_decision == 'missing_or_invalid_projection'
    fresh.date_input(key=f'slate_date_{contest_id}').set_value(now.date()).run()
    assert decision(fresh).solver_decision == 'selectable'
    current += timedelta(hours=6, minutes=1)
    fresh.button(key='slate_refresh').click().run()
    assert not fresh.exception and decision(fresh).solver_decision == 'missing_or_invalid_projection'
