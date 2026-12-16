"""Exact-ID, lock-aware direct swap planning. Does not place contest entries."""
from functools import lru_cache
from io import BytesIO
from math import isfinite
from model import (SLOTS, allowed_slots, is_single_game, optimizer_pool_report, point_multiplier,
                   reconcile_entered_lineup, roster_slots, slot_labels, slot_salary, validate_roster_teams)
from nba_classic_rules import canonical_teams, legal_team_counts

LABELS = tuple(SLOTS[:7]) + ("UTIL 1", "UTIL 2")


def direct_replacement_options(pool, lineup, slot, closed_players=(), *, exclude_uncertain=False):
    """Rank legal single-slot alternatives using current reviewed points and original salaries."""
    entries = reconcile_entered_lineup(pool, lineup)
    labels = slot_labels(pool)
    if slot not in labels:
        raise ValueError('Choose an exact entered slot to replace.')
    index = labels.index(slot)
    outgoing = entries.iloc[index]
    closed = set(closed_players)
    if outgoing.fanduel_id in closed:
        raise ValueError('The selected slot is locked.')
    if not closed.issubset(pool.fanduel_id):
        raise ValueError('Unknown closed player ID.')
    retained = entries.drop(index=index)
    available = optimizer_pool_report(pool, exclude_uncertain=exclude_uncertain)
    available = available.loc[available.solver_decision.eq('selectable')]
    if not retained.loc[~retained.fanduel_id.isin(closed), 'fanduel_id'].isin(available.fanduel_id).all():
        raise ValueError('Another open slot also needs review. Check a whole-lineup late swap once games have started.')
    teams = canonical_teams(pool)
    if teams is None:
        raise ValueError('Exact contest teams are required for direct replacement review.')
    team_lookup = dict(zip(pool.fanduel_id, teams, strict=True))
    retained_teams = [team_lookup[pid] for pid in retained.fanduel_id]
    budget = 60000 - int(retained.salary.sum())
    slots = available.roster_eligibility.map(allowed_slots)
    allowed = (~available.fanduel_id.isin(closed | set(entries.fanduel_id))
               & slots.map(lambda choices: outgoing.slot in choices))
    available = available.loc[allowed].copy()
    if outgoing.slot == 'MVP' and not available.empty:
        available['salary'] = available.apply(lambda player: slot_salary(player, 'MVP'), axis=1)
        available['adjusted_fd_points'] *= point_multiplier('MVP')
    options = available.loc[available.salary.le(budget),
                            ['fanduel_id', 'fanduel_name', 'team', 'salary', 'adjusted_fd_points']]
    if is_single_game(pool):
        def legal_replacement(pid):
            try:
                return validate_roster_teams(pool, [*retained.fanduel_id, pid], require_teams=True)
            except ValueError:
                return False
        legal_teams = options.fanduel_id.map(legal_replacement)
    else:
        legal_teams = options.fanduel_id.map(lambda pid: legal_team_counts([*retained_teams, team_lookup[pid]]))
    options = options.loc[legal_teams.astype(bool)]
    options = options.rename(columns={'fanduel_id': 'in_id', 'fanduel_name': 'in_player', 'team': 'in_team',
                                      'salary': 'in_salary'})
    return options.assign(slot=slot, out_id=outgoing.fanduel_id, out_player=outgoing.fanduel_name,
                          out_salary=outgoing.salary, remaining_salary=budget - options.in_salary,
                          fd_points_delta=options.adjusted_fd_points - outgoing.adjusted_fd_points).sort_values(
                              ['adjusted_fd_points', 'in_id'], ascending=[False, True], kind='stable')


def plan_direct_swaps(pool, before, after, closed_players=(), cap=60000):
    """Return ordered single-slot replacements, or None if no direct path exists.

    Before and after are ordered IDs in the contest's native slot order.
    Each intermediate roster must be legal. No assumption about clearing slots
    or moving a player who still occupies another slot in the entry.
    """
    before, after = tuple(before), tuple(after)
    if not pool.fanduel_id.is_unique or pool.fanduel_id.isna().any():
        raise ValueError("Contest IDs must be unique and present")
    players = pool.set_index("fanduel_id").to_dict("index")
    slots = roster_slots(pool)
    labels = slot_labels(pool)
    closed = set(closed_players)
    teams = canonical_teams(pool)
    team_lookup = dict(zip(pool.fanduel_id, teams, strict=True)) if teams is not None else None
    if not closed <= players.keys():
        raise ValueError("Unknown closed player ID")
    def cost(p, i):
        value = slot_salary(players[p], slots[i])
        if isinstance(value, bool) or not isfinite(value) or value < 0 or int(value) != value:
            raise ValueError("Invalid contest salary")
        return int(value)
    def salary(ids):
        return sum(cost(p, i) for i, p in enumerate(ids))
    def legal_teams(ids):
        if is_single_game(pool):
            try:
                return validate_roster_teams(pool, ids, require_teams=True)
            except ValueError:
                return False
        return team_lookup is None or legal_team_counts(team_lookup[p] for p in ids)
    def legal(ids):
        return (len(ids) == len(slots) and len(set(ids)) == len(slots)
                and all(p in players and slot in allowed_slots(players[p]["roster_eligibility"])
                        for p, slot in zip(ids, slots))
                and salary(ids) <= cap
                and legal_teams(ids))
    if not legal(before) or not legal(after):
        raise ValueError("Invalid entry or candidate: ID, slot, uniqueness, salary or team composition")
    if any(p not in closed and players[p].get("eligible") != True for p in after):
        raise ValueError("Replacement or retained open player is not eligible")
    changed = [i for i in range(len(slots)) if before[i] != after[i]]
    for i in changed:
        if before[i] in closed or after[i] in closed:
            raise ValueError("Started player cannot change a closed player or locked slot")
        if players[after[i]].get("eligible") != True:
            raise ValueError("Replacement is not eligible")
    @lru_cache(None)
    def search(state):
        if state == after:
            return ()
        for i in sorted(changed, key=lambda j: (cost(after[j], j)-cost(before[j], j), j)):
            if state[i] == after[i] or after[i] in state:
                continue
            candidate = state[:i] + (after[i],) + state[i+1:]
            if not legal(candidate):
                continue
            rest = search(candidate)
            if rest is not None:
                return (i,) + rest
        return None
    order = search(before)
    if order is None:
        return None
    steps, state = [], list(before)
    for i in order:
        old, new = state[i], after[i]
        state[i] = new
        steps.append({"slot": labels[i], "out_id": old, "in_id": new,
                      "out_player": players[old]["fanduel_name"],
                      "out_team": players[old].get("team", ""),
                      "out_salary": cost(old, i),
                      "in_player": players[new]["fanduel_name"],
                      "in_team": players[new].get("team", ""),
                      "in_salary": cost(new, i),
                      "remaining_salary": cap - salary(state)})
    return steps


def find_executable_layout(pool, before, after, closed_players=(), max_layouts=500, *, cap=60000):
    """Try alternative slot assignments of the SAME target IDs, preserving locks.

    Prefer retaining existing positions; never introduce an unrequested player.
    Return (final ordered IDs, steps) or (None, None). Bounded search is not
    a proof that no sequence exists beyond the searched assignments.
    """
    before, after = tuple(before), tuple(after)
    closed = set(closed_players)
    # Validate the supplied candidate first, including the original locked slots.
    # A legal target roster with a positional cycle is permitted here.
    direct = plan_direct_swaps(pool, before, after, closed, cap)
    if isinstance(max_layouts, bool) or not isinstance(max_layouts, int) or max_layouts < 1:
        raise ValueError("max_layouts must be positive")
    if direct == []:
        return after, direct
    target = set(after)
    lookup = pool.set_index("fanduel_id")
    slots = roster_slots(pool)
    choices = []
    for i, slot in enumerate(slots):
        if before[i] in closed:
            choices.append([before[i]])
        else:
            possible = [p for p in after if p not in closed
                        and slot in allowed_slots(lookup.at[p, "roster_eligibility"])]
            possible.sort(key=lambda p: (p != before[i], p != after[i], str(p)))
            choices.append(possible)
    best = (after, direct) if direct is not None else (None, None)
    lower_bound = len(target - set(before))
    if direct is not None and len(direct) == lower_bound:
        return best
    tested = 0
    def visit(prefix, used):
        nonlocal tested, best
        if tested >= max_layouts or (best[1] is not None and len(best[1]) == lower_bound):
            return
        if len(prefix) == len(slots):
            tested += 1
            steps = plan_direct_swaps(pool, before, prefix, closed, cap)
            if steps is not None and (best[1] is None or len(steps) < len(best[1])):
                best = (tuple(prefix), steps)
            return
        for p in choices[len(prefix)]:
            if p not in used:
                visit(prefix + (p,), used | {p})
    visit((), set())
    return best


def final_seat_rows(pool, roster, *, lane, objective='adjusted_fd_points', closed_players=(),
                    peers=(), max_overlap=7, exclude_uncertain=False, outcomes=None):
    """Audit direct alternatives in the exact delivered order, subject to the lane's constraints."""
    from hashlib import sha256
    import json
    import numpy as np

    ordered = roster[['entry_slot', 'fanduel_id']].rename(columns={'entry_slot': 'slot'})
    entries = reconcile_entered_lineup(pool, ordered)
    labels = slot_labels(pool)
    numbered = entries.assign(entry_slot=labels)
    roster_hash = sha256(json.dumps(list(zip(labels, entries.fanduel_id, strict=True)),
                                    separators=(',', ':')).encode()).hexdigest()
    lookup = pool.set_index('fanduel_id')
    ids = entries.fanduel_id.tolist()
    peer_sets = [set(peer) for peer in peers]
    closed = set(closed_players)
    if any(len(set(ids) & peer) > max_overlap for peer in peer_sets):
        raise ValueError('Delivered lineup conflicts with an exact peer roster.')
    index, primary, sensitivity = outcomes if outcomes is not None else (None, None, None)
    baseline_draws = []
    if outcomes is not None:
        ix = index.get_indexer(ids)
        if (ix < 0).any():
            raise ValueError('Delivered lineup is outside frozen simulation support.')
        baseline_draws = [values[:, ix].sum(axis=1) for values in (primary, sensitivity)]
    for pos, (label, outgoing) in enumerate(zip(labels, numbered.itertuples(), strict=True)):
        pid = outgoing.fanduel_id
        factor = point_multiplier(outgoing.slot)
        base = lookup.loc[pid]
        row = dict(lineup=int(roster.lineup.iloc[0]), lane=lane, entry_slot=label,
                   out_id=pid, out_salary=int(outgoing.salary), out_team=base.team, out_game=base.game,
                   locked=pid in closed, roster_sha256=roster_hash,
                   objective=objective, out_objective=float(base[objective]) * factor,
                   out_fd_points=float(outgoing.adjusted_fd_points),
                   daily_fd_points=base.get('projected_fd_points'),
                   daily_minutes=base.get('projected_minutes'),
                   reviewed_minutes=base.get('adjusted_minutes'),
                   minutes_method=base.get('minutes_method'),
                   projection_method=base.get('projection_method'),
                   agreement_channel=base.get('agreement_channel'),
                   roster_salary=int(entries.salary.sum()), replacement_options=0)
        if row['locked']:
            yield dict(row, disposition='locked_no_replacement')
            continue
        options = direct_replacement_options(pool, ordered, label, closed, exclude_uncertain=exclude_uncertain)
        retained = set(ids) - {pid}
        legal = options.loc[options.in_id.map(lambda p: all(len((retained | {p}) & peer) <= max_overlap
                                                           for peer in peer_sets)).astype(bool)]
        ranked = [(float(lookup.at[p, objective]) * factor, p, int(salary))
                  for p, salary in zip(legal.in_id, legal.in_salary, strict=True)
                  if isfinite(float(lookup.at[p, objective]))]
        if not ranked:
            yield dict(row, disposition='no_legal_direct_alternative')
            continue
        value, alternate, salary = min(ranked, key=lambda entry: (-entry[0], entry[1]))
        row.update(disposition='strongest_legal_direct_alternative', replacement_options=len(ranked),
                   in_id=alternate, in_salary=salary, in_team=lookup.at[alternate, 'team'],
                   in_game=lookup.at[alternate, 'game'], in_objective=value,
                   alternative_salary=row['roster_salary'] - row['out_salary'] + salary,
                   objective_delta=value - row['out_objective'])
        if outcomes is not None:
            replacement_index = index.get_indexer([alternate])[0]
            if replacement_index < 0:
                raise ValueError('Legal alternative is outside frozen simulation support.')
            incoming_ids = ids.copy()
            incoming_ids[pos] = alternate
            incoming_ix = index.get_indexer(incoming_ids)
            for label_seed, values, before in zip(('primary', 'heldout'), (primary, sensitivity),
                                                  baseline_draws, strict=True):
                after = values[:, incoming_ix].sum(axis=1)
                row[label_seed + '_lineup_p90_delta'] = float(np.quantile(after, .90) - np.quantile(before, .90))
        yield row


def final_seat_report(rows, *, delivery, inputs, cutoff, started_games=()):
    """Bind one row per actual roster seat to the delivered CSV and score inputs."""
    from hashlib import sha256
    import json
    import pandas as pd

    frame = pd.DataFrame(rows)
    candidates = pd.read_csv(BytesIO(delivery), dtype={'fanduel_id': str})
    if 'lineup' not in candidates:
        candidates['lineup'] = 1
    if 'entry_slot' not in candidates:
        count = candidates.groupby('lineup', sort=False).cumcount()
        labels = slot_labels(pd.DataFrame({'contest_format': ['single_game']})) if candidates.slot.eq('MVP').any() else LABELS
        candidates['entry_slot'] = count.map(dict(enumerate(labels)))
    expected = set(candidates[['lineup', 'entry_slot', 'fanduel_id']].itertuples(index=False, name=None))
    actual = set(frame[['lineup', 'entry_slot', 'out_id']].itertuples(index=False, name=None))
    if expected != actual or len(expected) != len(frame) or len(frame) != len(candidates):
        raise ValueError('Final seat trace does not match each exact delivered lineup and slot.')
    if 'lane' in candidates and set(candidates[['lineup', 'lane']].itertuples(index=False, name=None)) != set(
            frame[['lineup', 'lane']].itertuples(index=False, name=None)):
        raise ValueError('Final seat trace does not match the delivered lanes.')
    detail = frame.to_csv(index=False).encode()
    summary = dict(cutoff=cutoff, seats=len(frame), counts=frame.groupby('lane').size().to_dict(),
                   dispositions=frame.disposition.value_counts().to_dict(), started_games=sorted(started_games),
                   input_sha256=inputs, delivery_sha256=sha256(delivery).hexdigest(),
                   audit_sha256=sha256(detail).hexdigest())
    return {'nba_final_seat_challenges.csv': detail,
            'nba_final_seat_verification.json': (json.dumps(summary, indent=2, sort_keys=True) + '\n').encode()}
