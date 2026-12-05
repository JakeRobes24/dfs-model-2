"""Chronological scoreboard scoring-tier proxy; NOT a FanDuel D/ST forecast."""
import argparse
import csv
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from statistics import mean

from nfl_dst_results import _allowance


def _score(value):
    return _allowance(math.floor(max(0., value) + .5))


def _games(rows):
    """Inputs are already restricted to the documented 2025/26 regular seasons."""
    seen = set()
    groups = {2025: [], 2026: []}
    for row in rows:
        season, week = int(row['season']), int(row['week'])
        away, home = row['away_team'], row['home_team']
        gid = row['game_id']
        if (season not in groups or not 1 <= week <= (18 if season == 2025 else 11)
                or not away or not home or away == home or gid in seen
                or gid != f'{season}_{week:02d}_{away}_{home}'):
            raise ValueError('Invalid or duplicate game identity or evaluation week')
        seen.add(gid)
        scores = [float(row[k]) for k in ('away_score', 'home_score')]
        spread, total = float(row['spread_line']), float(row['total_line'])
        if (not all(math.isfinite(v) for v in [*scores, spread, total])
                or any(v < 0 or v > 100 or not v.is_integer() for v in scores)
                or not 20 <= total <= 100 or abs(spread) >= total):
            raise ValueError('Invalid scoreboard or closing market values')
        # nflverse spread_line is positive for a home favorite.
        for club, actual, expected in zip((away, home), scores,
                                         ((total-spread)/2, (total+spread)/2)):
            groups[season].append(dict(game=gid, week=week, team=club,
                                       actual=actual, expected=expected))
    if min(len({r['game'] for r in group}) for group in groups.values()) < 20:
        raise ValueError('At least 20 games required in each season')
    return groups


def summarize(rows):
    if not rows:
        return None
    return dict(n=len(rows), team_points_mae=mean(abs(r['actual']-r['expected']) for r in rows),
                **{f'{k}_{metric}': value for k in ('point','dist') for metric,value in (
                    ('mae', mean(abs(r[k]-r['outcome']) for r in rows)),
                    ('rmse', math.sqrt(mean((r[k]-r['outcome'])**2 for r in rows))),
                    ('bias', mean(r[k]-r['outcome'] for r in rows)))})


def review_scoreboard_tiers(rows):
    groups = _games(rows)
    training, evaluation = groups[2025], groups[2026]
    residuals = [r['actual']-r['expected'] for r in training]
    # Use only earlier-season errors. Equal-weight empirical distribution;
    # repeated scores and residuals retain their historical multiplicity.
    counts = Counter(residuals)
    detail = []
    for r in evaluation:
        p = r['expected']
        dist = sum(n*_score(p+e) for e,n in counts.items())/len(residuals)
        detail.append(dict(r, point=_score(p), dist=dist, outcome=_score(r['actual'])))
    bands = {'<18': lambda p: p < 18, '18-23.99': lambda p: 18 <= p < 24,
             '24+': lambda p: p >= 24}
    return dict(research_only=True, target='scoreboard-derived scoring-tier proxy',
                train=dict(games=len(training)//2, rows=len(training), residual_bias=mean(residuals),
                           residual_sd=math.sqrt(mean((e-mean(residuals))**2 for e in residuals))),
                test=dict(games=len(evaluation)//2, **summarize(detail)),
                bands={name: summarize([r for r in detail if test(r['expected'])]) for name,test in bands.items()},
                weeks={str(w): summarize([r for r in detail if r['week']==w])
                       for w in sorted({r['week'] for r in detail})},
                rows=detail, warning='Closing lines and final scoreboard totals, not certified pre-lock forecasts or true D/ST points allowed. No scoring promotion.')


def review_csv(path):
    raw = path.read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError('Schedule input exceeds research size limit')
    import io
    result = review_scoreboard_tiers(list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))))
    return dict(result, input_sha256=hashlib.sha256(raw).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input_csv', type=Path)
    print(json.dumps(review_csv(parser.parse_args().input_csv), indent=2, allow_nan=False))
