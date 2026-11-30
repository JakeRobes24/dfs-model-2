from types import SimpleNamespace

import pandas as pd
import pytest

from nfl_joint_workload_efficiency import make_pairs
from nfl_role_workload_replay import evaluate, shift_workload


def test_only_persistent_shifts_change_the_forecast():
    rows = pd.DataFrame({
        'snap4': [.4, .6, .4], 'snap2': [.6, .4, .6],
        'persistent_snap_shift': [True, True, False],
    })
    forecasts = shift_workload(rows, pd.Series([5., 6., 3.]), .5)
    assert list(forecasts) == pytest.approx([6.25, 5., 3.])


def test_history_uses_two_recent_prior_games_and_ignores_target_snap_share():
    teams, totals, observations = {}, {}, {}
    for week, snap_share in enumerate((.30, .40, .44, .62, .12), 1):
        for team in ('A', 'B'):
            game = f'{team}-{week}'
            teams[2025, team, week] = (game, 'B' if team == 'A' else 'A')
            totals[game, team] = {'carries': 25, 'targets': 33}
        observations[f'A-{week}', 'A', 'one'] = SimpleNamespace(
            season=2025, week=week, opponent_team='B', position='RB', offense_snaps=20,
            offense_pct=snap_share, carries=5, targets=4, rushing_yards=20, receiving_yards=12,
        )
    result, _ = make_pairs(teams, totals, observations, 0, include_snap_history=True)
    assert len(result) == 2
    assert result.snap2.tolist() == pytest.approx([.53, .53])
    assert all(result.persistent_snap_shift)
    observations['A-5', 'A', 'one'].offense_pct = .92
    changed, _ = make_pairs(teams, totals, observations, 0, include_snap_history=True)
    pd.testing.assert_frame_equal(result, changed)


def test_held_out_workload_does_not_select_parameters():
    rows = pd.DataFrame([
        dict(season=season, game=f'g{week}', week=week, position='WR', metric=metric,
             snap4=.4, snap2=.6, persistent_snap_shift=True, actual=3, baseline=2,
             share4=.1, share2=.1, team4=20, opp4=20)
        for season in (2023, 2024) for week in range(5, 26) for metric in ('carries', 'targets')
    ])
    first = evaluate(rows, train_year=2023, test_year=2024)
    rows.loc[rows.season == 2024, 'actual'] = 40
    second = evaluate(rows, train_year=2023, test_year=2024)
    assert first['targets']['parameters'] == second['targets']['parameters']
    assert first['targets']['parameters']['WR']['snap_strength'] == 1
    assert first['targets']['holdout']['role'] != second['targets']['holdout']['role']
