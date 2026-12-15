"""Research-only same-game dependence sensitivity, preserving player marginals."""
from itertools import combinations

import numpy as np
import pandas as pd

from nba_simulation import OutcomeDraws
from slate_import import game_code, matchup_key, team_code

# Fixed latent rank-dependence stress assumptions, not estimated correlations.
SCENARIOS = {
    'Independent': (0., 0., 1),
    'Shared game and team': (.10, .10, 1),
    'Opposing game and shared team': (.10, .10, -1),
}


def correlated_draws(outcomes, pool, scenario, *, seed=42):
    if scenario not in SCENARIOS:
        raise ValueError('Unknown dependence sensitivity scenario.')
    if not {'fanduel_id', 'game', 'team'} <= set(pool) or not pool.fanduel_id.is_unique:
        raise ValueError('Dependence sensitivity requires unique contest player and game identities.')
    target = pool.set_index('fanduel_id').reindex(outcomes.fanduel_ids)
    games = target.game.map(game_code).map(matchup_key)
    teams = target.team.map(team_code)
    if any(len(game.split('/')) != 2 or team not in game.split('/')
           for game, team in zip(games, teams)):
        raise ValueError('Every simulated player needs a verified matchup and team.')
    if scenario == 'Independent':
        return outcomes
    game_weight, team_weight, opponent_sign = SCENARIOS[scenario]
    count, players = outcomes.fd_points.shape
    rng = np.random.default_rng(seed)
    game_factors = {game: rng.standard_normal(count) for game in sorted(set(games))}
    team_factors = {key: rng.standard_normal(count) for key in sorted(set(zip(games, teams)))}
    latent = rng.standard_normal((count, players)) * np.sqrt(1 - game_weight - team_weight)
    points, minutes = np.empty_like(outcomes.fd_points), np.empty_like(outcomes.minutes)
    for i, (game, team) in enumerate(zip(games, teams)):
        sign = 1 if team == game.split('/')[0] else opponent_sign
        latent[:, i] += (np.sqrt(game_weight) * sign * game_factors[game]
                         + np.sqrt(team_weight) * team_factors[(game, team)])
        # Reorder the complete minutes/points pair. Marginal distributions and
        # within-player minutes/points relationships stay exactly unchanged.
        order = np.argsort(latent[:, i], kind='stable')
        source = np.argsort(outcomes.fd_points[:, i], kind='stable')
        points[order, i] = outcomes.fd_points[source, i]
        minutes[order, i] = outcomes.minutes[source, i]
    return OutcomeDraws(outcomes.fanduel_ids, minutes, points)


def candidate_sensitivity(outcomes, pool, rosters, *, seed=42):
    """Compare ceilings and candidate-set maximum, not contest win probability."""
    lineups, portfolios = [], []
    for scenario in SCENARIOS:
        sampled = correlated_draws(outcomes, pool, scenario, seed=seed)
        totals = sampled._lineup_totals(rosters)
        if not totals:
            raise ValueError('Supply legal candidate rosters.')
        labels = list(totals)
        matrix = np.column_stack(list(totals.values()))
        best = matrix.max(axis=1)
        ties = np.isclose(matrix, best[:, None], atol=1e-9, rtol=0)
        share = ties / ties.sum(axis=1, keepdims=True)
        for i, label in enumerate(labels):
            p50, p90, p95, p99 = np.quantile(matrix[:, i], [.5, .9, .95, .99])
            lineups.append({'Scenario': scenario, 'Lineup': label, 'Median': p50,
                            'P90': p90, 'P95': p95, 'P99': p99,
                            'Best among supplied candidates share': share[:, i].mean()})
        portfolios.append({'Scenario': scenario, 'Candidates': len(labels),
                           'Best candidate median': np.quantile(best, .5),
                           'Best candidate P90': np.quantile(best, .9),
                           'Best candidate P95': np.quantile(best, .95)})
    return pd.DataFrame(lineups), pd.DataFrame(portfolios)


def compare_portfolio_subsets(outcomes, rosters, reviewed_points, existing, *, max_overlap):
    """Evaluate equal-size legal entry groups on the same already-frozen draws."""
    totals = outcomes._lineup_totals(rosters)
    ids = {k:frozenset(rows.fanduel_id) for k,rows in rosters.groupby('lineup',sort=False)}
    single_game = 'score_multiplier' in rosters
    roster_size = 6 if single_game else 9
    existing = tuple(existing)
    if (not 1 < len(existing) == len(set(existing)) <= min(4,len(ids)) or len(ids)>18
            or not set(existing) <= ids.keys() or type(max_overlap) is not int
            or not 0 <= max_overlap < roster_size or not reviewed_points.index.is_unique):
        raise ValueError('Supply an existing distinct portfolio and up to 18 completed candidates.')
    means = {k:reviewed_points.reindex(sorted(v)).sum(min_count=9) for k,v in ids.items()}
    if single_game:
        means = rosters.fanduel_id.map(reviewed_points).mul(rosters.score_multiplier.astype(float)).groupby(
            rosters.lineup).sum(min_count=roster_size).to_dict()
    if not all(np.isfinite(v) for v in means.values()):
        raise ValueError('Every candidate must have a frozen reviewed score.')
    threshold = float(np.quantile(np.column_stack([totals[k] for k in existing]).max(axis=1), .9))
    report = []
    for group in combinations(totals,len(existing)):
        if any(len(ids[left] & ids[right]) > max_overlap for left,right in combinations(group,2)):
            continue
        best = np.column_stack([totals[k] for k in group]).max(axis=1)
        used = set().union(*(ids[k] for k in group))
        repeated = sum(all(pid in ids[k] for k in group) for pid in used)
        report.append({'Candidates':' | '.join(map(str,group)), 'Original portfolio':set(group)==set(existing),
                       'Mean reviewed FD per lineup':np.mean([means[k] for k in group]),
                       'Expected best score':best.mean(), 'Best score P90':np.quantile(best,.9),
                       'Share above original portfolio P90':np.mean(best>threshold),
                       'Original portfolio P90 threshold':threshold,
                       'Unique players':len(used), 'Used in every lineup':repeated})
    return pd.DataFrame(report)
