"""An explicitly omitted DAILY input survives the normal NBA site and ZIP recovery."""
from datetime import date, datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import pandas as pd
import pytest

from slate_execution import new_execution, pack, unpack
from slate_import import reconcile_exports
from slate_research import DFF, ET, PROPSIMS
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


@pytest.mark.parametrize('supported', [False, True])
def test_site_requires_opt_in_and_restores_no_daily_mode_from_zip(monkeypatch, supported):
    from streamlit.testing.v1 import AppTest

    now = datetime(2026, 11, 30, 15, tzinfo=ET)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    def unexpected_network(*args, **kwargs):
        pytest.fail('The frozen upload and recovery fixture attempted a network connection.')

    def unexpected_solve(*args, **kwargs):
        pytest.fail('Continuing the saved checkpoint attempted to regenerate candidates.')

    monkeypatch.setattr('socket.socket.connect', unexpected_network)
    monkeypatch.setattr('site_ui.datetime', Clock)
    monkeypatch.setattr('slate_execution_ui._model_revision', lambda: 'a' * 40)
    monkeypatch.setattr('site_ui.public_rotations', lambda day, games: ([], 'No fixture history'))
    # The complete same-day schedule opens the optional longer window automatically.
    monkeypatch.setattr('site_ui.extended_rotations', lambda day, games: ([], 'No extended fixture history'))
    monkeypatch.setattr('slate_research.get_reference_research', lambda *args: ({}, {}))
    contest, _ = synthetic_exports()
    pool, _, _ = reconcile_exports(contest, b'')
    forecasts = [dict(player=row.fanduel_name, team=row.team, game=row.game, source=source,
                      points=50 - index + delta, paired_minutes=30, projection_basis='unconditional',
                      published_at=(now - timedelta(hours=1)).isoformat(), retrieved_at=(now - timedelta(minutes=30)).isoformat())
                 for index, row in enumerate(pool.itertuples()) for source, delta in ((DFF, 0), (PROPSIMS, 1))]
    monkeypatch.setattr('site_ui.public_research', lambda day, stamp: ([], forecasts if supported else [], []))
    schedule = [dict(awayTeam={'teamTricode': away}, homeTeam={'teamTricode': home},
                     gameTimeUtc=(now + timedelta(hours=4)).isoformat(), gameStatus=1)
                for away, home in (game.split('@') for game in pool.game.unique())]
    monkeypatch.setattr('site_ui.public_slate_schedule', lambda day: schedule)
    path = str(Path(__file__).with_name('app_staging.py'))
    # Streamlit's three-second default is shared with the UI's complete pool
    # review and ZIP processing. Preserve the assertions on slower CI runners.
    first = AppTest.from_file(path, default_timeout=15).run()
    first.file_uploader(key='slate_contest').upload('2026-11-30-contest.csv', contest, 'text/csv').run()
    assert 'nba_execution' not in first.session_state
    first.checkbox(key='slate_without_daily').check().run()
    assert not first.exception
    if supported:
        first.button(key='slate_optimize').click().run()
        assert not first.exception and not first.error
    state = first.session_state['nba_execution']
    manifest, files = state
    assert manifest['daily_omitted'] and manifest['original_names'] == ['2026-11-30-contest.csv', None]
    assert files['contest.csv'] == contest and files['daily.csv'] == b''
    assert manifest['stages']['import']['evidence']['daily.csv'] == sha256(b'').hexdigest()
    scored = pd.read_csv(BytesIO(files['nba_reviewed_scores.csv']))
    assert len(scored) == 36 and scored.projected_fd_points.isna().all()
    players = pd.read_csv(BytesIO(files['nba_player_coverage_queue.csv'])).set_index('fanduel_id')
    sources = json.loads(files['nba_source_acquisition.json'])
    games = pd.read_csv(BytesIO(files['nba_scoring_coverage_by_game.csv'])).set_index('game')
    assert set(players.index) == set(pool.fanduel_id)
    assert games.contest_rows.to_dict() == pool.groupby('game').size().to_dict()
    assert games.filter(like='solver_').sum(axis=1).eq(games.contest_rows).all()
    assert games.daily_baseline_usable.eq(0).all() and games.blend_applied.eq(0).all()
    assert games.solver_selectable.sum() == games.fallback_applied.sum() == (36 if supported else 0)
    assert sum(sources['returned_point_rows'].values()) == (72 if supported else 0)
    if supported:
        assert scored.fallback_projection_applied.all()
        candidates = pd.read_csv(BytesIO(files['nba_candidates.csv']))
        assert len(candidates) == 36 and candidates.lineup.nunique() == 4 and candidates.solver_optimal.all()
        assert candidates.fallback_method.eq('independent_points').all()
    else:
        assert scored.adjusted_fd_points.isna().all()

    monkeypatch.setattr('site_ui.generate_and_challenge', unexpected_solve)
    fresh = AppTest.from_file(path, default_timeout=15).run()
    fresh.file_uploader(key='nba_checkpoint_upload').upload('checkpoint.zip', pack(state), 'application/zip').run()
    fresh.button(key='nba_checkpoint_recover').click().run()
    fresh.button(key='nba_checkpoint_continue').click().run()
    assert not fresh.exception and fresh.checkbox(key='slate_without_daily_1').value
    assert fresh.session_state['nba_execution'][0]['daily_omitted']
    checkpoint = fresh.session_state['nba_original_checkpoint'][3]
    assert checkpoint == pack(state)
    _, recovered = unpack(checkpoint)
    for name in ('nba_scoring_coverage_by_game.csv', 'nba_player_coverage_queue.csv', 'nba_source_acquisition.json'):
        assert recovered[name] == files[name]
    fresh.run()
    assert not fresh.exception and fresh.session_state['nba_execution'][1]['daily.csv'] == b''
    if supported:
        assert fresh.session_state['nba_recovered_candidate_execution'][1]['nba_candidates.csv'] == files['nba_candidates.csv']
