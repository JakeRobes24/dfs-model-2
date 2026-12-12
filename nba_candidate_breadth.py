"""Pre-tip alternative roster research; never replaces the entry portfolio.

Use the ordinary reviewed scores and eligibility rules. A nominated player or
salary structure is a diagnostic constraint, not a scoring boost. The caller
must establish that nominations were supported before lock. No outcome input.
"""
from time import monotonic
import math
import pandas as pd

from model import optimize, optimizer_pool_report


def compare_candidate_structures(pool, *, nominated_ids=(), core_ids=(),
                                 premium_counts=(1, 2), premium_salary=9000,
                                 exclude_uncertain=False, max_solves=12,
                                 time_budget_seconds=30):
    """Return unique legal candidate rosters and a complete attempted-scenario audit.

    Each scenario gets at most an equal slice of the requested wall-time budget.
    The unrestricted solve is first; no claimed optimality for a timed-out solve.
    Use exact unrounded reviewed scores for the forecast-cost comparison.
    """
    if type(max_solves) is not int or not 1 <= max_solves <= 40:
        raise ValueError('Challenger solve budget must be an integer from 1 to 40.')
    if (isinstance(time_budget_seconds, bool)
            or not math.isfinite(time_budget_seconds) or time_budget_seconds <= 0):
        raise ValueError('Challenger time budget must be finite and positive.')
    if type(premium_salary) is not int or not 0 < premium_salary <= 60000:
        raise ValueError('Invalid premium salary threshold.')
    if not pool.fanduel_id.is_unique:
        raise ValueError('Candidate comparison requires unique contest IDs.')
    if isinstance(nominated_ids, str) or isinstance(core_ids, str):
        raise ValueError('Use collections of exact FanDuel IDs.')
    nominations = tuple(dict.fromkeys(nominated_ids))
    cores = tuple(dict.fromkeys(core_ids))
    counts = tuple(dict.fromkeys(premium_counts))
    if any(type(n) is not int or not 1 <= n <= 9 for n in counts):
        raise ValueError('Invalid premium count.')
    report = optimizer_pool_report(pool, exclude_uncertain=exclude_uncertain)
    selectable = set(report.loc[report.solver_decision.eq('selectable'), 'fanduel_id'])
    if not set(nominations + cores) <= selectable:
        raise ValueError('Challenger nominations must pass ordinary solver eligibility.')
    scenarios = [('unrestricted', {})]
    # Interleave scenario families rather than exhaust the budget on one family.
    requests = [
        [('include:' + str(pid), {'required_players': (pid,)}) for pid in nominations],
        [('exclude:' + str(pid), {'excluded_players': (pid,)}) for pid in cores],
        [('premium_count:' + str(n), {'minimum_premium_count': n, 'premium_salary': premium_salary}) for n in counts],
    ]
    for i in range(max(map(len, requests))):
        scenarios.extend(group[i] for group in requests if i < len(group))
    total = min(max_solves, len(scenarios))
    per_solve = float(time_budget_seconds) / total
    deadline = monotonic() + float(time_budget_seconds)
    lookup = pool.set_index('fanduel_id')
    rosters, audit, seen = [], [], {}
    reference = None
    reference_optimal = False
    for i, (name, options) in enumerate(scenarios):
        row = dict(scenario=name, status='not_attempted_budget', candidate_id=None,
                   reviewed_fd=None, mean_cost=None, solver_optimal=None,
                   reference_optimal=None)
        remaining = min(per_solve, deadline - monotonic())
        if i < total and remaining > 0:
            result = optimize(pool, number=1, exclude_uncertain=exclude_uncertain,
                              time_budget_seconds=remaining, **options)
            row['status'] = 'no_roster_returned'
            if not result.empty:
                ids = frozenset(result.fanduel_id)
                mean = float(lookup.loc[result.fanduel_id, 'adjusted_fd_points'].sum())
                proven = bool(result.solver_optimal.all())
                if i == 0:
                    reference, reference_optimal = mean, proven
                row.update(status='optimal' if proven else 'feasible_unproven',
                           reviewed_fd=mean, mean_cost=None if reference is None else reference-mean,
                           solver_optimal=proven, reference_optimal=reference_optimal)
                if ids not in seen:
                    candidate_id = len(rosters) + 1
                    seen[ids] = candidate_id
                    rosters.append(result.assign(lineup=candidate_id, breadth_origin=name))
                row['candidate_id'] = seen[ids]
        audit.append(row)
    return (pd.concat(rosters, ignore_index=True) if rosters else pd.DataFrame(),
            pd.DataFrame(audit))
