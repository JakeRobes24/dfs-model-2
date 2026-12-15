"""Round trip the opt-in component forecast through the ordinary NBA site."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from nba_position_component_ui import ARTIFACT
from nba_scoring_inputs import replay_scoring_inputs
from slate_execution import pack
from slate_import import reconcile_exports
from slate_research import ET
from test_nba_csv_pipeline_integration import synthetic_exports


APP = Path(__file__).with_name('app_staging.py')


def test_shadow_roundtrip_keeps_original_scores_optimizer_and_saved_date(monkeypatch):
    clock = [datetime(2026, 12, 2, 17, tzinfo=ET)]
    slate = clock[0].date()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz) if tz else clock[0].replace(tzinfo=None)

    for name in ('DFS_HISTORY_OWNER_EMAIL', 'DFS_ACTIVE_SLATE_DIR', 'DFS_HISTORY_DB'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr('site_ui.datetime', Clock)
    monkeypatch.setattr('slate_execution_ui._now', lambda: clock[0].astimezone(timezone.utc).isoformat())
    monkeypatch.setattr('slate_execution_ui._model_revision', lambda: 'a' * 40)
    monkeypatch.setattr('site_ui.render_slate_archive', lambda *args, **kwargs: None)
    monkeypatch.setattr('slate_research.get_reference_research', lambda *args: ({}, {}))
    monkeypatch.setattr('site_ui.public_research', lambda *args: ([], [], []))
    contest, daily = synthetic_exports()
    pool, _, _ = reconcile_exports(contest, daily)
    player = pool.iloc[0]
    schedule = [
        dict(awayTeam={'teamTricode': game.split('@')[0]}, homeTeam={'teamTricode': game.split('@')[1]},
             gameTimeUtc=(clock[0] + timedelta(hours=3 + index)).isoformat(), gameStatus=1)
        for index, game in enumerate(pool.game.unique())
    ]
    monkeypatch.setattr('site_ui.public_slate_schedule', lambda day: schedule)
    observed = (clock[0] - timedelta(hours=1)).isoformat()
    boxes = []
    for rank in range(1, 7):
        game_id = f'002260000{rank}'
        boxes.append(dict(
            player=player.fanduel_name, nba_id='1234', team=player.team, game=player.game,
            game_date=slate - timedelta(days=rank), game_id=game_id, position='G',
            prior_team_regular_game_rank=rank, prior_team_game_rank=rank, minutes=30,
            source=f'https://www.nba.com/game/fixture-{game_id}/box-score',
            effective_basis='verified_final_observation', effective_at=observed,
            retrieved_at=observed, published_at=None, started=True,
            points=22, reboundsTotal=4, assists=7, steals=1, blocks=0, turnovers=2,
            fieldGoalsAttempted=17, freeThrowsAttempted=4,
        ))
    monkeypatch.setattr('site_ui.public_rotations', lambda *args: ([], 'No regular fixture rotation'))
    monkeypatch.setattr('site_ui.extended_rotations', lambda *args: (boxes, 'Extended fixture'))
    monkeypatch.setattr('site_ui.public_historical_roles', lambda rows, *_:
                        (rows, dict(known=6, total=6, attempted_games=0, pending_games=0)))
    app = AppTest.from_file(str(APP), default_timeout=40).run()
    app.file_uploader(key='slate_contest').upload('original.csv', contest, 'text/csv')
    app.file_uploader(key='slate_daily').upload('daily.csv', daily, 'text/csv').run()
    assert not app.exception and not app.error
    assert app.button(key='freeze_component_shadow').disabled
    app.button(key='slate_optimize').click().run()
    prior_manifest, prior = app.session_state['nba_execution']
    assert ARTIFACT not in prior
    basis_key = 'component_shadow_minutes_' + sha256(contest).hexdigest()
    app.checkbox(key=basis_key).check().run()
    app.button(key='freeze_component_shadow').click().run()
    assert not app.exception and not app.error
    assert not any('Production-rate capture unavailable' in w.value for w in app.warning)
    execution = app.session_state['nba_execution']
    _, files = execution
    assert files['nba_candidates.csv'] == prior['nba_candidates.csv']
    assert files['nba_reviewed_scores.csv'] == prior['nba_reviewed_scores.csv']
    assert files['contest.csv'] == contest and files['daily.csv'] == daily
    raw = files[ARTIFACT]
    receipt = json.loads(raw)
    assert receipt['scoring_inputs_json'].encode() == prior['nba_scoring_inputs.json']
    assert receipt['settings']['include_questionable_scenario'] is False
    assert receipt['candidates_sha256'] == sha256(prior['nba_candidates.csv']).hexdigest()
    assert receipt['model_revision'] == prior_manifest['model_version']
    forecasts = pd.DataFrame(receipt['forecasts']).set_index('fanduel_id')
    assert set(forecasts.index) == set(pool.fanduel_id)
    selected = forecasts.loc[player.fanduel_id]
    assert selected.shadow_component_support == 'supported'
    assert selected.shadow_component_minutes == selected.reviewed_minutes == 30
    assert selected.shadow_component_p_play is None
    assert selected.shadow_component_conditional_fd != pytest.approx(selected.reviewed_points)
    assert forecasts.shadow_component_conditional_fd.notna().sum() == 1
    replayed, _ = replay_scoring_inputs(receipt['scoring_inputs_json'].encode(), contest, daily, slate)
    assert replayed.set_index('fanduel_id').adjusted_fd_points.to_dict() == forecasts.reviewed_points.to_dict()

    # Open a different slate first, then recover from a ZIP with undated filenames.
    clock[0] += timedelta(days=1)
    fresh = AppTest.from_file(str(APP), default_timeout=40).run()
    fresh.file_uploader(key='slate_contest').upload('different-contest.csv', contest, 'text/csv')
    fresh.file_uploader(key='slate_daily').upload('different-daily.csv', daily + b'\n', 'text/csv').run()
    active = fresh.session_state['nba_execution']
    fresh.file_uploader(key='nba_checkpoint_upload').upload('checkpoint.zip', pack(execution), 'application/zip').run()
    fresh.button(key='nba_checkpoint_recover').click().run()
    assert fresh.session_state['nba_execution'][1]['daily.csv'] == active[1]['daily.csv']
    assert fresh.session_state['nba_resume'][1][ARTIFACT] == raw
    fresh.button(key='nba_checkpoint_continue').click().run()
    assert not fresh.exception and not fresh.error
    assert fresh.file_uploader(key='slate_contest_1').value is None
    assert fresh.file_uploader(key='slate_daily_1').value is None
    assert fresh.date_input(key=f'slate_date_{receipt["contest_id"]}').value == slate
    fresh.run()
    assert not fresh.exception and not fresh.error
    restored_manifest, restored = fresh.session_state['nba_execution']
    assert restored_manifest['slate_date'] == slate.isoformat()
    assert restored['daily.csv'] == daily and restored[ARTIFACT] == raw
    assert fresh.session_state['nba_recovered_candidate_execution'][1]['nba_candidates.csv'] == prior['nba_candidates.csv']
    assert all(b.key != 'freeze_component_shadow' for b in fresh.button)
    fresh.button(key='slate_clear_uploads').click().run()
    assert not fresh.exception and 'slate_retained_uploads' not in fresh.session_state
    assert fresh.file_uploader(key='slate_contest_2').value is None
    assert fresh.file_uploader(key='slate_daily_2').value is None
