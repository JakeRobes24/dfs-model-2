"""Opt-in challenger constraints must never change the ordinary legal pool."""
from collections import Counter
import pandas as pd
import pytest
from model import SLOTS, allowed_slots, consensus, optimize
from slate_import import reconcile_exports
from test_nba_csv_pipeline_integration import synthetic_exports


@pytest.fixture
def pool():
    contest, daily = synthetic_exports()
    matched, _, _ = reconcile_exports(contest, daily)
    return consensus(matched)


def check_roster(result, pool):
    assert len(result) == 9 and result.fanduel_id.is_unique
    assert Counter(result.slot) == Counter(SLOTS)
    assert result.salary.sum() <= 60000
    lookup = pool.set_index('fanduel_id')
    assert lookup.loc[result.fanduel_id].team.value_counts().max() <= 4
    for row in result.itertuples():
        assert row.slot in allowed_slots(lookup.loc[row.fanduel_id, 'roster_eligibility'])
        assert row.adjusted_fd_points == pytest.approx(round(lookup.loc[row.fanduel_id, 'adjusted_fd_points'], 2))


def test_exact_inclusion_and_exclusion_use_ordinary_scores(pool):
    before = pool.copy(deep=True)
    required, forbidden = '99999-1035', '99999-1000'
    result = optimize(pool, number=1, required_players=[required], excluded_players=[forbidden])
    check_roster(result, pool)
    assert required in set(result.fanduel_id)
    assert forbidden not in set(result.fanduel_id)
    pd.testing.assert_frame_equal(pool, before)


def test_salary_structure_is_enforced_without_changing_default(pool):
    premium = ['99999-1034', '99999-1035']
    pool.loc[pool.fanduel_id.isin(premium), ['salary', 'daily_salary']] = 9000
    result = optimize(pool, number=1, minimum_premium_count=2)
    check_roster(result, pool)
    assert set(premium) <= set(result.fanduel_id)
    assert result.salary.sum() == 60000
    assert optimize(pool, number=1, minimum_premium_count=3).empty
    original = optimize(pool, number=1)
    explicit_default = optimize(pool, number=1, required_players=(), excluded_players=(), minimum_premium_count=0)
    pd.testing.assert_frame_equal(original, explicit_default)


@pytest.mark.parametrize('hold', ['ineligible', 'questionable', 'salary', 'doubtful', 'uncertain'])
def test_required_player_cannot_bypass_solver_holds(pool, hold):
    pid = '99999-1000'
    mask = pool.fanduel_id.eq(pid)
    if hold == 'ineligible':
        pool.loc[mask, 'eligible'] = False
    elif hold == 'questionable':
        pool['questionable_hold'] = False
        pool.loc[mask, 'questionable_hold'] = True
    elif hold == 'salary':
        pool.loc[mask, 'daily_salary_state'] = 'malformed'
    elif hold == 'doubtful':
        pool['prelock_status'] = ''
        pool.loc[mask, 'prelock_status'] = 'doubtful'
    elif hold == 'uncertain':
        pool.loc[mask, 'confidence'] = 'low'
    with pytest.raises(ValueError, match='ordinary solver eligibility'):
        optimize(pool, number=1, required_players=[pid], exclude_uncertain=hold=='uncertain')


@pytest.mark.parametrize('options', [
    {'required_players':['outside-contest']},
    {'excluded_players':['outside-contest']},
    {'required_players':['99999-1000'], 'excluded_players':['99999-1000']},
    {'required_players':'99999-1000'},
    {'minimum_premium_count':10},
    {'minimum_premium_count':True},
    {'premium_salary':0},
    {'required_players':['99999-1000'], 'closed_players':['99999-1001']},
])
def test_invalid_challenger_requests_fail_closed(pool, options):
    with pytest.raises(ValueError):
        optimize(pool, number=1, **options)
