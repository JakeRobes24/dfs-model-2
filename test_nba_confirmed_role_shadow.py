from datetime import date, timedelta
from io import StringIO
import json

import pandas as pd
import pytest

from nba_confirmed_role_shadow import compare_frozen_role_shadow
from nba_window_shadow import attach_window_inputs
from prelock import review_prelock_evidence
from slate_replay_capture import build_replay_rows, capture_pool


SLATE = date(2026, 11, 30)
CAPTURE = '2026-11-30T23:30:00Z'
SCHEDULE = [{'awayTeam': {'teamTricode': 'BOS'}, 'homeTeam': {'teamTricode': 'NYK'},
             'gameTimeUtc': '2026-12-01T00:00:00Z'}]


@pytest.fixture
def slate_inputs():
    pool = pd.DataFrame([
        {'fanduel_id': f'900-{i}', 'fanduel_name': f'Player {i}', 'team': 'BOS', 'game': 'BOS@NYK',
         'eligible': True, 'prelock_status': 'available', 'prelock_starter': 'starter' if i <= 5 else '',
         'projected_minutes': 20., 'adjusted_minutes': 22., 'projected_fd_points': 28., 'adjusted_fd_points': 33.}
        for i in range(1, 7)
    ])
    notes = pd.DataFrame([
        {'fanduel_id': pid, 'source': 'RotoWire confirmed lineups', 'independent_group': 'rotowire',
         'observed_at': '2026-11-30T23:25:00Z', 'official': True, 'status': '',
         'starter': 'starter', 'role': '', 'minutes': None}
        for pid in pool.fanduel_id.iloc[:5]
    ])
    rotations = [
        {'nba_id': str(i), 'player': f'Player {i}', 'team': 'BOS', 'game': 'BOS@MIL',
         'game_date': (SLATE - timedelta(days=16 - j)).isoformat(),
         'minutes': 30. if started else 14., 'started': started,
         'source': f'https://www.nba.com/game/bos-vs-mil-{j}/box-score',
         'historical_role_source': 'NBA liveData'}
        for i in (1, 6)
        for j in range(8)
        for started in [(j < 4) if i == 1 else (j >= 4)]
    ]
    results = pool[['fanduel_id']].assign(
        outcome=['Played', 'Needs review', 'Needs review', 'Needs review', 'Needs review', 'Did not play'],
        nba_source=['Official final', '', '', '', '', 'Official final'],
        nba_actual_minutes=[28., None, None, None, None, None],
        nba_fd_points=[42., None, None, None, None, 0.],
        recorded_fd_points=[42., None, None, None, None, 0.])
    return pool, notes, rotations, results


def _capture(pool, notes, rotations):
    attached = attach_window_inputs(pool, rotations, SLATE)
    audit = review_prelock_evidence(attached, notes, CAPTURE)
    return capture_pool(attached, audit, SCHEDULE, SLATE, CAPTURE, ('a'*64, 'b'*64))


def test_confirmed_role_capture_and_grade_round_trip(slate_inputs):
    pool, notes, rotations, results = slate_inputs
    saved = _capture(pool, notes, rotations)
    assert saved.role_shadow_minutes.dropna().to_dict() == {0: 30., 5: 14.}
    assert saved.role_shadow_fd.dropna().to_dict() == {0: 45., 5: 21.}
    pd.testing.assert_frame_equal(saved[pool.columns], pool)
    persisted = pd.read_csv(StringIO(saved.to_csv(index=False)))
    report = compare_frozen_role_shadow(build_replay_rows(persisted, results, SLATE)).set_index('Policy')
    assert report['Matched players'].eq(1).all()
    assert report.loc['DAILY', 'Minutes MAE'] == 8.
    assert report.loc['Reviewed', 'FD MAE'] == 9.
    assert report.loc['Confirmed role', 'Minutes MAE'] == 2.
    assert report.loc['Confirmed role', 'FD MAE'] == 3.
    replay = build_replay_rows(saved, results, SLATE)
    assert compare_frozen_role_shadow(replay.assign(role_shadow_minutes=99.)).empty
    assert compare_frozen_role_shadow(replay.assign(verified_outcome='needs_review')).empty


@pytest.mark.parametrize('disagreement', ['partial', 'late', 'other_batch', 'conflict', 'untrusted_history'])
def test_confirmed_role_abstains_on_unsound_support(slate_inputs, disagreement):
    pool, notes, rotations, _ = slate_inputs
    if disagreement == 'partial':
        notes = notes.iloc[:4]
    elif disagreement == 'late':
        notes.loc[4, 'observed_at'] = '2026-11-30T23:45:00Z'
    elif disagreement == 'other_batch':
        notes.loc[4, 'observed_at'] = '2026-11-30T23:27:00Z'
    elif disagreement == 'conflict':
        notes = pd.concat([notes, notes.iloc[[4]].assign(starter='bench')], ignore_index=True)
    else:
        rotations = [dict(r, historical_role_source='Unverified') for r in rotations]
    assert _capture(pool, notes, rotations).role_shadow_minutes.isna().all()


def test_unknown_and_old_captures_keep_existing_fields(slate_inputs):
    pool, notes, rotations, _ = slate_inputs
    saved = _capture(pool, notes, rotations)
    payload = json.loads(saved.replay_evidence_json.iloc[0])
    assert payload[0]['starter'] == 'starter'
    cutoff = pd.DataFrame(SCHEDULE).assign(gameStatus=2).to_dict('records')
    audit = review_prelock_evidence(pool, notes, CAPTURE)
    stopped = capture_pool(attach_window_inputs(pool, rotations, SLATE), audit, cutoff,
                           SLATE, CAPTURE, ('a'*64, 'b'*64))
    assert 'role_shadow_minutes' not in stopped
    pd.testing.assert_frame_equal(stopped[pool.columns], pool)
