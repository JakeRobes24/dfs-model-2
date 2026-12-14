"""Read-only exact-contest NFL reference coverage and research priorities."""
from collections import Counter
from datetime import timedelta
import math

from nfl_daily_audit import game, team
from nfl_projection_review import stamp

SOURCES = {'4for4': 'projection_fd', 'Daily Fantasy Fuel': 'projection_fd', 'PropSims': 'median_fd',
           'DailyFantasy.tips': 'reference_fd', 'DFS Studio': 'projection_fd', 'Footballguys': 'projection_fd'}
UNTIMED_SOURCES = {'DailyFantasy.tips', 'DFS Studio', 'Footballguys'}
UNAVAILABLE = {'out', 'inactive', 'ir', 'suspended'}


def valid_points(value):
    return type(value) in (int, float) and math.isfinite(value) and -30 <= value <= 150


def salary_band(salary):
    return '<6000' if salary < 6000 else '6000-7999' if salary < 8000 else '8000+'


def coverage_audit(audit, references=None, *, cutoff_utc=None):
    """Count exact identity matches, not consensus votes. Never replace DAILY.

    Collector reports must match both uploaded-file fingerprints. Untimed
    DailyFantasy.tips estimates and market-derived medians remain references,
    not interchangeable expected fantasy point forecasts.
    """
    references = references or {}
    cutoff = stamp(cutoff_utc) if cutoff_utc else None
    players = audit['players']
    by_id = {p['player_id']: p for p in players}
    if len(by_id) != len(players):
        raise ValueError('Duplicate contest ID in coverage audit')
    scope = ('contest_id', 'contest_sha256', 'daily_sha256')
    accepted = {}
    source_status = {}
    for source, field in SOURCES.items():
        report = references.get(source)
        if report is None:
            source_status[source] = {'status': 'not captured', 'matched': 0, 'timed': 0}
            continue
        if (not isinstance(report, dict) or
                any(not audit.get(k) or report.get(k) != audit[k] for k in scope)):
            source_status[source] = {'status': 'scope mismatch', 'matched': 0, 'timed': 0}
            continue
        if not isinstance(report.get('rows'), list):
            source_status[source] = {'status': 'invalid rows', 'matched': 0, 'timed': 0}
            continue
        counts = Counter(r.get('player_id') for r in report['rows'] if isinstance(r, dict)
                         and isinstance(r.get('player_id'), str))
        hits = {}
        for row in report['rows']:
            if not isinstance(row, dict) or not isinstance(row.get('player_id'), str):
                continue
            pid = row['player_id']
            p = by_id.get(pid)
            if (p is None or counts[pid] != 1 or pid in report.get('ambiguous_ids', [])
                    or str(p['status']).lower() in UNAVAILABLE
                    or not team(row.get('team')) or team(row.get('team')) != team(p['team'])
                    or not game(row.get('game')) or game(row.get('game')) != game(p['game'])
                    or row.get('position') not in p['positions']
                    or not valid_points(row.get(field))):
                continue
            timed = False
            try:
                observed = stamp(row.get('observed_at', report.get('observed_at')))
                if cutoff is not None and observed > cutoff:
                    continue
                if source not in UNTIMED_SOURCES and cutoff is not None:
                    published = stamp(row.get('published_at'))
                    if published > observed or cutoff - published > timedelta(hours=24):
                        continue
                    if report.get('cutoff_utc') is None or stamp(report['cutoff_utc']) != cutoff:
                        continue
                    if source == 'PropSims' and not observed < stamp(row.get('kickoff')):
                        continue
                    timed = True
            except ValueError:
                # An absent or malformed timestamp cannot establish a timed match.
                # Retain only explicitly untimed source observations, with known time.
                continue
            hits[pid] = {'value': row[field], 'timed': timed,
                         'kind': 'median' if source == 'PropSims' else 'reference'}
        accepted[source] = hits
        source_status[source] = {'status': 'captured', 'matched': len(hits),
                                 'timed': sum(x['timed'] for x in hits.values())}
    output = []
    for p in players:
        pid = p['player_id']
        baseline = p.get('projection_fd')
        unlabeled = p.get('unlabeled_fd_candidate')
        refs = {s: rows[pid] for s, rows in accepted.items() if pid in rows}
        timed = sum(x['timed'] for x in refs.values())
        eligible = str(p['status']).lower() not in UNAVAILABLE
        has_daily = valid_points(baseline)
        if not eligible:
            priority = 'contest unavailable'
        elif not has_daily and timed:
            priority = 'missing DAILY with timed reference'
        elif not has_daily and valid_points(unlabeled):
            priority = 'unlabeled DAILY requires review'
        elif not has_daily:
            priority = 'missing DAILY requires research'
        elif timed == 0:
            priority = 'DAILY without timed reference'
        else:
            priority = 'DAILY with timed reference'
        output.append(dict(player_id=pid, player=p['player'], team=p['team'],
                           game=p['game'], position='/'.join(p['positions']),
                           salary=p['salary'], salary_band=salary_band(p['salary']),
                           status=p['status'], eligible=eligible, daily_fd=baseline,
                           has_daily=has_daily, unlabeled_fd_candidate=unlabeled,
                           references=refs, timed_reference_count=timed,
                           reference_count=len(refs), priority=priority))
    active = [r for r in output if r['eligible']]
    def summarize(rows):
        return dict(players=len(rows), daily=sum(r['has_daily'] for r in rows),
                    missing_daily=sum(not r['has_daily'] for r in rows),
                    timed_reference=sum(r['timed_reference_count'] > 0 for r in rows),
                    missing_daily_with_timed_reference=sum(not r['has_daily'] and r['timed_reference_count'] > 0 for r in rows),
                    missing_daily_without_timed_reference=sum(not r['has_daily'] and r['timed_reference_count'] == 0 for r in rows))
    groups = {}
    for key in ('position', 'salary_band', 'game'):
        groups[key] = [{key: value, **summarize([r for r in active if r[key] == value])}
                       for value in sorted({r[key] for r in active},
                                           key=('<6000', '6000-7999', '8000+').index if key == 'salary_band' else None)]
    return {**{k: audit[k] for k in scope}, 'cutoff_utc': cutoff_utc,
            'summary': summarize(active), 'source_status': source_status,
            'groups': groups, 'players': output, 'certified': False,
            'warning': 'Reference coverage only. No independent-family consensus, scoring change, or player exclusion.'}


def coverage_checkpoint(audit, references, *, cutoff_utc=None, previous=None):
    """Create complete recoverable advisory evidence; a blank refresh never erases a prior capture."""
    scope = ('contest_id', 'contest_sha256', 'daily_sha256')
    previous = previous or {}
    prior_audit = previous.get('audit', {})
    prior_refs = previous.get('references', {})
    if not references and cutoff_utc is None and isinstance(prior_audit, dict) and isinstance(prior_refs, dict):
        if all(audit.get(k) and audit[k] == prior_audit.get(k) for k in scope):
            references = prior_refs
            cutoff_utc = prior_audit.get('cutoff_utc')
    gaps = coverage_audit(audit, references, cutoff_utc=cutoff_utc)
    return {'audit': gaps, 'references': references}


def coverage_checkpoint_bytes(packet):
    """Deterministic evidence; no fresh timestamp asserted for recovered provider rows."""
    import json
    return {
        'nfl_source_attempts.json': json.dumps(packet['references'], sort_keys=True, allow_nan=False).encode(),
        'nfl_player_coverage.json': json.dumps(packet['audit'], sort_keys=True, allow_nan=False).encode(),
    }
