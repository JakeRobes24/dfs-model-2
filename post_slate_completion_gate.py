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


def review_contest(*, contest_id, expected_ids, frozen_csv, forecast_fields,
                   outcomes, expected_sha256=None, capture_verified=False,
                   entries_reconciled=False, eligible_field=None, status_field=None):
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
    return {'contest_id': str(contest_id), 'pool_n': len(expected), 'frozen_n': len(frozen),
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
