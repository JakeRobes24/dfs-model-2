"""Manual timestamped kickoff-weather review, separate from live forecasts.

A provider snapshot can supplement a missing official weather receipt. It does
not verify roof status, supply an hourly weather trace, or adjust player scores.
"""
from collections import defaultdict
from datetime import date, timedelta
import math

from nfl_daily_audit import game
from nfl_projection_review import stamp

FIELDS = {'temperature_f': (-100, 150), 'sustained_wind_mph': (0, 160),
          'gust_mph': (0, 200), 'precipitation_probability_pct': (0, 100)}
ET = __import__('zoneinfo').ZoneInfo('America/New_York')


def review_kickoff_weather(audit, packet, *, slate_date, cutoff_utc):
    cutoff = stamp(cutoff_utc)
    day = date.fromisoformat(slate_date)
    if any(not audit.get(k) or packet.get(k) != audit[k]
           for k in ('contest_id', 'contest_sha256', 'daily_sha256')):
        raise ValueError('Weather evidence does not match exact contest inputs')
    if packet.get('slate_date') != slate_date:
        raise ValueError('Weather evidence date mismatch')
    games = {game(p['game']) for p in audit['players']}
    if not games or '' in games:
        raise ValueError('Exact contest matchups required')
    rows = packet.get('rows')
    if not isinstance(rows, list):
        raise ValueError('Weather evidence rows required')
    accepted = defaultdict(list)
    rejected = []
    seen = defaultdict(list)
    for i, row in enumerate(rows):
        try:
            matchup = game(row['game'])
            if matchup not in games or row['game'] != matchup:
                raise ValueError('unknown or noncanonical matchup')
            kickoff = stamp(row['kickoff'])
            forecast = stamp(row['forecast_asof'])
            observed = stamp(row['observed_at'])
            if kickoff.astimezone(ET).date() != day or not forecast <= observed <= cutoff < kickoff:
                raise ValueError('date or decision-window mismatch')
            if cutoff - forecast > timedelta(hours=24):
                raise ValueError('stale kickoff forecast')
            if row.get('scope') != 'kickoff' or row.get('exposure') != 'provider_reported_outdoor':
                raise ValueError('not a comparable outdoor kickoff forecast')
            for field in ('source', 'source_family', 'source_url', 'venue'):
                if not isinstance(row.get(field), str) or not row[field].strip():
                    raise ValueError('missing source or venue provenance')
            if not row['source_url'].startswith('https://'):
                raise ValueError('source URL required')
            values = {}
            for field, (lo, hi) in FIELDS.items():
                value = row.get(field)
                if value is not None and (type(value) not in (int, float)
                                          or not math.isfinite(value) or not lo <= value <= hi):
                    raise ValueError('invalid weather measurement')
                values[field] = value
            if all(v is None for v in values.values()):
                raise ValueError('no numerical weather evidence')
            key = (matchup, row['source_family'].strip().casefold())
            seen[key].append((i, {**row, **values}))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            rejected.append({'row': i+1, 'reason': str(exc)})
    # Duplicate or contradictory same-family receipts do not multiply evidence.
    for (matchup, family), options in seen.items():
        newest = max(stamp(r['forecast_asof']) for _, r in options)
        latest = [(i, r) for i, r in options if stamp(r['forecast_asof']) == newest]
        signatures = {(stamp(r['kickoff']), r['venue'], *(r[f] for f in FIELDS)) for _, r in latest}
        if len(signatures) != 1:
            rejected.extend({'row': i+1, 'reason': 'conflicting current family receipts'} for i, _ in latest)
            continue
        _, row = min(latest, key=lambda x: (stamp(x[1]['observed_at']), x[1]['source']))
        accepted[matchup].append(row)
    output = []
    for matchup in sorted(games):
        refs = accepted[matchup]
        flags = set()
        for row in refs:
            if (row['sustained_wind_mph'] is not None and row['sustained_wind_mph'] >= 15
                    or row['gust_mph'] is not None and row['gust_mph'] >= 25):
                flags.add('wind review')
            if row['precipitation_probability_pct'] is not None and row['precipitation_probability_pct'] >= 50:
                flags.add('precipitation review')
        output.append({'game': matchup, 'reference_count': len(refs),
                       'flags': sorted(flags), 'references': refs,
                       'status': 'advisory kickoff reference' if refs else 'no accepted kickoff reference'})
    return {'contest_id': audit['contest_id'], 'contest_sha256': audit['contest_sha256'],
            'daily_sha256': audit['daily_sha256'], 'slate_date': slate_date,
            'cutoff_utc': cutoff_utc, 'games': output, 'rejected': sorted(rejected, key=lambda r: r['row']),
            'certified': False, 'warning': 'Manual source-reported kickoff conditions only. '
            'Schedule, venue and upstream independence not independently certified by this parser. '
            'No projection changes or game-long forecast assumptions.'}
