from itertools import combinations

import pandas as pd
import pytest

from model import (optimize, optimize_late_swap, optimizer_pool_report, reconcile_entered_lineup,
                   roster_slots, slot_labels)


def single_game_pool():
    return pd.DataFrame([
        dict(fanduel_id=f'137836-{index + 1}', fanduel_name=f'Player {index + 1}',
             contest_format='single_game', team='ATL' if index < 7 else 'BOS', game='ATL@BOS',
             salary=9000 if index < 2 else 7000 + 100 * index,
             mvp_salary=None if index == 0 else (27000 if index == 1 else 10100 + 100 * index),
             roster_eligibility='UTIL' if index == 0 else 'MVP/UTIL', eligible=True,
             adjusted_fd_points=50.0 - index, adjusted_minutes=30.0,
             confidence='high', minutes_method='fixture', injury_flag='')
        for index in range(12)
    ])


@pytest.mark.parametrize('objective', ['adjusted_fd_points', 'gpp_objective'])
def test_single_game_optimizer_matches_independent_exhaustive_oracle(objective):
    pool = single_game_pool()
    pool['gpp_objective'] = [float(value) for value in (51, 100, 60, 80, 10, 44, 43, 42, 41, 40, 39, 38)]
    rows = pool.to_dict('records')
    expected = max(
        mvp[objective] * 1.5 + sum(player[objective] for player in utilities)
        for mvp in rows if mvp['mvp_salary'] is not None and pd.notna(mvp['mvp_salary'])
        for utilities in combinations([player for player in rows if player is not mvp], 5)
        if len({mvp['team'], *(player['team'] for player in utilities)}) == 2
        and mvp['mvp_salary'] + sum(player['salary'] for player in utilities) <= 60000
    )
    selected = optimize(pool, number=1, objective_column=objective)
    assert selected.slot.tolist() == ['MVP', 'UTIL', 'UTIL', 'UTIL', 'UTIL', 'UTIL']
    assert selected.fanduel_id.nunique() == 6
    assert selected.score_multiplier.tolist() == [1.5, 1, 1, 1, 1, 1]
    ordered = pool.set_index('fanduel_id').loc[selected.fanduel_id]
    assert ordered.team.nunique() == 2
    assert selected.iloc[0].salary == ordered.iloc[0].mvp_salary
    assert selected.salary.sum() <= 60000
    assert selected.iloc[0].adjusted_fd_points == ordered.iloc[0].adjusted_fd_points * 1.5
    assert sum(ordered[objective].to_numpy() * selected.score_multiplier.to_numpy()) == expected


def test_single_game_holds_preserve_missing_scores_and_candidate_identity_overlap():
    pool = single_game_pool()
    pool.loc[0, 'adjusted_fd_points'] = float('nan')
    pool.loc[1, 'prelock_status'] = 'doubtful'
    pool.loc[2, 'eligible'] = False
    report = optimizer_pool_report(pool)
    assert report.solver_decision.iloc[:3].tolist() == [
        'missing_or_invalid_projection', 'official_doubtful_hold', 'ineligible']
    candidates = optimize(pool, number=4)
    rosters = [set(roster.fanduel_id) for _, roster in candidates.groupby('lineup')]
    assert len(rosters) == 4
    assert all(len(first & second) <= 5 for first, second in combinations(rosters, 2))
    assert not set(pool.fanduel_id.iloc[:3]) & set(candidates.fanduel_id)


def test_single_game_reconciliation_uses_exact_role_cost_and_rejects_invalid_rosters():
    pool = single_game_pool()
    lineup = optimize(pool, number=1)
    supplied = lineup.assign(slot=slot_labels(pool)).sample(frac=1, random_state=4)
    reconciled = reconcile_entered_lineup(pool, supplied)
    assert reconciled.slot.tolist() == roster_slots(pool)
    assert reconciled.fanduel_id.tolist() == lineup.fanduel_id.tolist()
    assert reconciled.salary.tolist() == lineup.salary.tolist()
    assert reconciled.adjusted_fd_points.tolist() == lineup.adjusted_fd_points.tolist()

    restricted = pool.copy()
    restricted.loc[restricted.fanduel_id.eq(lineup.fanduel_id.iloc[0]), 'roster_eligibility'] = 'UTIL'
    with pytest.raises(ValueError, match='invalid slot'):
        reconcile_entered_lineup(restricted, supplied)
    restricted = pool.assign(mvp_salary=60000)
    with pytest.raises(ValueError, match='salary cap'):
        reconcile_entered_lineup(restricted, supplied)
    one_team = pd.DataFrame({'slot': roster_slots(pool), 'fanduel_id': pool.fanduel_id.iloc[1:7]})
    low_price = pool.assign(salary=5000, mvp_salary=6000)
    with pytest.raises(ValueError, match='both teams'):
        reconcile_entered_lineup(low_price, one_team)


def test_single_game_lock_and_original_mvp_price_required():
    pool = single_game_pool()
    lineup = optimize(pool, number=1)
    with pytest.raises(ValueError, match='entire.*locks'):
        optimize(pool, closed_players=[pool.fanduel_id.iloc[0]])
    with pytest.raises(ValueError, match='entire.*locks'):
        optimize_late_swap(pool, lineup, pool.fanduel_id.tolist())
    with pytest.raises(ValueError, match='original contest MVP salaries'):
        optimize(pool.drop(columns='mvp_salary'))
