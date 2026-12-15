"""NFL game environment evidence, research-only and contest scoped.

Article update timestamps are not quote timestamps. Provider-implied points
and sportsbook-derived totals are contextual estimates, not player forecasts.
"""
from collections import defaultdict
from datetime import date, timedelta
from statistics import median
from zoneinfo import ZoneInfo
import math

from nfl_daily_audit import game
from nfl_projection_review import stamp

ET = ZoneInfo('America/New_York')


def _number(value, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError('Invalid numerical market input')
    return value


def review_game_environment(audit, packet, *, slate_date, cutoff_utc):
    cutoff = stamp(cutoff_utc)
    day = date.fromisoformat(slate_date)
    scope = ('contest_id', 'contest_sha256', 'daily_sha256')
    if any(not audit.get(key) or packet.get(key) != audit[key] for key in scope):
        raise ValueError('Market packet scope mismatch')
    if packet.get('slate_date') != slate_date:
        raise ValueError('Market packet date mismatch')
    games = {game(p['game']) for p in audit['players']}
    if not games or '' in games:
        raise ValueError('Exact contest matchups required')
    rows = packet.get('rows')
    if not isinstance(rows, list):
        raise ValueError('Market rows required')
    groups = defaultdict(list)
    rejected = []
    for i, row in enumerate(rows, 1):
        try:
            g = row['game']
            if g not in games or game(g) != g:
                raise ValueError('Unknown or noncanonical game')
            kickoff = stamp(row['kickoff'])
            observed = stamp(row['observed_at'])
            published = stamp(row['published_at'])
            if kickoff.astimezone(ET).date() != day or not published <= observed <= cutoff < kickoff:
                raise ValueError('Invalid decision window')
            if cutoff - published > timedelta(hours=24):
                raise ValueError('Stale source publication')
            for key in ('source', 'source_url', 'book'):
                if not isinstance(row.get(key), str) or not row[key].strip():
                    raise ValueError('Missing source provenance')
            if not row['source_url'].startswith('https://'):
                raise ValueError('Source URL required')
            total = _number(row['total'], 20, 100)
            spread = _number(row['home_spread'], -40, 40)
            if abs(spread) >= total:
                raise ValueError('Impossible implied score')
            quote = row.get('quoted_at')
            timed = False
            if quote is not None:
                quoted = stamp(quote)
                if not quoted <= observed or cutoff - quoted > timedelta(hours=2):
                    raise ValueError('Invalid or stale quote timestamp')
                timed = True
            groups[(g, row['book'].strip().casefold())].append((i, {
                **row, 'implied_home': (total-spread)/2, 'implied_away': (total+spread)/2,
                'timed_quote': timed}))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            rejected.append({'row': i, 'reason': str(exc)})
    accepted = defaultdict(list)
    for (g, book), versions in groups.items():
        # A source article with no explicit quote time cannot supersede a timed
        # quote. Simultaneous contradictions for a bookmaker remain unresolved.
        timed = [item for item in versions if item[1]['timed_quote']]
        available = timed or versions
        field = 'quoted_at' if timed else 'published_at'
        newest = max(stamp(r[field]) for _, r in available)
        latest = [(i, r) for i, r in available if stamp(r[field]) == newest]
        signatures = {(stamp(r['kickoff']), r['total'], r['home_spread']) for _, r in latest}
        if len(signatures) != 1:
            rejected.extend({'row': i, 'reason': 'Conflicting current book records'} for i, _ in latest)
            continue
        accepted[g].append(min(latest, key=lambda x: (stamp(x[1]['observed_at']), x[1]['source']))[1])
    output = []
    for g in sorted(games):
        refs = sorted(accepted[g], key=lambda r: r['book'].casefold())
        timed = [r for r in refs if r['timed_quote']]
        # Summarize only explicitly timestamped fresh quotes. Median of implied
        # team scores, not a separately mixed total and spread.
        output.append(dict(game=g, references=refs, reference_count=len(refs),
                           timed_quote_count=len(timed),
                           timed_implied_home=median(r['implied_home'] for r in timed) if timed else None,
                           timed_implied_away=median(r['implied_away'] for r in timed) if timed else None))
    return {**{key: audit[key] for key in scope}, 'slate_date': slate_date,
            'cutoff_utc': cutoff_utc, 'games': output,
            'rejected': sorted(rejected, key=lambda r: r['row']), 'certified': False,
            'warning': 'Advisory market context only; quote timestamps and schedule are not independently authenticated. No scoring adjustment.'}
