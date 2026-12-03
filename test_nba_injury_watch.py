"""Official watch triggers the existing site score path without waiting for the cached batch."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from nba_injury_watch import report_window
from slate_research import DFF, ET, PROPSIMS
from test_nba_csv_pipeline_integration import synthetic_exports


APP = Path(__file__).with_name('app_staging.py')
FIRST = datetime(2026, 12, 3, 19, tzinfo=ET)
GAMES = ('ATL@BOS', 'NYK@CHI')
SCHEDULE = [
    dict(awayTeam={'teamTricode': game.split('@')[0]}, homeTeam={'teamTricode': game.split('@')[1]},
         gameTimeUtc=(FIRST + timedelta(hours=index)).isoformat(), gameStatus=1)
    for index, game in enumerate(GAMES)
]


def test_injury_watch_limits_requests_to_verified_open_game_window():
    before = FIRST - timedelta(minutes=31)
    soon = FIRST - timedelta(minutes=4)
    assert not report_window(SCHEDULE, GAMES, set(), True, before, FIRST.date())
    assert not report_window(SCHEDULE, GAMES, set(), False, soon, FIRST.date())
    assert report_window(SCHEDULE, GAMES, set(), True, soon, FIRST.date()) == {'ATL/BOS', 'CHI/NYK'}
    assert report_window(SCHEDULE, GAMES, {'ATL/BOS'}, True, FIRST, FIRST.date()) == {'CHI/NYK'}
    assert not report_window(SCHEDULE, GAMES, {'ATL/BOS', 'CHI/NYK'}, True, FIRST, FIRST.date())


def test_ordinary_site_watch_admits_after_floor_scratch_retracts_stale_teammate_points(monkeypatch):
    now = [FIRST - timedelta(minutes=4, seconds=5)]
    available_at = FIRST - timedelta(minutes=12)
    scratch_at = FIRST - timedelta(minutes=3, seconds=45)
    repeated_at = FIRST - timedelta(minutes=2, seconds=45)
    unavailable_at = FIRST - timedelta(minutes=1, seconds=30)
    requests = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0].astimezone(tz) if tz else now[0].replace(tzinfo=None)

    def note(status, issued):
        return dict(player='Fixture Player 0', team='ATL', game='ATL@BOS', official=True,
                    observed_at=issued.isoformat(), source=f'https://nba.example/report/{issued.isoformat()}',
                    independent_group='nba', status=status, starter='', role='', minutes=None)

    def read_official(slate, cutoff):
        requests.append(cutoff)
        if cutoff == unavailable_at:
            raise TimeoutError('Fixture report request timed out')
        last = note('out', scratch_at) if cutoff >= scratch_at else note('available', available_at)
        return ([last, note('out', repeated_at)] if cutoff >= repeated_at else [last]), 'League fixture'

    def ordinary_research(slate, cutoff):
        estimates = [dict(player='Fixture Player 4', team='ATL', game='ATL@BOS',
                          source=source, observed_at=available_at.isoformat(), points=49)
                     for source in (DFF, PROPSIMS)]
        return [note('available', available_at)], estimates, [('NBA injury report', 'Prior fixture')]

    for name in ('DFS_HISTORY_OWNER_EMAIL', 'DFS_ACTIVE_SLATE_DIR', 'DFS_HISTORY_DB'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr('site_ui.datetime', Clock)
    monkeypatch.setattr('site_ui.public_research', ordinary_research)
    monkeypatch.setattr('site_ui.public_rotations', lambda *args: ([], 'Fixture'))
    monkeypatch.setattr('site_ui.public_slate_schedule', lambda date: SCHEDULE)
    monkeypatch.setattr('site_ui.render_slate_archive', lambda *args, **kwargs: None)
    monkeypatch.setattr('slate_research.get_reference_research', lambda *args: ({}, {}))
    monkeypatch.setattr('slate_research.league_injuries', read_official)
    from site_ui import public_injury_watch
    public_injury_watch.clear()
    contest, daily = synthetic_exports()
    app = AppTest.from_file(str(APP), default_timeout=40).run()
    app.file_uploader(key='slate_contest').upload(f'{FIRST.date()}-contest.csv', contest, 'text/csv')
    app.file_uploader(key='slate_daily').upload('daily.csv', daily, 'text/csv').run()
    assert not requests
    key = f'nba_watch_injuries_99999_{FIRST.date()}'
    app.checkbox(key=key).check().run()
    assert not app.exception and len(requests) == 1

    def reviewed():
        raw = app.session_state['nba_execution'][1]['nba_reviewed_scores.csv']
        return pd.read_csv(BytesIO(raw)).set_index('fanduel_id')

    assert reviewed().at['99999-1000', 'prelock_status'] == 'available'
    assert reviewed().at['99999-1004', 'adjusted_fd_points'] == pytest.approx(47.2)
    now[0] = FIRST - timedelta(minutes=3, seconds=30)
    app.run()
    assert not app.exception and not app.error, [str(err) for err in (*app.exception, *app.error)]
    assert requests == [FIRST - timedelta(minutes=4, seconds=5), now[0]]
    assert reviewed().at['99999-1000', 'prelock_status'] == 'out'
    assert reviewed().at['99999-1000', 'adjusted_fd_points'] == 0.0
    assert reviewed().at['99999-1004', 'adjusted_fd_points'] == pytest.approx(46.0)
    assert any('Fixture Player 0 (out)' in warning.value for warning in app.warning)
    artifact = 'nba_injury_watch_receipt.json'
    receipt = json.loads(app.session_state['nba_execution'][1][artifact])
    change = receipt['latest_change']
    assert change['detected_at'] == now[0].isoformat()
    assert change['changes'][0]['published_at'] == scratch_at.astimezone(timezone.utc).isoformat()

    now[0] = FIRST - timedelta(minutes=2, seconds=30)
    app.run()
    assert not app.exception and len(requests) == 3
    assert json.loads(app.session_state['nba_execution'][1][artifact])['latest_change'] == change

    now[0] = unavailable_at
    app.run()
    assert not app.exception and len(requests) == 4
    assert 'Unavailable' in json.loads(app.session_state['nba_execution'][1][artifact])['status']
    assert reviewed().at['99999-1000', 'prelock_status'] == 'out'
    assert reviewed().at['99999-1004', 'adjusted_fd_points'] == pytest.approx(46.0)
    now[0] = FIRST - timedelta(seconds=30)
    app.run()
    retry = json.loads(app.session_state['nba_execution'][1][artifact])
    assert not app.exception and len(requests) == 5
    assert retry['status'] == 'League fixture' and retry['latest_change'] == change

    now[0] = FIRST + timedelta(hours=1, minutes=1)
    app.run()
    assert not app.exception and len(requests) == 5
    assert any('watch ended' in item.value for item in app.caption)
    public_injury_watch.clear()
