import csv
from io import StringIO

import pandas as pd
import pytest

from slate_import import reconcile_exports
from test_nba_csv_pipeline_integration import export_bytes, synthetic_exports


def single_game_inputs():
    contest = [
        {'Id': '99998-1000', 'Nickname': 'Test Guard', 'Position': 'PG', 'Salary': '8000',
         'MVP 1.5x Salary': '13200', 'Team': 'SAS', 'Game': 'SAS@BOS',
         'Roster Position': 'MVP - 1.5X Points/UTIL', 'Injury Indicator': ''},
        {'Id': '99998-1001', 'Nickname': 'Test Forward', 'Position': 'SF', 'Salary': '6000',
         'MVP 1.5x Salary': '', 'Team': 'BOS', 'Game': 'SAS@BOS', 'Roster Position': 'UTIL',
         'Injury Indicator': 'OUT'},
    ]
    daily = [
        {'Player': r['Nickname'], 'Team': r['Team'], 'GameInfo': r['Game'],
         'Salary': r['Salary'], 'Minutes': 27, 'Fantasy': 30}
        for r in contest
    ]
    return contest, daily


def make_export(rows):
    return export_bytes(list(rows[0]), rows)


def test_detects_single_game_original_template_and_keeps_role_prices():
    contest, daily = single_game_inputs()
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(['MVP - 1.5X Points', *(['UTIL'] * 5), '', 'Instructions'])
    writer.writerow([''] * 7 + list(contest[0]))
    writer.writerows([''] * 7 + list(row.values()) for row in contest)
    pool, contest_id, extra = reconcile_exports(output.getvalue().encode(), make_export(daily))

    assert contest_id == '99998' and extra == 0
    assert pool.contest_format.eq('single_game').all()
    assert pool.roster_eligibility.tolist() == ['MVP/UTIL', 'UTIL']
    assert pool.salary.tolist() == [8000, 6000]
    assert pool.mvp_salary.iloc[0] == 13200
    assert pd.isna(pool.mvp_salary.iloc[1])
    assert pool.injury_flag.tolist() == ['', 'O']
    assert pool.projected_fd_points.tolist() == [30, 30]
    assert pool.identity_match.eq('exact').all()


@pytest.mark.parametrize('scope, expected', [
    ({}, 'unscoped_reference'),
    ({'Contest ID': '99998'}, 'provided'),
    ({'MVP 1.5x Salary': '12000'}, 'provided'),
])
def test_only_unbound_daily_price_becomes_advisory(scope, expected):
    contest, daily = single_game_inputs()
    daily[0].update(Salary='5000', **scope)
    daily[1].update(Salary='bad', **scope)
    pool, _, _ = reconcile_exports(make_export(contest), make_export(daily))
    assert pool.daily_salary_state.tolist() == [expected, 'malformed']
    assert pool.daily_salary.iloc[0] == 5000
    assert pool.salary.iloc[0] == 8000
    assert pool.projected_fd_points.iloc[0] == 30


@pytest.mark.parametrize('cost', ['', '0', '60001', '12,0,00', '12000.4'])
def test_rejects_ineligible_original_mvp_cost(cost):
    contest, daily = single_game_inputs()
    contest[0]['MVP 1.5x Salary'] = cost
    with pytest.raises(ValueError, match='original FanDuel NBA single-game MVP salary'):
        reconcile_exports(make_export(contest), make_export(daily))


def test_rejects_legacy_single_game_multiplier_and_mixed_matchups():
    contest, daily = single_game_inputs()
    contest[0]['Roster Position'] = 'MVP - 2X Points/UTIL'
    with pytest.raises(ValueError, match='MVP and UTIL roster eligibility'):
        reconcile_exports(make_export(contest), make_export(daily))
    contest[0]['Roster Position'] = 'MVP - 1.5X Points/UTIL'
    contest[0]['Game'] = 'SAS@LAL'
    with pytest.raises(ValueError, match='one exact matchup'):
        reconcile_exports(make_export(contest), make_export(daily))


def test_rejects_missing_or_ambiguous_original_role_salary_columns():
    contest, daily = single_game_inputs()
    raw = make_export(contest)
    with pytest.raises(ValueError, match='one original FanDuel NBA single-game MVP'):
        reconcile_exports(raw.replace(b'MVP 1.5x Salary', b'Unknown Salary'), make_export(daily))
    with pytest.raises(ValueError, match='one original FanDuel NBA single-game MVP'):
        reconcile_exports(raw.replace(b'Injury Indicator', b'MVP 1.5x Salary'), make_export(daily))


def test_rejects_malformed_original_util_salary():
    contest, daily = single_game_inputs()
    contest[0]['Salary'] = '8,0,00'
    with pytest.raises(ValueError, match='original FanDuel NBA single-game UTIL salary'):
        reconcile_exports(make_export(contest), make_export(daily))


def test_classic_with_one_game_does_not_activate_single_game_pricing():
    raw, daily = synthetic_exports(salary_mismatch=True)
    raw = raw.replace(b'NYK@CHI', b'ATL@BOS').replace(b',NYK,', b',ATL,').replace(b',CHI,', b',BOS,')
    pool, _, _ = reconcile_exports(raw, daily)
    assert 'contest_format' not in pool and 'mvp_salary' not in pool
    assert pool.daily_salary_state.iloc[0] == 'provided'
    assert pool.game.nunique() == 1
