"""Opt-in NBA regular and experimental portfolio using the native solver."""
from collections import Counter
from hashlib import sha256
from io import BytesIO
from itertools import combinations
import json

import numpy as np
import pandas as pd

from model import (is_single_game, optimize, optimize_late_swap, optimizer_pool_report, reconcile_entered_lineup,
                   roster_overlap_cap, slot_labels, validate_roster_teams)
from nba_scoring_inputs import replay_scoring_inputs
from nba_simulation import simulate_nba
from nba_swap_execution import final_seat_report, final_seat_rows
from slate_execution import POLICY


def strict_scoring_receipt(agreement):
    """Replay the shared reviewed inputs with the established strict policy."""
    receipt = json.loads(agreement)
    if receipt.get('numerical_policy') != 'agreement':
        raise ValueError('The experimental portfolio requires an agreement scoring receipt.')
    return json.dumps({key: value for key, value in receipt.items()
                       if key != 'numerical_policy' and not key.startswith('agreement_')}).encode()


def conditional_objectives(reviewed, player_ids, training, slate):
    """Use the same individual played-conditional P85 for portfolios and late swaps."""
    policy = POLICY['NBA']
    selected = reviewed.loc[reviewed.fanduel_id.isin(player_ids)].sort_values('fanduel_id')
    projections = selected[['fanduel_id', 'adjusted_minutes', 'adjusted_fd_points']].rename(
        columns={'adjusted_minutes': 'projected_minutes', 'adjusted_fd_points': 'projected_fd_points'})
    if not player_ids or set(projections.fanduel_id) != set(player_ids):
        raise ValueError('Conditional simulation requires the exact approved solver pool.')
    history = pd.read_csv(BytesIO(training))
    seed, count = policy['simulation_seed'], policy['simulation_draws']
    primary = simulate_nba(history, projections, slate.isoformat(), draws=count, seed=seed)
    sensitivity = simulate_nba(history, projections, slate.isoformat(), draws=count, seed=seed + 1)
    p85 = np.quantile(primary.fd_points, .85, axis=0)
    objectives = projections.assign(individual_conditional_p85=p85, experimental_objective=(
        policy['mean_points_weight'] * projections.projected_fd_points
        + policy['reviewed_ceiling_weight'] * p85))
    return objectives, primary, sensitivity


def review_conditional_swap(reviewed, previous, roster, peers, closed_ids, training, slate, *, budget):
    """Refresh open projections and freeze closed seats at the verified predecessor values."""
    from nba_swap_execution import plan_direct_swaps

    policy = POLICY['NBA']
    exclude = policy['exclude_low_confidence']
    overlap = roster_overlap_cap(reviewed, policy['max_overlap'])
    entered = reconcile_entered_lineup(reviewed, roster)
    locked = set(entered.fanduel_id) & closed_ids
    if locked == set(entered.fanduel_id):
        raise ValueError('Every entered seat is already locked.')
    saved = previous.set_index('fanduel_id', verify_integrity=True)
    columns = ['projected_minutes', 'projected_fd_points', 'individual_conditional_p85', 'experimental_objective']
    if not locked <= set(saved.index) or not np.isfinite(saved.loc[sorted(locked), columns]).all().all():
        raise ValueError('Locked entered players require verified predecessor scores and P85.')
    supported = optimizer_pool_report(reviewed, exclude_uncertain=exclude)
    open_ids = set(supported.loc[supported.solver_decision.eq('selectable'), 'fanduel_id']) - closed_ids
    objectives, primary, sensitivity = conditional_objectives(reviewed, open_ids, training, slate)
    frozen = saved.loc[saved.index.isin(closed_ids), columns].reset_index()
    ledger = pd.concat([objectives.assign(score_phase='current_unlocked'),
                        frozen.assign(score_phase='frozen_locked')], ignore_index=True)
    lookup = ledger.set_index('fanduel_id', verify_integrity=True)
    scored = reviewed.copy()
    is_closed = scored.fanduel_id.isin(closed_ids)
    for native, saved_column in [('adjusted_fd_points', 'projected_fd_points'),
                                 ('adjusted_minutes', 'projected_minutes')]:
        scored.loc[is_closed, native] = scored.loc[is_closed, 'fanduel_id'].map(lookup[saved_column])
    scored['gpp_objective'] = scored.fanduel_id.map(lookup.experimental_objective)
    swap = optimize_late_swap(scored, roster, closed_ids, exclude_uncertain=exclude,
                              time_budget_seconds=budget(), objective_column='gpp_objective',
                              peer_rosters=peers, max_overlap=overlap)
    if not swap.solver_optimal.all() or not swap.team_rules_verified.all():
        raise ValueError('Conditional late swap did not prove the strongest legal candidate within budget.')
    before, after = entered.fanduel_id.tolist(), swap.fanduel_id.tolist()
    steps = plan_direct_swaps(scored, before, after, closed_ids)
    if steps is None or (set(after) - locked) - open_ids:
        raise ValueError('The conditional late swap lacks an executable current-seat sequence.')
    draws = BytesIO()
    np.savez_compressed(draws, ids=primary.fanduel_ids.to_numpy(dtype=str), fd_points=primary.fd_points,
                        heldout_fd_points=sensitivity.fd_points)
    return scored, swap, steps, ledger, draws.getvalue()


def _portfolio_scenarios(groups, lane_pools, solver, primary, sensitivity):
    """Bounded native re-solves with fixed peer rosters and original common draws."""
    rosters = {int(number): set(roster.fanduel_id) for number, roster in groups}
    exposures = Counter(player for ids in rosters.values() for player in ids)
    outcomes = (primary, sensitivity)

    def portfolio_p90(outcome, members):
        sums = [outcome.fd_points[:, outcome.fanduel_ids.get_indexer(sorted(ids))].sum(axis=1)
                for ids in members]
        return float(np.quantile(np.maximum.reduce(sums), .90))

    before = [portfolio_p90(sample, rosters.values()) for sample in outcomes]
    reports = []
    for lineup, (pool, label, objective) in lane_pools.items():
        initial = rosters[lineup]
        peer = [ids for num, ids in rosters.items() if num != lineup]
        known = pool.set_index('fanduel_id')
        selectable = optimizer_pool_report(pool, exclude_uncertain=solver['exclude_uncertain'])
        exact = set(selectable.loc[selectable.solver_decision.eq('selectable'), 'fanduel_id'])
        premium = known.loc[sorted(exact - initial)].loc[lambda frame: frame.salary.ge(9000)]
        forced = tuple(premium[objective].sort_values(ascending=False, kind='stable').index[:2])
        omitted = tuple(sorted((pid for pid in initial if exposures[pid] > 1),
                               key=lambda pid: (-exposures[pid], -known.at[pid, objective], pid))[:2])
        for label_scenario, required, excluded in (('premium_pair', forced, ()), ('shared_pair', (), omitted)):
            receipt = dict(lineup=lineup, lane=label, scenario=label_scenario,
                           required_ids=list(required), excluded_ids=list(excluded),
                           total_roster_objective=objective, lock_scope='verified_pre_tip')
            if len(required or excluded) != 2:
                reports.append(dict(receipt, status='insufficient_eligible_distinct_targets'))
                continue
            alternate = optimize(pool, number=1, max_overlap=solver['max_overlap'],
                exclude_uncertain=solver['exclude_uncertain'], time_budget_seconds=3.0,
                objective_column=objective, portfolio_rosters=peer,
                required_players=required, excluded_players=excluded)
            if alternate.empty or not alternate.solver_optimal.all() or not alternate.team_rules_verified.all():
                reports.append(dict(receipt, status='no_certified_solution_within_budget'))
                continue
            ids = set(alternate.fanduel_id)
            reconcile_entered_lineup(pool, alternate[['slot', 'fanduel_id']])
            if (not set(required) <= ids or ids & set(excluded)
                    or any(len(ids & other) > solver['max_overlap'] for other in peer)
                    or not ids <= set(primary.fanduel_ids)):
                raise ValueError('Portfolio scenario violates recorded native constraints.')
            after = [portfolio_p90(sample, [*peer, ids]) for sample in outcomes]
            delta = known.loc[sorted(ids), objective].sum() - known.loc[sorted(initial), objective].sum()
            reports.append(dict(receipt, status='certified_legal_alternative', alternative_ids=sorted(ids),
                                salary=int(alternate.salary.sum()), objective_delta=float(delta),
                                primary_best_of_four_p90_delta=after[0] - before[0],
                                heldout_best_of_four_p90_delta=after[1] - before[1]))
    return reports


def build_portfolio(contest, daily, slate, strict, agreement, training, *, revision,
                    include_final_audit=True, include_delivery=True, deadline=None):
    """Generate two strict mean and two agreement conditional-P85 candidates.

    The caller enforces live game locks. The exact frozen inputs are retained
    for historical replay. Individual P85 sums are an objective input, while
    lineup percentiles come from summing each common draw.
    """
    regular_data = json.loads(strict)
    common = json.loads(strict_scoring_receipt(agreement))
    if regular_data.pop('numerical_policy', 'strict') != 'strict' or regular_data != common:
        raise ValueError('Both lanes must use identical original inputs, review evidence and cutoff.')

    regular, _ = replay_scoring_inputs(strict, contest, daily, slate, expected_model_revision=revision)
    experimental, _ = replay_scoring_inputs(agreement, contest, daily, slate, expected_model_revision=revision)
    if is_single_game(experimental):
        raise ValueError('The two-policy portfolio has been validated for NBA classic contests.')
    if not regular[['fanduel_id', 'eligible', 'prelock_status']].equals(
            experimental[['fanduel_id', 'eligible', 'prelock_status']]):
        raise ValueError('The two policies must use the same official availability.')

    policy = POLICY['NBA']
    overlap = roster_overlap_cap(experimental, policy['max_overlap'])
    solver = dict(number=2, max_overlap=overlap, exclude_uncertain=policy['exclude_low_confidence'],
                  time_budget_seconds=policy['initial_solver_seconds'])
    def remaining_solver_options():
        if deadline is None:
            return solver
        from time import monotonic

        remaining = deadline - monotonic()
        if remaining <= 0:
            raise ValueError('The execution budget expired before a proven portfolio could be delivered.')
        return dict(solver, time_budget_seconds=min(solver['time_budget_seconds'], remaining))
    selectable = optimizer_pool_report(experimental, exclude_uncertain=solver['exclude_uncertain'])
    seed, count = policy['simulation_seed'], policy['simulation_draws']
    ids = set(selectable.loc[selectable.solver_decision.eq('selectable'), 'fanduel_id'])
    objectives, primary, sensitivity = conditional_objectives(experimental, ids, training, slate)
    weighted = experimental.merge(objectives[['fanduel_id', 'experimental_objective']],
                                  on='fanduel_id', how='left', validate='one_to_one')
    primary_rosters = optimize(regular, **remaining_solver_options())
    if primary_rosters.empty or primary_rosters.lineup.nunique() != 2 or not primary_rosters.solver_optimal.all():
        raise ValueError('The regular solve did not prove two legal lineups.')
    regular_sets = [set(roster.fanduel_id) for _, roster in primary_rosters.groupby('lineup')]
    other_rosters = optimize(weighted, **remaining_solver_options(), objective_column='experimental_objective',
                             portfolio_rosters=regular_sets)
    if other_rosters.empty or other_rosters.lineup.nunique() != 2 or not other_rosters.solver_optimal.all():
        raise ValueError('The experimental solve did not prove two legal lineups.')
    rosters = pd.concat([primary_rosters.assign(lane='regular'),
                         other_rosters.assign(lineup=other_rosters.lineup + 2, lane='experimental')],
                        ignore_index=True)
    grouped = list(rosters.groupby('lineup', sort=True))
    for (_, left), (_, right) in combinations(grouped, 2):
        if len(set(left.fanduel_id) & set(right.fanduel_id)) > overlap:
            raise ValueError('The combined portfolio violates the established overlap.')

    names = experimental.set_index('fanduel_id')
    scores = objectives.set_index('fanduel_id')
    totals, upload, ordered = [], [], []
    for number, roster in grouped:
        model_pool = regular if number <= 2 else experimental
        native = reconcile_entered_lineup(model_pool, roster[['slot', 'fanduel_id']])
        validate_roster_teams(model_pool, roster.fanduel_id, require_teams=True)
        ids = native.fanduel_id.tolist()
        roster = roster.set_index('fanduel_id').loc[ids].reset_index()
        if native.slot.tolist() != roster.slot.tolist() or native.salary.tolist() != roster.salary.tolist():
            raise ValueError('Returned roster disagrees with original slot eligibility or salaries.')
        indices = primary.fanduel_ids.get_indexer(ids)
        if np.any(indices < 0):
            raise ValueError('A candidate lacks same-support conditional outcomes.')
        draws = primary.fd_points[:, indices].sum(axis=1)
        heldout = sensitivity.fd_points[:, indices].sum(axis=1)
        totals.append(dict(lineup=int(number), lane=roster.lane.iloc[0], salary=int(native.salary.sum()),
                           native_mean=float(native.adjusted_fd_points.sum()),
                           common_agreement_mean=float(scores.loc[ids, 'projected_fd_points'].sum()),
                           experimental_objective=float(scores.loc[ids, 'experimental_objective'].sum()),
                           sum_individual_p85=float(scores.loc[ids, 'individual_conditional_p85'].sum()),
                           lineup_p85=float(np.quantile(draws, .85)), lineup_p90=float(np.quantile(draws, .9)),
                           heldout_seed_lineup_p90=float(np.quantile(heldout, .9))))
        ordered.append(roster.assign(entry_slot=slot_labels(model_pool)))
        upload.append([f'{pid}:{names.at[pid, "fanduel_name"]}' for pid in ids])
    rosters = pd.concat(ordered, ignore_index=True)
    rosters['team'] = rosters.fanduel_id.map(names.team)
    rosters['game'] = rosters.fanduel_id.map(names.game)

    receipts = dict(revision=revision, cutoff=common['as_of'], policy_sha256=common['policy_sha256'],
                    objective='experimental_played_conditional_p85', conditional_on_playing=True,
                    independently_calibrated=False, entered=False, live_entry_certified=False,
                    simulated_players=len(objectives), draws=count, seed=seed, heldout_seed=seed + 1,
                    mean_weight=policy['mean_points_weight'], p85_weight=policy['reviewed_ceiling_weight'],
                    max_overlap=overlap, input_sha256={key: sha256(raw).hexdigest() for key, raw in
                        dict(contest=contest, daily=daily, strict=strict, agreement=agreement, training=training).items()})
    binary = BytesIO()
    np.savez_compressed(binary, ids=primary.fanduel_ids.to_numpy(dtype=str), fd_points=primary.fd_points,
                        heldout_fd_points=sensitivity.fd_points)
    artifacts = {'nba_portfolio_settings.json': (json.dumps(receipts, indent=2, sort_keys=True) + '\n').encode(),
            'nba_portfolio_candidates.csv': rosters.to_csv(index=False).encode(),
            'nba_portfolio_totals.csv': pd.DataFrame(totals).to_csv(index=False).encode(),
            'nba_portfolio_fanduel.csv': pd.DataFrame(upload, columns=ordered[0].slot).to_csv(index=False).encode(),
            'nba_portfolio_objectives.csv': objectives.to_csv(index=False).encode(),
            'nba_portfolio_draws.npz': binary.getvalue(),
            'nba_portfolio_strict_inputs.json': strict, 'nba_portfolio_agreement_inputs.json': agreement,
            'nba_portfolio_training.csv': training}

    if include_final_audit:
        audit = []
        for number, roster in rosters.groupby('lineup', sort=True):
            policy_pool, objective = ((regular, 'adjusted_fd_points') if number <= 2
                                      else (weighted, 'experimental_objective'))
            peers = [other.fanduel_id for idx, other in grouped if idx != number]
            audit.extend(final_seat_rows(policy_pool, roster, lane=roster.lane.iloc[0], objective=objective,
                         peers=peers, max_overlap=overlap, exclude_uncertain=solver['exclude_uncertain'],
                         outcomes=(primary.fanduel_ids, primary.fd_points, sensitivity.fd_points)))
        artifacts.update(final_seat_report(audit, delivery=artifacts['nba_portfolio_candidates.csv'],
                                           inputs=receipts['input_sha256'], cutoff=common['as_of']))
        lane_scores = []
        selectable_counts = {}
        fields = ['fanduel_id', 'fanduel_name', 'team', 'game', 'identity_match', 'import_issue',
                  'projected_fd_points', 'projected_minutes', 'adjusted_fd_points', 'adjusted_minutes',
                  'prelock_status', 'research_attention', 'projection_method', 'minutes_method',
                  'projection_sources_json', 'prelock_minutes_sources_json', 'agreement_channel',
                  'agreement_reason', 'agreement_evidence_json']
        for lane, lane_pool in (('regular', regular), ('experimental', experimental)):
            solver_decisions = optimizer_pool_report(lane_pool, exclude_uncertain=solver['exclude_uncertain'])
            selectable_counts[lane] = int(solver_decisions.solver_decision.eq('selectable').sum())
            selected = rosters.loc[rosters.lane.eq(lane)].groupby('fanduel_id').apply(
                lambda rows: json.dumps(list(zip(rows.lineup.map(int), rows.entry_slot, strict=True))),
                include_groups=False) if not rosters.empty else pd.Series(dtype=str)
            lane_receipt = lane_pool.reindex(columns=fields).assign(
                lane=lane, solver_disposition=solver_decisions.solver_decision,
                final_seats=lane_pool.fanduel_id.map(selected).fillna('[]'),
                strict_fd_points=lane_pool.fanduel_id.map(regular.set_index('fanduel_id').adjusted_fd_points))
            lane_scores.append(lane_receipt)
        artifacts['nba_final_lane_scores.csv'] = pd.concat(lane_scores, ignore_index=True).to_csv(index=False).encode()
        if include_delivery:
            lanes = {}
            for label, candidates in rosters.groupby('lane', sort=True):
                scored = regular if label == 'regular' else experimental
                scored = scored.set_index('fanduel_id')
                comparable = scored.eligible & scored.projected_fd_points.gt(0) & scored.adjusted_fd_points.notna()
                changes = comparable & (scored.adjusted_fd_points - scored.projected_fd_points).abs().gt(1e-9)
                recovery = (scored.eligible & ~scored.projected_fd_points.gt(0)
                            & scored.adjusted_fd_points.gt(0) & scored.fallback_projection_applied.eq(True))
                changed_ids = set(scored.index[changes | recovery])
                seats = candidates.loc[candidates.fanduel_id.isin(changed_ids)]
                lanes[label] = dict(
                    objective='adjusted_fd_points' if label == 'regular' else 'experimental_objective',
                    totals=[row for row in totals if row['lane'] == label],
                    scoring_eligible_ids=int(scored.eligible.sum()), solver_selectable_ids=selectable_counts[label],
                    numerical_changed_ids=sorted(changed_ids),
                    recovered_missing_daily_ids=sorted(scored.index[recovery]),
                    affected_seats=seats[['lineup', 'entry_slot', 'fanduel_id']].to_dict('records'))
            bindings = {name: sha256(artifacts[name]).hexdigest() for name in (
                'nba_final_lane_scores.csv', 'nba_final_seat_challenges.csv',
                'nba_portfolio_candidates.csv', 'nba_portfolio_objectives.csv',
                'nba_portfolio_fanduel.csv', 'nba_portfolio_settings.json')}
            artifacts['nba_final_delivery.json'] = (json.dumps(dict(
                lanes=lanes, sha256=bindings, cutoff=common['as_of'],
                inputs=receipts['input_sha256']), indent=2, sort_keys=True) + '\n').encode()

        scenarios = _portfolio_scenarios(grouped,
            {1: (regular, 'regular', 'adjusted_fd_points'),
             3: (weighted, 'experimental', 'experimental_objective')}, solver, primary, sensitivity)
        artifacts['nba_final_portfolio_scenarios.json'] = (json.dumps(dict(
            policy_sha256=receipts['policy_sha256'], seeds=[seed, seed + 1], draws=count,
            delivery_sha256=sha256(artifacts['nba_portfolio_candidates.csv']).hexdigest(),
            scenarios=scenarios), indent=2, sort_keys=True) + '\n').encode()
    return artifacts
