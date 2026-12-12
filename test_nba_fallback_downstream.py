"""Exercise fallback from the actual scoring path through frozen grading."""
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json

import pandas as pd
import pytest

from model import optimizer_pool_report
from nba_projection_review import compare_frozen_projections, grade_fallback_projections
from nba_simulation import candidate_range_receipt, simulate_reviewed_candidates
from site_ui import generate_and_challenge
from slate_execution import new_execution, pack, record, unpack
from slate_import import reconcile_exports
from slate_replay_capture import build_replay_rows, capture_pool
from slate_research import DFF, ET, PROPSIMS, historical_context, score_slate
from slate_results import lineup_review
from test_nba_csv_pipeline_integration import synthetic_exports


def test_missing_game_fallback_reaches_candidates_simulation_and_frozen_grade():
    contest, original = synthetic_exports()
    partial = pd.read_csv(BytesIO(original))
    daily = partial.loc[partial.gameInfo.eq('ATL@BOS') & partial.player.ne('Fixture Player 0')]
    daily = daily.to_csv(index=False).encode()
    pool, contest_id, _ = reconcile_exports(contest, daily)
    now = datetime(2026, 11, 23, 17, tzinfo=ET)
    supported = {'99999-1000', '99999-1002', '99999-1003'}
    estimates = [
        dict(fanduel_id=player, source=source, points=points, paired_minutes=32,
             published_at=(now - timedelta(minutes=10)).isoformat(), retrieved_at=now.isoformat(),
             projection_basis='unconditional')
        for player in sorted(supported)
        for source, points in [(DFF, 61), (PROPSIMS, 63)]
    ]
    scored, audit = score_slate(pool, historical_context(pool, pd.DataFrame(), [], now.date()),
                                [], estimates, now)
    pd.testing.assert_series_equal(scored.projected_fd_points, pool.projected_fd_points)
    assert set(scored.loc[scored.fallback_projection_applied, 'fanduel_id']) == supported
    assert set(scored.fanduel_id) == set(pool.fanduel_id)
    decisions = optimizer_pool_report(scored).set_index('fanduel_id')
    assert decisions.loc[list(supported), 'solver_decision'].eq('selectable').all()
    assert decisions.loc['99999-1006', 'solver_decision'] == 'missing_or_invalid_projection'
    lineups, compared, alternative = generate_and_challenge(scored, 7, False)
    assert lineups.lineup.nunique() == len(compared) == 4
    assert not alternative.empty and alternative.fallback_projection_applied.any()
    assert supported <= set(lineups.fanduel_id)

    history = pd.DataFrame({
        'slate_date': '2026-11-22', 'fanduel_id': [f'old-{i}' for i in range(24)],
        'eligible': True, 'daily_minutes': 30, 'daily_points': 30,
        'actual_minutes': 30, 'actual_points': 30, 'verified_outcome': 'played',
        'nba_source': 'NBA official box', 'replay_before_full_slate_tip': True,
        'replay_captured_at_utc': '2026-11-22T18:00:00Z',
        'replay_cutoff_utc': '2026-11-22T23:00:00Z',
    })
    ranges, _, count = simulate_reviewed_candidates(history, scored, lineups, now.date(), draws=32)
    assert ranges.fd_p50.tolist() == pytest.approx(ranges.reviewed_fd.tolist())
    receipt = candidate_range_receipt(scored, lineups, ranges, slate=now.date(), captured_at=now,
                                      timing='before_scheduled_tip', draws=32, seed=42, training_players=count)
    captured = json.loads(receipt)
    assert 'fallback-specific' in captured['fallback_calibration']
    assert {r['fanduel_id'] for r in captured['players'] if r['fallback_projection_applied']} == supported

    # A supported points forecast without defensible workload remains usable
    # for lineup selection, while the conditional workload simulator abstains.
    unknown_workload = scored.assign(adjusted_minutes=scored.adjusted_minutes.astype('Float64'))
    unknown_workload.loc[unknown_workload.fanduel_id.isin(supported), 'adjusted_minutes'] = pd.NA
    unknown_candidates, _, _ = generate_and_challenge(unknown_workload, 7, False)
    assert unknown_candidates.loc[unknown_candidates.fallback_projection_applied, 'adjusted_minutes'].isna().all()
    with pytest.raises(ValueError, match='requires positive reviewed minutes'):
        simulate_reviewed_candidates(history, unknown_workload, unknown_candidates, now.date())

    next_tip = (now + timedelta(hours=2)).isoformat()
    schedule = [dict(awayTeam={'teamTricode': away}, homeTeam={'teamTricode': home},
                     gameTimeUtc=next_tip) for away, home in [('ATL', 'BOS'), ('NYK', 'CHI')]]
    archived = capture_pool(scored, audit, schedule, now.date(), now,
                            tuple(sha256(raw).hexdigest() for raw in (contest, daily)))
    state = new_execution('NBA', now.date(), contest_id, contest, daily, names=('contest.csv', 'DAILY.csv'),
                          observed_at=now.isoformat(), model_version='a' * 40)
    state = record(state, 'preservation', 'passed', observed_at=now.isoformat(), detail='Frozen forecasts.',
                   evidence={'nba_reviewed_evidence.csv': archived.to_csv(index=False).encode()})
    _, recovered = unpack(pack(state))
    assert recovered['contest.csv'] == contest and recovered['daily.csv'] == daily
    frozen = pd.read_csv(BytesIO(recovered['nba_reviewed_evidence.csv']), dtype={'fanduel_id': str})
    results = pd.DataFrame({'fanduel_id': scored.fanduel_id, 'outcome': 'Played', 'nba_actual_minutes': 32,
                            'nba_fd_points': 52, 'nba_source': 'NBA official box', 'recorded_fd_points': None})
    replay = build_replay_rows(frozen, results, now.date())
    grade = grade_fallback_projections(replay).iloc[0]
    assert grade['Verified played'] == len(supported) and grade['Played MAE'] == pytest.approx(10)
    paired = compare_frozen_projections(replay)
    assert paired.loc[paired.Sample.eq('All paired players'), 'Paired players'].eq(len(daily.splitlines()) - 1).all()
    lineup_grade = lineup_review(lineups, frozen.merge(results, on='fanduel_id'))
    assert lineup_grade['DAILY projection'].isna().all()
    assert lineup_grade['Pre-lock absolute error with fallback'].notna().all()
