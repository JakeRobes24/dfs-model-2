"""Read-only post-slate coverage and paired-accuracy gate for NBA/NFL.

The caller supplies contest IDs from the original contest export, authentic
frozen forecasts, and independently verified final outcome records. This
module does not change projections, infer DNPs, certify capture timestamps,
or authorize promotion. A hash establishes byte integrity, not provenance.
"""
import csv
import hashlib
import io
import math
from statistics import mean


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _index(rows, expected, label):
    result = {}
    for row in rows:
        pid = row.get('id')
        if pid not in expected or pid in result:
            raise ValueError(f'{label}: unknown or repeated contest player ID {pid!r}')
        result[pid] = row
    return result



def _workload_diagnostics(frozen, observed, actuals, played, fields, eligible_field):
    """Post-outcome arithmetic only, with independently verified positive minutes."""
    rows, excluded = [], {}
    for pid in sorted(played):
        forecast, outcome = frozen.get(pid, {}), observed[pid]
        d, r, dm, rm = (_number(forecast.get(fields[key])) for key in
                        ('daily_points', 'reviewed_points', 'daily_minutes', 'reviewed_minutes'))
        am = _number(outcome.get('actual_minutes'))
        actual = actuals[pid]
        if (outcome.get('minutes_verified') is not True
                or outcome.get('minutes_approximate') is True):
            excluded[pid] = 'unverified_actual_minutes'
            continue
        if (any(v is None for v in (d, r, dm, rm, am))
                or not (0 < dm <= 98 and 0 < rm <= 98 and 0 < am <= 98)
                or not (0 < d <= 150 and 0 < r <= 150 and -150 <= actual <= 300)):
            excluded[pid] = 'missing_or_out_of_range_component'
            continue
        dr, rr, ar = d / dm, r / rm, actual / am
        rows.append({'id': pid, 'daily_minutes': dm, 'reviewed_minutes': rm,
                     'actual_minutes': am, 'daily_points': d, 'reviewed_points': r,
                     'actual_points': actual, 'daily_rate': dr, 'reviewed_rate': rr,
                     'actual_rate': ar, 'rate_changed': abs(dr - rr) > 1e-8,
                     'eligible': str(forecast.get(eligible_field)).strip().lower() in {'true', '1'}
                     if eligible_field else None,
                     'injury': outcome.get('in_game_injury') is True,
                     'minutes_only_points': rm * dr, 'rate_only_points': dm * rr})

    def summarize(group):
        if not group:
            return {'n': 0, 'minutes_mae': None, 'minutes_bias': None,
                    'rate_mae': None, 'fd_mae': None, 'mae_reduction': None,
                    'rate_changed_n': 0, 'improved_minutes_n': 0}
        def errors(forecasts, actual):
            return {f: mean(abs(row[f] - row[actual]) for row in group) for f in forecasts}
        minutes = errors(('daily_minutes', 'reviewed_minutes'), 'actual_minutes')
        rate = errors(('daily_rate', 'reviewed_rate'), 'actual_rate')
        points = errors(('daily_points', 'minutes_only_points', 'rate_only_points',
                         'reviewed_points'), 'actual_points')
        d, m, r, b = (points[k] for k in ('daily_points', 'minutes_only_points',
                                          'rate_only_points', 'reviewed_points'))
        return {'n': len(group), 'minutes_mae': minutes,
                'minutes_bias': {k: mean(row[k] - row['actual_minutes'] for row in group)
                                 for k in minutes},
                'rate_mae': rate, 'fd_mae': points,
                'mae_reduction': {'total': d - b, 'minutes': ((d - m) + (r - b)) / 2,
                                  'rate': ((d - r) + (m - b)) / 2},
                'rate_changed_n': sum(row['rate_changed'] for row in group),
                'improved_minutes_n': sum(abs(row['reviewed_minutes'] - row['actual_minutes']) + 1e-8
                                          < abs(row['daily_minutes'] - row['actual_minutes'])
                                          for row in group)}

    bins = {'decrease_5_plus': [], 'decrease_1_to_5': [], 'within_1': [],
            'increase_1_to_5': [], 'increase_5_plus': []}
    for row in rows:
        delta = row['reviewed_minutes'] - row['daily_minutes']
        key = ('decrease_5_plus' if delta <= -5 else 'decrease_1_to_5' if delta < -1
               else 'within_1' if delta <= 1 else 'increase_1_to_5' if delta < 5
               else 'increase_5_plus')
        bins[key].append(row)
    return {'scope': 'Compatible conditional played forecasts; descriptive factor arithmetic, not causal or calibrated.',
            'fields': dict(fields), 'played_n': len(played), 'excluded': excluded,
            'all_played': summarize(rows),
            'eligible_played': summarize([r for r in rows if r['eligible']]) if eligible_field else None,
            'played_excluding_injuries': summarize([r for r in rows if not r['injury']]),
            'by_adjustment': {k: summarize(v) for k, v in bins.items()}, 'rows': rows}



def _nba_value_diagnostics(frozen, actuals, played, fields, salary_field, eligible_field):
    """Rank observed common support only; no optimizer or ceiling probability."""
    groups = {'all_played': [], 'eligible_played': []}
    excluded = {}
    for pid in sorted(played):
        row = frozen.get(pid, {})
        salary = _number(row.get(salary_field))
        points = {f: _number(row.get(f)) for f in fields}
        if salary is None or not 0 < salary <= 60000:
            excluded[pid] = 'missing_or_invalid_salary'
            continue
        if not all(v is not None and 0 < v <= 150 for v in points.values()):
            excluded[pid] = 'missing_or_invalid_paired_forecast'
            continue
        if not -150 <= actuals[pid] <= 300:
            excluded[pid] = 'out_of_range_actual'
            continue
        item = {'id': pid, 'salary': salary, 'actual_value': actuals[pid] * 1000 / salary,
                'forecast_value': {f: v * 1000 / salary for f, v in points.items()}}
        groups['all_played'].append(item)
        if eligible_field and str(row.get(eligible_field)).strip().lower() in {'true', '1'}:
            groups['eligible_played'].append(item)

    def summarize(rows):
        n = len(rows)
        def outcomes(group):
            return {'n': len(group),
                    'mean_value': mean(r['actual_value'] for r in group) if group else None,
                    'hit6_n': sum(r['actual_value'] >= 6 for r in group),
                    'hit8_n': sum(r['actual_value'] >= 8 for r in group),
                    'below3_n': sum(r['actual_value'] < 3 for r in group)}
        def auc(field, threshold):
            hits = [r['forecast_value'][field] for r in rows if r['actual_value'] >= threshold]
            misses = [r['forecast_value'][field] for r in rows if r['actual_value'] < threshold]
            if not hits or not misses:
                return None
            return sum(1 if a > b else .5 if a == b else 0
                       for a in hits for b in misses) / (len(hits) * len(misses))
        k = math.ceil(n / 5)
        return {'outcomes': outcomes(rows), 'top_n': k, 'forecasts': {
            f: {'value_mae': mean(abs(r['forecast_value'][f] - r['actual_value'])
                                 for r in rows) if n else None,
                'auc6': auc(f, 6), 'auc8': auc(f, 8),
                'top_slice': outcomes(sorted(rows, key=lambda r: (-r['forecast_value'][f],
                                                                   r['id']))[:k])}
            for f in fields}}

    def by_band(rows):
        return {'all': summarize(rows),
                'salary_le_5000': summarize([r for r in rows if r['salary'] <= 5000]),
                'salary_5001_to_8999': summarize([r for r in rows if 5000 < r['salary'] < 9000]),
                'salary_ge_9000': summarize([r for r in rows if r['salary'] >= 9000])}
    return {'scope': 'Observed played common support; descriptive NBA salary bands and thresholds, not selection rules.',
            'salary_field': salary_field, 'played_n': len(played), 'excluded': excluded,
            'all_played': by_band(groups['all_played']),
            'eligible_played': by_band(groups['eligible_played']) if eligible_field else None,
            'rows': groups['all_played']}


def _nba_entry_diagnostics(entries, expected, frozen, actuals, fields, salary_field):
    """Describe authenticated-by-caller entered roster IDs, not candidate legality."""
    from collections import Counter
    seen, groups, sources = set(), {}, {}
    for row in entries:
        label, group = row.get('entry_id'), row.get('group')
        ids = row.get('player_ids')
        if (not isinstance(label, str) or not label.strip() or label in seen
                or group not in {'model', 'personal', 'leader'}
                or row.get('verified') is not True or not str(row.get('source') or '').strip()
                or not isinstance(ids, (list, tuple)) or len(ids) != 9
                or not all(isinstance(p, str) and p in expected for p in ids)
                or len(set(ids)) != 9):
            raise ValueError('Require unique, verified, exact nine-player entered roster records')
        seen.add(label)
        sources[label] = str(row['source'])
        groups.setdefault(group, []).append((label, ids))
    if not seen:
        raise ValueError('No verified entered roster records supplied')
    bands = ('salary_le_5000', 'salary_5001_to_8999', 'salary_ge_9000', 'salary_unknown')

    def salary_for(pid):
        value = _number(frozen.get(pid, {}).get(salary_field))
        return value if value is not None and 0 < value <= 60000 else None

    def band_for(pid):
        salary = salary_for(pid)
        return ('salary_unknown' if salary is None else 'salary_le_5000' if salary <= 5000
                else 'salary_5001_to_8999' if salary < 9000 else 'salary_ge_9000')

    def segment(ids):
        ids = list(ids)
        salaries = [salary_for(p) for p in ids]
        missing = sorted(p for p in ids if p not in actuals)
        # Empty structural segments are zero; missing evidence is never zero.
        actual = sum(actuals[p] for p in ids) if not missing else None
        forecasts, residuals, support = {}, {}, {}
        for f in fields:
            values = {p: _number(frozen.get(p, {}).get(f)) for p in ids}
            paired = [p for p in ids if p in actuals and values[p] is not None]
            forecasts[f] = sum(values.values()) if all(v is not None for v in values.values()) else None
            residuals[f] = actual - forecasts[f] if actual is not None and forecasts[f] is not None else None
            support[f] = {'paired_slots': len(paired),
                          'paired_actual_minus_forecast': sum(actuals[p] - values[p] for p in paired)
                          if paired else None}
        return {'slots': len(ids), 'salary': sum(salaries) if all(s is not None for s in salaries) else None,
                'actual': actual, 'forecast': forecasts, 'actual_minus_forecast': residuals,
                'paired_support': support, 'unresolved_ids': missing}

    out = {}
    for group, rosters in sorted(groups.items()):
        counts = Counter(p for _, ids in rosters for p in ids)
        n = len(rosters)
        core = sorted(p for p, count in counts.items() if count == n) if n > 1 else []
        entries_out = []
        for label, ids in rosters:
            missing = sorted(p for p in ids if p not in actuals)
            salaries = [_number(frozen.get(p, {}).get(salary_field)) for p in ids]
            salary = sum(salaries) if all(s is not None and 0 < s <= 60000 for s in salaries) else None
            totals = {}
            for f in fields:
                values = [_number(frozen.get(p, {}).get(f)) for p in ids]
                totals[f] = sum(values) if all(v is not None for v in values) else None
            entries_out.append({'entry_id': label, 'source': sources[label], 'player_ids': list(ids),
                                'unresolved_ids': missing,
                                'actual_total': sum(actuals[p] for p in ids) if not missing else None,
                                'salary_total': salary, 'frozen_forecast_totals': totals,
                                'salary_bands': {b: segment(p for p in ids if band_for(p) == b) for b in bands},
                                'core': segment(p for p in ids if p in core) if n > 1 else None,
                                'noncore': segment(p for p in ids if p not in core) if n > 1 else None})
        complete = [r['actual_total'] for r in entries_out if r['actual_total'] is not None]
        out[group] = {'entries_n': n, 'complete_actual_entries_n': len(complete),
                      'mean_complete_actual': mean(complete) if complete else None,
                      'unique_players': len(counts), 'exposure_counts': dict(sorted(counts.items())),
                      'all_entry_core': core,
                      'mean_pair_overlap': (sum(k * (k - 1) / 2 for k in counts.values())
                                            / math.comb(n, 2)) if n > 1 else None,
                      'core_actual_total': (sum(actuals[p] for p in core)
                                            if core and all(p in actuals for p in core) else None),
                      'entries': entries_out}
        # Use the same complete-entry cohort for each band's mean so the
        # contributions reconstruct the group's actual total exactly.
        comparable = [r for r in entries_out if r['actual_total'] is not None
                      and r['salary_total'] is not None]
        out[group]['salary_contributions'] = {
            'complete_entries_n': len(comparable),
            'mean_actual_total': mean(r['actual_total'] for r in comparable) if comparable else None,
            'bands': {b: {'mean_slots': mean(r['salary_bands'][b]['slots'] for r in comparable)
                          if comparable else None,
                          'mean_salary': mean(r['salary_bands'][b]['salary'] for r in comparable)
                          if comparable else None,
                          'mean_actual': mean(r['salary_bands'][b]['actual'] for r in comparable)
                          if comparable else None} for b in bands}}
        if n > 1:
            # Each forecast uses identical full-roster support for core and
            # noncore residuals; do not silently compare differently missing slots.
            residual_summary = {}
            for f in fields:
                paired = [r for r in entries_out if r['core']['actual_minus_forecast'][f] is not None
                          and r['noncore']['actual_minus_forecast'][f] is not None]
                residual_summary[f] = {
                    'complete_paired_entries_n': len(paired),
                    'mean_core_residual': mean(r['core']['actual_minus_forecast'][f] for r in paired)
                    if paired else None,
                    'mean_noncore_residual': mean(r['noncore']['actual_minus_forecast'][f] for r in paired)
                    if paired else None}
            out[group]['core_noncore_residuals'] = residual_summary
        else:
            out[group]['core_noncore_residuals'] = None
    gap = None
    if 'model' in out and 'leader' in out:
        model = out['model']['salary_contributions']
        leader = out['leader']['salary_contributions']
        if model['complete_entries_n'] and leader['complete_entries_n']:
            gap = {'model_complete_entries_n': model['complete_entries_n'],
                   'leader_complete_entries_n': leader['complete_entries_n'],
                   'actual_gap': leader['mean_actual_total'] - model['mean_actual_total'],
                   'band_gaps': {b: leader['bands'][b]['mean_actual'] - model['bands'][b]['mean_actual']
                                 for b in bands},
                   'warning': 'Observed leader sample is outcome-selected; differences reflect salary allocation '
                              'and outcomes, not causal player quality or field ownership.'}
    return {'scope': 'Caller-verified final NBA entries; descriptive overlap, not field ownership or legality certification.',
            'groups': out, 'leader_minus_model_salary_gap': gap}


def review_contest(*, contest_id, expected_ids, frozen_csv, forecast_fields,
                   outcomes, expected_sha256=None, capture_verified=False,
                   entries_reconciled=False, eligible_field=None, status_field=None,
                   workload_fields=None, workload_basis=None,
                   nba_salary_field=None, nba_verified_entries=None):
    """Grade every forecast field on the same verified outcome cohort.

    frozen_csv: bytes, with exact contest-scoped `id` and forecast columns.
    outcomes: mappings with id, participation (played/confirmed_dnp/
        confirmed_inactive/unknown), actual_fd, source, verified (True only
        after independent final outcome verification), and optional injury flag.
    Explicit approximate=True or evidence_conflict=True records are unresolved.
    Report all verified, played-only, injury-excluded played, and (if provided)
    positively eligible played cohorts separately.
    expected_ids: complete set from original contest export, not from outcomes.
    eligible_field: optional explicit true/false frozen eligibility column;
        status_field: optional archived status column. Neither changes scoring.
    capture_verified and entries_reconciled are caller-supplied evidence gates.
    Optional workload_fields maps daily_points/reviewed_points/daily_minutes/
    reviewed_minutes to distinct frozen columns. Caller must attest the
    compatible_conditional_on_playing basis; outcomes additionally need
    actual_minutes and minutes_verified=True. Missing minutes never become zero.
    This NBA diagnostic is separate from the existing point-accuracy support.
    Optional nba_salary_field names the original, caller-reconciled salary
    column. nba_verified_entries additionally requires entries_reconciled=True
    and verified exact final NBA nine-player ID rosters, source and group.
    Neither diagnostic verifies roster legality or changes selection.
    """
    ids = list(expected_ids)
    expected = set(ids)
    if (not expected or len(ids) != len(expected) or
            any(not isinstance(p, str) or not p.startswith(f'{contest_id}-') for p in ids)):
        raise ValueError('Expected unique, contest-scoped IDs from original export')
    fields = tuple(forecast_fields)
    if not fields or len(set(fields)) != len(fields):
        raise ValueError('Expected distinct forecast fields')
    digest = hashlib.sha256(frozen_csv).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError('Frozen forecast hash mismatch')
    reader = csv.DictReader(io.StringIO(frozen_csv.decode('utf-8-sig')))
    required = {'id', *fields}
    if eligible_field:
        required.add(eligible_field)
    if status_field:
        required.add(status_field)
    if workload_fields is not None:
        keys = {'daily_points', 'reviewed_points', 'daily_minutes', 'reviewed_minutes'}
        if (not isinstance(workload_fields, dict) or set(workload_fields) != keys
                or not all(isinstance(v, str) and v for v in workload_fields.values())
                or len(set(workload_fields.values())) != 4
                or not {workload_fields['daily_points'], workload_fields['reviewed_points']} <= set(fields)
                or workload_basis != 'compatible_conditional_on_playing'):
            raise ValueError('Require explicit compatible workload and point fields/basis')
        required.update(workload_fields.values())
    elif workload_basis is not None:
        raise ValueError('Workload basis requires workload fields')
    if nba_salary_field is not None:
        if (not isinstance(nba_salary_field, str) or not nba_salary_field
                or nba_salary_field in {'id', *fields}
                or (workload_fields is not None and nba_salary_field in workload_fields.values())):
            raise ValueError('Require distinct original salary column')
        required.add(nba_salary_field)
    if nba_verified_entries is not None and (nba_salary_field is None or entries_reconciled is not True):
        raise ValueError('Entry diagnostics require original salaries and reconciled entries')
    if not required.issubset(reader.fieldnames or ()):
        raise ValueError('Missing frozen forecast columns')
    frozen = _index(reader, expected, 'forecast')
    observed = _index(outcomes, expected, 'outcome')
    actuals, unresolved, injuries, excluded_played = {}, [], [], []
    played, nonparticipants, approximate, conflicts = [], [], [], []
    for pid in sorted(expected):
        row = observed.get(pid, {})
        participation = row.get('participation')
        score = _number(row.get('actual_fd'))
        # Explicitly approximate or conflicting evidence never enters verified metrics,
        # even if a caller accidentally sets verified=True. Legacy rows retain semantics.
        if row.get('evidence_conflict') is True:
            conflicts.append(pid)
            unresolved.append(pid)
            continue
        if row.get('approximate') is True:
            approximate.append(pid)
            unresolved.append(pid)
            continue
        if (row.get('verified') is not True or not str(row.get('source') or '').strip()
                or participation not in {'played', 'confirmed_dnp', 'confirmed_inactive'}
                or score is None):
            unresolved.append(pid)
            continue
        if participation != 'played' and score != 0:
            raise ValueError(f'Nonzero result for confirmed nonparticipant {pid}')
        actuals[pid] = score
        (played if participation == 'played' else nonparticipants).append(pid)
        if row.get('in_game_injury') is True:
            injuries.append(pid)
        if participation == 'played' and eligible_field:
            if str(frozen.get(pid, {}).get(eligible_field)).strip().lower() in {'false', '0'}:
                excluded_played.append({'id': pid, 'frozen_status': frozen[pid].get(status_field),
                                        'actual_fd': score})
    missing_forecast = {f: sorted(p for p in expected if _number(frozen.get(p, {}).get(f)) is None)
                        for f in fields}
    common = sorted(p for p in actuals if all(_number(frozen.get(p, {}).get(f)) is not None for f in fields))
    def metrics(cohort):
        return {'n': len(cohort), 'mae': {f: mean(abs(_number(frozen[p][f])-actuals[p]) for p in cohort)
                                         if cohort else None for f in fields},
                'bias': {f: mean(_number(frozen[p][f])-actuals[p] for p in cohort)
                         if cohort else None for f in fields}}
    played_common = [p for p in common if p in played]
    # Eligibility must be affirmative, not merely missing or not explicitly false.
    eligible_played = ([p for p in played_common if str(frozen[p].get(eligible_field)).strip().lower() in {'true', '1'}]
                       if eligible_field else None)
    blockers = []
    if set(frozen) != expected:
        blockers.append('missing_frozen_player_records')
    if expected_sha256 is None:
        blockers.append('unverified_archive_hash')
    if capture_verified is not True:
        blockers.append('uncertified_capture_provenance')
    if unresolved:
        blockers.append('unresolved_final_outcomes')
    if entries_reconciled is not True:
        blockers.append('unreconciled_entries')
    if not common:
        blockers.append('no_common_forecast_outcome_support')
    # Missing values can be legitimate (e.g. unsupported kicker/DST fields).
    # Expose them, never turn them into zeros or claim full model coverage.
    result = {'contest_id': str(contest_id), 'pool_n': len(expected), 'frozen_n': len(frozen),
            'verified_outcome_n': len(actuals), 'unresolved_ids': unresolved,
            'missing_forecast_ids': missing_forecast,
            'common_support': metrics(common),
            'played_common_support': metrics(played_common),
            'played_excluding_injuries': metrics([p for p in played_common if p not in injuries]),
            'eligible_played_common_support': metrics(eligible_played) if eligible_played is not None else None,
            'verified_played_n': len(played),
            'verified_nonparticipant_n': len(nonparticipants),
            'approximate_outcome_ids': approximate,
            'conflicting_outcome_ids': conflicts,
            'excluding_confirmed_in_game_injuries': metrics([p for p in common if p not in injuries]),
            'excluded_at_capture_but_played': excluded_played,
            'sha256': digest, 'blockers': blockers,
            'reconciliation_complete': not blockers,
            'full_forecast_coverage': not any(missing_forecast.values()),
            'warning': 'Excluded-but-played is retrospective, not proof of pre-lock news. No scoring promotion.'}
    if workload_fields is not None:
        result['workload_diagnostics'] = _workload_diagnostics(
            frozen, observed, actuals, played, workload_fields, eligible_field)
    if nba_salary_field is not None:
        result['nba_value_diagnostics'] = _nba_value_diagnostics(
            frozen, actuals, played, fields, nba_salary_field, eligible_field)
    if nba_verified_entries is not None:
        result['nba_entry_diagnostics'] = _nba_entry_diagnostics(
            nba_verified_entries, expected, frozen, actuals, fields, nba_salary_field)
    return result
