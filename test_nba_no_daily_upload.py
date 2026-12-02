"""An explicitly omitted DAILY input survives the normal NBA site and ZIP recovery."""
from datetime import date
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pandas as pd
import pytest

from slate_execution import new_execution, pack, unpack
from slate_import import reconcile_exports
from test_nba_csv_pipeline_integration import synthetic_exports


def test_fanduels_full_identity_pool_when_daily_is_omitted():
    contest, daily = synthetic_exports()
    full, contest_id, _ = reconcile_exports(contest, daily)
    without, omitted_id, extras = reconcile_exports(contest, b'')
    identity = ['fanduel_id', 'fanduel_name', 'salary', 'team', 'game', 'roster_eligibility']
    pd.testing.assert_frame_equal(without[identity], full[identity])
    assert omitted_id == contest_id and extras == 0
    assert without[['projected_fd_points', 'projected_minutes']].isna().all().all()
    assert without.import_issue.eq('DAILY export not provided').all()


def test_empty_daily_checkpoint_requires_explicit_nba_omission():
    kwargs = dict(names=['contest.csv', None], observed_at='2026-11-30T19:00:00Z', model_version=None)
    with pytest.raises(ValueError):
        new_execution('NBA', date(2026, 11, 30), '99999', b'contest', b'', **kwargs)
    with pytest.raises(ValueError):
        new_execution('NFL', date(2026, 11, 30), '99999', b'contest', b'', daily_omitted=True, **kwargs)
    state = new_execution('NBA', date(2026, 11, 30), '99999', b'contest', b'', daily_omitted=True, **kwargs)
    assert unpack(pack(state)) == state
    with pytest.raises(ValueError):
        unpack(pack(({key: value for key, value in state[0].items() if key != 'daily_omitted'}, state[1])))


def test_site_requires_opt_in_and_restores_no_daily_mode_from_zip(monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr('slate_execution_ui._model_revision', lambda: 'a' * 40)
    monkeypatch.setattr('site_ui.public_research', lambda day, stamp: ([], [], []))
    monkeypatch.setattr('site_ui.public_rotations', lambda day, games: ([], 'No fixture history'))
    monkeypatch.setattr('site_ui.public_slate_schedule', lambda day: [])
    contest, _ = synthetic_exports()
    path = str(Path(__file__).with_name('app_staging.py'))
    first = AppTest.from_file(path).run()
    first.file_uploader(key='slate_contest').upload('2026-11-30-contest.csv', contest, 'text/csv').run()
    assert 'nba_execution' not in first.session_state
    first.checkbox(key='slate_without_daily').check().run()
    assert not first.exception
    state = first.session_state['nba_execution']
    manifest, files = state
    assert manifest['daily_omitted'] and manifest['original_names'] == ['2026-11-30-contest.csv', None]
    assert files['contest.csv'] == contest and files['daily.csv'] == b''
    assert manifest['stages']['import']['evidence']['daily.csv'] == sha256(b'').hexdigest()
    scored = pd.read_csv(BytesIO(files['nba_reviewed_scores.csv']))
    assert len(scored) == 36 and scored.adjusted_fd_points.isna().all()

    fresh = AppTest.from_file(path).run()
    fresh.file_uploader(key='nba_checkpoint_upload').upload('checkpoint.zip', pack(state), 'application/zip').run()
    fresh.button(key='nba_checkpoint_recover').click().run()
    fresh.button(key='nba_checkpoint_continue').click().run()
    assert not fresh.exception and fresh.checkbox(key='slate_without_daily_1').value
    assert fresh.session_state['nba_execution'][0]['daily_omitted']
    assert fresh.session_state['nba_original_checkpoint'][3] == pack(state)
    fresh.run()
    assert not fresh.exception and fresh.session_state['nba_execution'][1]['daily.csv'] == b''
