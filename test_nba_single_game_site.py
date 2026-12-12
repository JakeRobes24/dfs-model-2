"""Exercise the NBA single-game website, export, and fresh-session recovery."""
from datetime import datetime, timedelta
from io import BytesIO, StringIO
from pathlib import Path
import csv
import json

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from capture_candidate_audit import validate_nba_capture_candidates
from slate_execution import CONFIG_BYTES, pack
from slate_import import reconcile_exports
from slate_research import ET
from test_nba_single_game_import import make_export, single_game_inputs


def test_single_game_site_solve_export_recovery_and_lock(monkeypatch):
    raw_contest, raw_daily = single_game_inputs()
    contest, daily = [], []
    for i in range(12):
        team = 'SAS' if i < 6 else 'BOS'
        pid, name = f'99998-{1000+i}', f'Fixture Player {i}'
        contest.append(dict(raw_contest[0], Id=pid, Nickname=name, Team=team,
                            Salary='6700', **{'MVP 1.5x Salary': '13100'}))
        if i != 11:
            daily.append(dict(raw_daily[0], Player=name, Team=team, Salary='6700', Fantasy=45-i))
    contest_bytes, daily_bytes = make_export(contest), make_export(daily)
    pool, _, _ = reconcile_exports(contest_bytes, daily_bytes)
    tip = datetime(2026, 12, 11, 19, tzinfo=ET)
    now = tip - timedelta(hours=1)
    schedule = [dict(awayTeam={'teamTricode': 'SAS'}, homeTeam={'teamTricode': 'BOS'},
                     gameTimeUtc=tip.isoformat(), gameStatus=1)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    official = dict(player='Fixture Player 0', team='SAS', game='SAS@BOS', source='Fixture official',
                    independent_group='nba', official=True, observed_at=(now-timedelta(minutes=3)).isoformat(),
                    status='out', starter='', role='', minutes=None)
    monkeypatch.setattr('site_ui.datetime', Clock)
    monkeypatch.setattr('site_ui.public_slate_schedule', lambda _: schedule)
    monkeypatch.setattr('site_ui.public_research', lambda *_: ([official], [], []))
    monkeypatch.setattr('site_ui.public_rotations', lambda *_: ([], 'Fixture'))
    monkeypatch.setattr('site_ui.extended_rotations', lambda *_: ([], 'Fixture'))
    monkeypatch.setattr('slate_research.get_reference_research', lambda *_: ({}, {}))
    monkeypatch.setattr('slate_execution_ui._model_revision', lambda: 'a' * 40)
    monkeypatch.setattr('slate_execution_ui._root', lambda: None)
    monkeypatch.setattr('site_ui.render_history_panel', lambda: pd.DataFrame())
    monkeypatch.setattr('site_ui.render_slate_archive', lambda *_, **__: None)

    app = str(Path(__file__).with_name('app_staging.py'))
    first = AppTest.from_file(app, default_timeout=14).run()
    first.file_uploader(key='slate_contest').upload('2026-12-11-contest.csv', contest_bytes, 'text/csv')
    first.file_uploader(key='slate_daily').upload('daily.csv', daily_bytes, 'text/csv').run()
    first.selectbox(key='nba_single_game_lineup_count').set_value(2).run()
    first.button(key='slate_optimize').click().run()
    assert not first.exception
    panels = {section.label for section in first.expander}
    assert 'Experimental simulated candidate comparison' in panels
    assert 'Full-pool lineup challenger' in panels
    assert 'Prepare injury contingencies' in panels
    assert 'Historical minutes and production sensitivity' not in panels
    assert 'Independent minutes and production sensitivity' not in panels
    checkpoint = first.session_state['nba_execution']
    files = checkpoint[1]
    settings = json.loads(files['nba_solver_settings.json'])
    assert settings['contest_format'] == 'single_game'
    assert settings['requested_lineups'] == 2 and settings['max_overlap'] == 5
    assert settings['slots'] == ['MVP', *(['UTIL'] * 5)]
    assert settings['solver_proven']
    assert files['contest.csv'] == contest_bytes and files['daily.csv'] == daily_bytes
    assert files['execution_policy.json'] == CONFIG_BYTES
    scores = pd.read_csv(BytesIO(files['nba_reviewed_scores.csv']))
    candidates = pd.read_csv(BytesIO(files['nba_candidates.csv']))
    assert len(candidates) == 12
    assert set(candidates.fanduel_id).isdisjoint({'99998-1000', '99998-1011'})
    assert candidates.groupby('lineup').salary.sum().eq(46600).all()
    assert candidates.loc[candidates.slot.eq('MVP'), 'salary'].eq(13100).all()
    assert candidates.loc[candidates.slot.eq('MVP'), 'score_multiplier'].eq(1.5).all()
    assert len(validate_nba_capture_candidates(scores, candidates)['lineups']) == 2
    rows = list(csv.reader(StringIO(files['nba_fanduel_upload.csv'].decode())))
    assert rows[0] == ['MVP - 1.5X Points', *(['UTIL'] * 5)]
    assert [r[0].split(':')[0] for r in rows[1:]] == candidates.query('slot == "MVP"').fanduel_id.to_list()

    fresh = AppTest.from_file(app, default_timeout=14).run()
    fresh.file_uploader(key='nba_checkpoint_upload').upload('checkpoint.zip', pack(checkpoint), 'application/zip').run()
    fresh.button(key='nba_checkpoint_recover').click().run()
    fresh.button(key='nba_checkpoint_continue').click().run()
    assert not fresh.exception
    assert fresh.selectbox(key='nba_single_game_lineup_count').value == 2
    assert fresh.slider(key='slate_single_game_overlap').value == 5
    assert fresh.session_state['nba_archived_candidate_reference'][1] == files['nba_candidates.csv']
    fresh.button(key='slate_optimize').click().run()
    assert fresh.session_state['nba_execution'][1]['nba_fanduel_upload.csv'] == files['nba_fanduel_upload.csv']
    now = tip
    fresh.run()
    assert fresh.button(key='slate_optimize').disabled
    assert 'slate_late_swap_run' not in {button.key for button in fresh.button}
