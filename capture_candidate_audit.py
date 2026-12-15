"""Pre-tip NBA candidate consistency checks, not proof of submitted entries.

Generated rows carry rounded points. Validate each against the exact saved pool,
not just totals (which can hide offsetting errors). Existing private packet format
and exact-byte readback remain unchanged. No historical certification is implied.
"""
from decimal import Decimal
from collections import Counter
from lock_receipt_audit import number
from model import allowed_slots, point_multiplier, roster_slots, slot_salary, validate_roster_teams


def validate_nba_capture_candidates(pool, candidates):
    pool_fields = {'fanduel_id', 'salary', 'adjusted_fd_points', 'eligible', 'roster_eligibility'}
    candidate_fields = {'lineup', 'slot', 'fanduel_id', 'salary', 'adjusted_fd_points'}
    if (pool.empty or candidates.empty or not pool_fields <= set(pool)
            or not candidate_fields <= set(candidates)
            or pool.fanduel_id.isna().any() or not pool.fanduel_id.is_unique
            or candidates.lineup.isna().any() or candidates.fanduel_id.isna().any()):
        raise ValueError('Incomplete candidate capture inputs')
    by_id = pool.set_index('fanduel_id')
    reports = []
    for label, group in candidates.groupby('lineup', sort=False):
        if Counter(group.slot) != Counter(roster_slots(pool)) or not group.fanduel_id.is_unique:
            raise ValueError('Invalid captured roster slots or duplicate player')
        total, displayed, salary = Decimal(0), Decimal(0), Decimal(0)
        for entry in group.itertuples(index=False):
            if entry.fanduel_id not in by_id.index:
                raise ValueError('Candidate contains unknown contest player')
            player = by_id.loc[entry.fanduel_id]
            if str(player.eligible).strip().lower() != 'true':
                raise ValueError('Candidate contains ineligible player')
            if entry.slot not in allowed_slots(player.roster_eligibility):
                raise ValueError('Candidate slot does not match contest eligibility')
            cost = number(str(slot_salary(player, entry.slot)))
            if cost <= 0 or cost != cost.to_integral_value() or number(str(entry.salary)) != cost:
                raise ValueError('Candidate salary differs from saved pool')
            projected = number(str(player.adjusted_fd_points))
            if entry.slot == 'MVP':
                projected *= number(str(point_multiplier(entry.slot)))
            shown = number(str(entry.adjusted_fd_points))
            if projected <= 0 or abs(projected-shown) > Decimal('0.005000000001'):
                raise ValueError('Candidate projection differs from saved pool')
            total += projected
            displayed += shown
            salary += cost
        if salary > 60000:
            raise ValueError('Candidate salary exceeds cap')
        validate_roster_teams(pool, group.fanduel_id)
        reports.append(dict(lineup=str(label), exact_projection=str(total),
                            displayed_projection=str(displayed), salary=str(salary)))
    return dict(lineups=reports, certified=False)
