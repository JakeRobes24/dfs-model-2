import pandas as pd
import pytest

from role_signal_replay import nfl_td_replay, role_minutes, td_probability


def test_role_change_needs_both_prior_roles_and_explicit_confirmation():
    history = [{'game_date': f'2026-11-{d:02}', 'started': d <= 4,
                'minutes': 30 if d <= 4 else 14} for d in range(1, 9)]
    assert role_minutes(history, True) == (22., 30.)
    assert role_minutes(history, False) is None
    assert role_minutes(history, None) is None
    history[0]['started'] = None
    assert role_minutes(history, True) is None


def test_rate_calibration_preserves_zero_probability():
    assert td_probability(0., 1.3) == 0.
    assert td_probability(1., 1.) == pytest.approx(.632120559)


def test_holdout_outcomes_cannot_select_td_calibration():
    rows = pd.DataFrame([
        {'season': year, 'week': week, 'metric': 'targets', 'position': 'WR',
         'baseline': 5., 'actual': 5., 'prior_n': 30, 'share4': .2, 'share2': .2,
         'team4': 25, 'opp4': 25, 'receptions_prior': .6, 'receptions_pool': .6,
         'receiving_yards_prior': 8., 'receiving_yards_pool': 8.,
         'receiving_tds_prior': .05, 'receiving_tds_pool': .05,
         'receiving_tds_actual': int(i % 4 == 0)}
        for year, week in ((2023, 8), (2023, 15), (2024, 6))
        for i in range(120)
    ])
    result = nfl_td_replay(rows, train_year=2023, test_year=2024)
    rows.loc[rows.season.eq(2024), 'receiving_tds_actual'] = 1
    changed = nfl_td_replay(rows, train_year=2023, test_year=2024)
    assert result['multiplier'] == changed['multiplier']
    assert result['strength'] == changed['strength']
    assert result['holdout'] != changed['holdout']
