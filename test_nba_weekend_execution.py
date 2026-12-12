"""Controls for the ordinary slate path and reviewed owner observations."""
from base64 import b64encode
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import json

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from nba_reviewed_availability import ARTIFACT, AUDIT, availability_widget_key, read_availability
from nba_scoring_inputs import CEILING_UPLOAD, agreement_widget_key, replay_scoring_inputs
from slate_execution import pack
from slate_import import reconcile_exports
from slate_research import ET
from test_nba_csv_pipeline_integration import synthetic_exports


def test_classic_two_by_two_and_reviewed_availability_survive_recovery(monkeypatch):
    contest, daily = synthetic_exports()
    pool, _, _ = reconcile_exports(contest, daily)
    first = datetime(2026, 12, 12, 19, tzinfo=ET)
    now = first - timedelta(hours=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    def note(row, status, when):
        return dict(player=row.fanduel_name, team=row.team, game=row.game, source='Fixture NBA report',
                    independent_group='nba', official=True, observed_at=when.isoformat(),
                    status=status, starter='', role='', minutes=None)

    official = [note(pool.iloc[i], status, now - timedelta(minutes=20))
                for i, status in enumerate(('probable', 'questionable', 'out'))]
    schedule = [dict(awayTeam={'teamTricode': away}, homeTeam={'teamTricode': home},
                     gameTimeUtc=(first + timedelta(hours=i)).isoformat(), gameStatus=1)
                for i, (away, home) in enumerate(game.split('@') for game in pool.game.unique())]
    monkeypatch.setattr('site_ui.datetime', Clock)
    monkeypatch.setattr('site_ui.public_slate_schedule', lambda _: schedule)
    monkeypatch.setattr('site_ui.public_research', lambda *_: (official.copy(), [], []))
    monkeypatch.setattr('site_ui.public_rotations', lambda *_: ([], 'Fixture'))
    monkeypatch.setattr('site_ui.extended_rotations', lambda *_: ([], 'Fixture'))
    monkeypatch.setattr('slate_research.get_reference_research', lambda *_: ({}, {}))
    monkeypatch.setattr('slate_execution_ui._model_revision', lambda: 'a' * 40)
    monkeypatch.setattr('slate_execution_ui._root', lambda: None)
    monkeypatch.setattr('site_ui.render_history_panel', lambda: pd.DataFrame())
    monkeypatch.setattr('site_ui.render_slate_archive', lambda *_, **__: None)
    original = b'controlled operator evidence bytes'
    digest = sha256(original).hexdigest()
    packet = dict(version=1, slate_date=now.date().isoformat(),
                  contest_sha256=sha256(contest).hexdigest(), daily_sha256=sha256(daily).hexdigest(),
                  captures={digest: b64encode(original).decode()}, records=[])
    for i, advisory in enumerate(('questionable', 'available', 'available')):
        row = pool.iloc[i]
        packet['records'].append(dict(fanduel_id=row.fanduel_id, player=row.fanduel_name,
                                      team=row.team, game=row.game, status=advisory, source='Fixture notification',
                                      review_reason='Exact player and game checked', capture_sha256=digest,
                                      observed_at=(now - timedelta(minutes=5)).isoformat(), retrieved_at=now.isoformat()))
    raw_packet = json.dumps(packet).encode()
    with pytest.raises(ValueError, match='exact slate'):
        read_availability(raw_packet, contest, daily + b'\n', now.date())
    path = str(Path(__file__).with_name('app_staging.py'))
    app = AppTest.from_file(path, default_timeout=14).run()
    app.file_uploader(key='slate_contest').upload('2026-12-12-contest.csv', contest, 'text/csv')
    app.file_uploader(key='slate_daily').upload('daily.csv', daily, 'text/csv').run()
    assert app.selectbox(key='nba_classic_lineup_count').value == 4
    app.selectbox(key='nba_classic_lineup_count').set_value(2).run()
    app.slider(key='slate_overlap').set_value(6).run()
    app.file_uploader(key=availability_widget_key(contest)).upload('availability.json', raw_packet, 'application/json').run()
    # The optional Q/OUT rows have no reviewed ceiling. They cannot enter this strict solve.
    ceilings = pool.iloc[1:].query('fanduel_id != "99999-1001" and fanduel_id != "99999-1002"')
    ceiling_raw = ceilings[['fanduel_id']].assign(ceiling_fd_points=90).to_csv(index=False).encode()
    upload = next(w for w in app.file_uploader if w.key.startswith('slate_manual_ceiling'))
    upload.upload('ceilings.csv', ceiling_raw, 'text/csv').run()
    app.button(key='slate_optimize').click().run()
    assert not app.exception and not app.error
    checkpoint = app.session_state['nba_execution']
    files = checkpoint[1]
    settings = json.loads(files['nba_solver_settings.json'])
    assert (settings['requested_lineups'], settings['max_overlap'], settings['objective']) == (2, 6, 'gpp_objective')
    scored, _ = replay_scoring_inputs(files['nba_scoring_inputs.json'], contest, daily, now.date())
    assert scored.questionable_hold.iloc[:3].tolist() == [True, True, False]
    assert scored.prelock_status.iloc[:3].tolist() == ['probable', 'questionable', 'out']
    assert files[CEILING_UPLOAD] == ceiling_raw and files[ARTIFACT] == raw_packet
    assert pd.read_csv(BytesIO(files[AUDIT])).disposition.tolist() == [
        'Unresolved availability conflict', 'Unresolved availability conflict', 'Existing ineligibility remains in force']
    seasoned = pd.read_csv(BytesIO(files['nba_candidates.csv']))
    assert len(seasoned) == 18 and set(seasoned.fanduel_id).isdisjoint(pool.fanduel_id.iloc[:3])

    fresh = AppTest.from_file(path, default_timeout=14).run()
    fresh.file_uploader(key='nba_checkpoint_upload').upload('checkpoint.zip', pack(checkpoint), 'application/zip').run()
    fresh.button(key='nba_checkpoint_recover').click().run()
    fresh.button(key='nba_checkpoint_continue').click().run()
    assert not fresh.exception and fresh.selectbox(key='nba_classic_lineup_count').value == 2
    assert fresh.slider(key='slate_overlap').value == 6 and fresh.checkbox(key='slate_gpp').value
    fresh.button(key='slate_optimize').click().run()
    assert fresh.session_state['nba_execution'][1]['nba_fanduel_upload.csv'] == files['nba_fanduel_upload.csv']

    fresh.checkbox(key=agreement_widget_key(now.date(), contest, daily)).check().run()
    fresh.checkbox(key='slate_conditional_' + sha256(contest).hexdigest()).check().run()
    fresh.button(key='slate_optimize').click().run()
    updated = fresh.session_state['nba_execution'][1]
    assert json.loads(updated['nba_solver_settings.json'])['numerical_policy'] == 'agreement'
    assert json.loads(updated['nba_solver_settings.json'])['requested_lineups'] == 2
    decisions = pd.read_csv(BytesIO(updated['nba_solver_pool.csv'])).solver_decision
    assert decisions.iloc[:3].tolist() == ['selectable', 'selectable', 'ineligible']

    now += timedelta(minutes=2)
    official.append(note(pool.iloc[0], 'available', now - timedelta(minutes=1)))
    official.append(note(pool.iloc[1], 'out', now - timedelta(minutes=1)))
    fresh.checkbox(key='slate_conditional_' + sha256(contest).hexdigest()).uncheck().run()
    current = pd.read_csv(BytesIO(fresh.session_state['nba_execution'][1]['nba_solver_pool.csv']))
    assert current.solver_decision.iloc[:3].tolist() == ['selectable', 'ineligible', 'ineligible']
    assert 'nba_candidates.csv' not in fresh.session_state['nba_execution'][1]
