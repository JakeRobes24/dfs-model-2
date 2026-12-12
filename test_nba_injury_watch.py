"""Official watch triggers the existing site score path without waiting for the cached batch."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from model import SLOTS, allowed_slots
from nba_classic_rules import legal_team_counts
from nba_injury_watch import report_window, restore_watch_records
from slate_execution import pack
from slate_research import DFF, ET, INJURY_HOST, PROPSIMS
from test_nba_csv_pipeline_integration import synthetic_exports


APP = Path(__file__).with_name('app_staging.py')
FIRST = datetime(2026, 12, 3, 19, tzinfo=ET)
GAMES = ('ATL@BOS', 'NYK@CHI')
SCHEDULE = [
    dict(awayTeam={'teamTricode': game.split('@')[0]}, homeTeam={'teamTricode': game.split('@')[1]},
         gameTimeUtc=(FIRST + timedelta(hours=index)).isoformat(), gameStatus=1)
    for index, game in enumerate(GAMES)
]


def test_restored_watch_keeps_original_league_clocks_and_reconciles_identity():
    pool = pd.DataFrame([dict(fanduel_id='99999-1000', fanduel_name='Fixture Player', team='ATL', game='ATL@BOS')])
    published = (FIRST - timedelta(minutes=15)).isoformat()
    row = dict(player='Fixture Player', team='ATL', game='ATL@BOS', independent_group='nba', official=True,
               source='https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-03_06_45PM.pdf',
               status='out', minutes=None, published_at=published, observed_at=published,
               raw_sha256='a' * 64, retrieved_at=(FIRST - timedelta(minutes=14)).isoformat(),
               slate_date=FIRST.date().isoformat())
    damaged = [dict(row, source=row['source'].replace('06_45PM', '06_15PM')),
               dict(row, team='BOS'), dict(row, raw_sha256='invalid'),
               dict(row, retrieved_at=(FIRST + timedelta(minutes=1)).isoformat()),
               dict(row, fanduel_id='99999-1001')]
    raw = json.dumps({'records': [row, *damaged]}).encode()
    assert restore_watch_records(raw, pool, FIRST.date(), FIRST) == [dict(row, fanduel_id='99999-1000')]
    assert not restore_watch_records(raw, pool, FIRST.date(), FIRST + timedelta(hours=7))


def test_injury_watch_limits_requests_to_verified_open_game_window():
    before = FIRST - timedelta(minutes=31)
    soon = FIRST - timedelta(minutes=4)
    assert not report_window(SCHEDULE, GAMES, set(), True, before, FIRST.date())
    assert not report_window(SCHEDULE, GAMES, set(), False, soon, FIRST.date())
    assert report_window(SCHEDULE, GAMES, set(), True, soon, FIRST.date()) == {'ATL/BOS', 'CHI/NYK'}
    assert report_window(SCHEDULE, GAMES, {'ATL/BOS'}, True, FIRST, FIRST.date()) == {'CHI/NYK'}
    assert not report_window(SCHEDULE, GAMES, {'ATL/BOS', 'CHI/NYK'}, True, FIRST, FIRST.date())


def test_news_leads_are_archived_before_official_refresh_reaches_optimizer(monkeypatch):
    from public_player_news_ui import supplemental_news_artifact

    now = FIRST - timedelta(minutes=22, seconds=30)
    issued = now - timedelta(seconds=30)
    player = 'Fixture Player 2'
    fanduel_id = '99999-1002'
    requests = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    def public_research(slate, cutoff):
        requests.append(cutoff)
        notes = [dict(player=player, team='NYK', game='NYK@CHI', source='NBA fixture',
                      independent_group='nba', official=True, observed_at=issued.isoformat(),
                      retrieved_at=issued.isoformat(), status='out', starter='', role='', minutes=None)]
        return notes if cutoff >= issued else [], [], [('NBA injury report', 'Fixture')]

    capture_time = now.isoformat()
    editorial = dict(retrieved_at=capture_time, items=[
        dict(sports=['NBA'], injury_keyword=True, published_at=issued.isoformat(),
             headline=f'{player} injury update', summary='Editorial lead'),
    ])
    trend = dict(sport='NBA', retrieved_at=capture_time, sources={}, attribution='Sleeper',
                 items=[dict(player=player, team='NYK', headline=f'{player} · 25 roster adds',
                             map_context={'injury_status': 'Out'})])
    monkeypatch.setattr('site_ui.datetime', Clock)
    monkeypatch.setattr('public_player_news_ui.datetime', Clock)
    monkeypatch.setattr('site_ui.public_research', public_research)
    monkeypatch.setattr('site_ui.public_slate_schedule', lambda day: SCHEDULE)
    monkeypatch.setattr('site_ui.public_rotations', lambda *args: ([], 'Fixture'))
    monkeypatch.setattr('site_ui.extended_rotations', lambda *args: ([], 'Fixture'))
    monkeypatch.setattr('site_ui.render_slate_archive', lambda *args, **kwargs: None)
    monkeypatch.setattr('slate_research.get_reference_research', lambda *args: ({}, {}))
    monkeypatch.setattr('public_player_news_ui._supplemental_attempts',
                        lambda sport: {'Bleacher Report': (editorial, None), 'Sleeper': (trend, None)})
    contest, daily = synthetic_exports()
    app = AppTest.from_file(str(APP), default_timeout=40).run()
    app.file_uploader(key='slate_contest').upload(f'{FIRST.date()}-contest.csv', contest, 'text/csv')
    app.file_uploader(key='slate_daily').upload('daily.csv', daily, 'text/csv').run()
    before = app.session_state['nba_execution'][1]['nba_reviewed_scores.csv']
    artifact = supplemental_news_artifact('NBA')
    app.button(key=artifact).click().run()
    assert not app.exception and not app.error
    pending = app.session_state['nba_execution'][1]
    assert pending['nba_reviewed_scores.csv'] == before
    assert any('1 recent headlines' in caption.value for caption in app.caption)
    assert any('1 name and team matches' in caption.value for caption in app.caption)
    assert requests[-1] < issued

    app.button(key='nba_news_official_refresh').click().run()
    assert not app.exception and not app.error and requests[-1] == now
    reviewed = app.session_state['nba_execution'][1]
    assert reviewed[artifact] == pending[artifact]
    scores = pd.read_csv(BytesIO(reviewed['nba_reviewed_scores.csv'])).set_index('fanduel_id')
    assert scores.at[fanduel_id, 'prelock_status'] == 'out'
    assert scores.at[fanduel_id, 'adjusted_fd_points'] == 0
    app.button(key='slate_optimize').click().run()
    assert not app.exception and not app.error
    final = app.session_state['nba_execution'][1]
    candidates = pd.read_csv(BytesIO(final['nba_candidates.csv']))
    assert candidates.lineup.nunique() == 4 and fanduel_id not in set(candidates.fanduel_id)
    assert final[artifact] == pending[artifact]


def test_site_watch_retracts_stale_points_and_guides_legal_late_swap(monkeypatch):
    initial_review = FIRST - timedelta(minutes=22)
    now = [initial_review]
    available_at = FIRST - timedelta(minutes=29)
    scratch_at = FIRST - timedelta(minutes=4)
    repeated_at = FIRST - timedelta(minutes=3)
    unavailable_at = FIRST - timedelta(minutes=1, seconds=30)
    requests = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0].astimezone(tz) if tz else now[0].replace(tzinfo=None)

    def note(status, issued):
        filename = issued.strftime('%Y-%m-%d_%I_%M%p')
        return dict(player='Fixture Player 2', team='NYK', game='NYK@CHI', official=True,
                    observed_at=issued.isoformat(), published_at=issued.isoformat(), slate_date=issued.date().isoformat(),
                    source=f'{INJURY_HOST}/referee/injury/Injury-Report_{filename}.pdf',
                    raw_sha256=sha256(filename.encode()).hexdigest(),
                    independent_group='nba', status=status, starter='', role='', minutes=None)

    def read_official(slate, cutoff):
        requests.append(cutoff)
        if cutoff == unavailable_at:
            raise TimeoutError('Fixture report request timed out')
        last = note('out', scratch_at) if cutoff >= scratch_at else note('available', available_at)
        return ([last, note('out', repeated_at)] if cutoff >= repeated_at else [last]), 'League fixture'

    def ordinary_research(slate, cutoff):
        estimates = [dict(player='Fixture Player 6', team='NYK', game='NYK@CHI',
                          source=source, observed_at=available_at.isoformat(),
                          published_at=available_at.isoformat(), retrieved_at=initial_review.isoformat(),
                          projection_basis='unconditional', fallback_basis_attested=True,
                          forecast_statistic='median' if source == PROPSIMS else 'mean', points=48)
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

    assert reviewed().at['99999-1002', 'prelock_status'] == 'available'
    assert reviewed().at['99999-1006', 'projection_source_count'] == 2
    assert reviewed().at['99999-1006', 'adjusted_fd_points'] == pytest.approx(45.6)
    app.button(key='slate_optimize').click().run()
    assert not app.exception and not app.error
    initial = app.session_state['slate_results'][1][0]
    initial_teammate = initial.loc[initial.fanduel_id.eq('99999-1006'), 'adjusted_fd_points']
    assert not initial_teammate.empty and initial_teammate.tolist() == pytest.approx([45.6] * len(initial_teammate))
    entered_number = initial.loc[initial.fanduel_id.eq('99999-1002'), 'lineup'].iloc[0]
    entered = initial.loc[initial.lineup.eq(entered_number), ['slot', 'fanduel_id']]
    now[0] = FIRST - timedelta(minutes=3, seconds=30)
    app.run()
    assert not app.exception and not app.error, [str(err) for err in (*app.exception, *app.error)]
    assert requests == [initial_review, now[0]]
    assert reviewed().at['99999-1002', 'prelock_status'] == 'out'
    assert reviewed().at['99999-1002', 'adjusted_fd_points'] == 0.0
    assert reviewed().at['99999-1006', 'projection_source_count'] == 0
    assert reviewed().at['99999-1006', 'adjusted_fd_points'] == pytest.approx(44.0)
    assert 'slate_results' not in app.session_state
    assert any('Fixture Player 2 (out)' in warning.value for warning in app.warning)
    artifact = 'nba_injury_watch_receipt.json'
    receipt = json.loads(app.session_state['nba_execution'][1][artifact])
    change = receipt['latest_change']
    assert change['detected_at'] == now[0].isoformat()
    assert change['changes'][0]['published_at'] == scratch_at.astimezone(timezone.utc).isoformat()
    assert change['changes'][0]['previous_status'] == 'available'
    assert change['changes'][0]['publication_to_detection_seconds'] == 30

    # Start a fresh app with only the ZIP. It must apply the saved scratch even
    # though the ordinary research cache still returns the earlier clearance.
    checkpoint = pack(app.session_state['nba_execution'])
    recovered = AppTest.from_file(str(APP), default_timeout=40).run()
    recovered.file_uploader(key='nba_checkpoint_upload').upload('checkpoint.zip', checkpoint, 'application/zip').run()
    recovered.button(key='nba_checkpoint_recover').click().run()
    recovered.button(key='nba_checkpoint_continue').click().run()
    assert not recovered.exception and not recovered.error
    restored = recovered.session_state['nba_execution'][1]
    assert restored['nba_injury_watch_receipt.json'] == app.session_state['nba_execution'][1][artifact]
    assert restored['contest.csv'] == contest and restored['daily.csv'] == daily
    restored_scores = pd.read_csv(BytesIO(restored['nba_reviewed_scores.csv'])).set_index('fanduel_id')
    assert restored_scores.at['99999-1002', 'prelock_status'] == 'out'
    assert restored_scores.at['99999-1006', 'adjusted_fd_points'] == pytest.approx(44.0)

    now[0] = FIRST - timedelta(minutes=2, seconds=30)
    app.run()
    assert not app.exception and len(requests) == 3
    assert json.loads(app.session_state['nba_execution'][1][artifact])['latest_change'] == change

    now[0] = unavailable_at
    app.run()
    assert not app.exception and len(requests) == 4
    assert 'Unavailable' in json.loads(app.session_state['nba_execution'][1][artifact])['status']
    assert reviewed().at['99999-1002', 'prelock_status'] == 'out'
    assert reviewed().at['99999-1006', 'adjusted_fd_points'] == pytest.approx(44.0)
    now[0] = FIRST - timedelta(seconds=30)
    app.run()
    retry = json.loads(app.session_state['nba_execution'][1][artifact])
    assert not app.exception and len(requests) == 5
    assert retry['status'] == 'League fixture' and retry['latest_change'] == change

    # A saved entry can still contain the scratched player. Solve against the
    # updated pool with the first game's exact positions already locked.
    now[0] = FIRST + timedelta(minutes=40)
    app.run()
    app.radio(key='slate_swap_entry_method').set_value('Upload CSV').run()
    app.file_uploader(key='slate_late_swap').upload('entered.csv', entered.to_csv(index=False).encode(),
                                                   'text/csv').run()
    app.button(key='slate_late_swap_run').click().run()
    assert not app.exception and not app.error, [str(err) for err in (*app.exception, *app.error)]
    assert app.button(key='slate_optimize').disabled
    files = app.session_state['nba_execution'][1]
    swap = pd.read_csv(BytesIO(files['nba_entered_swap.csv']))
    final_pool = reviewed()
    locked = set(entered.fanduel_id) & set(final_pool.loc[final_pool.game.eq('ATL@BOS')].index)
    assert locked and set(swap.loc[swap.locked, 'fanduel_id']) == locked
    assert swap.loc[swap.locked, 'fanduel_id'].equals(swap.loc[swap.locked, 'entered_fanduel_id'])
    assert '99999-1002' not in set(swap.fanduel_id)
    assert swap.fanduel_id.nunique() == len(SLOTS) and swap.slot.tolist() == SLOTS
    assert swap.salary.sum() <= 60000 and legal_team_counts(swap.team)
    for row in swap.itertuples():
        assert row.slot in allowed_slots(final_pool.at[row.fanduel_id, 'roster_eligibility'])
    assert json.loads(files['nba_swap_actions.json'])
    assert any('ordered replacements' in item.value for item in app.caption)

    app.file_uploader(key='nba_swap_peer_entries').upload('invalid-peers.csv', b'entry\nother\n', 'text/csv').run()
    assert app.button(key='slate_late_swap_run').disabled
    assert not any('ordered replacements' in item.value for item in app.caption)
    assert any('Other entries could not be reconciled' in item.value for item in app.error)

    now[0] = FIRST + timedelta(hours=1, minutes=1)
    app.run()
    assert not app.exception and len(requests) == 6
    assert any('watch ended' in item.value for item in app.caption)
    public_injury_watch.clear()
