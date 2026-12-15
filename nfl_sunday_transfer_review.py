"""Offline NFL research archive review; never modifies live projections."""
import argparse
import csv
import hashlib
import io
import json
import math
import re
from collections import defaultdict
from statistics import mean
from zipfile import ZipFile

WEIGHTS = (0., .25, .5, .75, 1.)
METRICS = ('carries', 'offense_snaps', 'targets')
TD_MODELS = ('event_forecast', 'flat_rate_forecast', 'zone_rate_forecast')
POSITIONS = {'RB', 'WR', 'TE'}


def number(value, *, upper=None):
    value = float(value)
    if not math.isfinite(value) or value < 0 or (upper is not None and value > upper):
        raise ValueError('Invalid numerical observation')
    return value


def game_week(value, season):
    match = re.fullmatch(r'(\d{4})_(\d{2})_[A-Z]+_[A-Z]+', value)
    if not match or int(match[1]) != season or not 1 <= int(match[2]) <= 18:
        raise ValueError('Invalid season or game identifier')
    return int(match[2])


def workload_rows(rows, season):
    groups = defaultdict(list)
    seen = set()
    for row in rows:
        key = (row['player_id'], row['team'], row['game'], row['metric'])
        if (key in seen or not key[0] or not key[1] or row['metric'] not in METRICS
                or row['position'] not in POSITIONS):
            raise ValueError('Duplicate or invalid workload identity')
        seen.add(key)
        week = game_week(row['game'], season)
        if game_week(row['signal_game'], season) >= week or int(row['week']) != week:
            raise ValueError('Workload signal is not strictly earlier')
        if any(row['team'] not in row[name].split('_')[2:] for name in ('game', 'signal_game')):
            raise ValueError('Workload team does not match game')
        groups[row['metric']].append({**row, **{k: number(row[k]) for k in ('actual', 'last_game', 'four_game')}})
    if set(groups) != set(METRICS):
        raise ValueError('Incomplete workload metric coverage')
    return groups


def mae(rows, weight):
    return mean(abs(r['actual'] - (r['four_game'] + weight * (r['last_game'] - r['four_game']))) for r in rows)


def transfer_review(training, evaluation):
    train, test = workload_rows(training, 2025), workload_rows(evaluation, 2026)
    output = {}
    for metric in METRICS:
        a, b = train[metric], test[metric]
        train_games = len({r['game'] for r in a})
        test_games = len({r['game'] for r in b})
        if train_games < 20 or test_games < 10:
            raise ValueError('Insufficient independent game coverage')
        losses = [mae(a, w) for w in WEIGHTS]
        # Near ties favor the established four-game baseline.
        weight = next(w for w, loss in zip(WEIGHTS, losses) if loss <= min(losses) + 1e-12)
        output[metric] = dict(train_rows=len(a), test_rows=len(b), train_games=train_games,
                              test_games=test_games, weight=weight, train_mae=losses,
                              test_baseline=mae(b, 0), test_last=mae(b, 1), test_frozen=mae(b, weight))
    return output


def touchdown_review(rows):
    groups = defaultdict(list)
    seen = set()
    for row in rows:
        key = (row['game_id'], row['team'], row['gsis_id'])
        if key in seen or not key[2] or row['position'] not in POSITIONS:
            raise ValueError('Duplicate or invalid touchdown identity')
        seen.add(key)
        week = game_week(row['game_id'], 2026)
        if week != int(row['week']) or row['team'] not in row['game_id'].split('_')[2:]:
            raise ValueError('Touchdown game mismatch')
        outcome = number(row['event'], upper=1)
        if outcome not in (0., 1.):
            raise ValueError('Expected binary touchdown event')
        values = {k: number(row[k], upper=1) for k in TD_MODELS}
        groups[week].append((outcome, values))
    if not groups:
        raise ValueError('Missing touchdown observations')
    def summarize(items):
        return dict(n=len(items), event_rate=mean(y for y, _ in items),
                    brier={k: mean((p[k]-y)**2 for y, p in items) for k in TD_MODELS})
    return {'overall': summarize([item for items in groups.values() for item in items]),
            'weeks': {str(w): summarize(items) for w, items in sorted(groups.items())}}


def review_archive(path):
    raw = path.read_bytes()
    with ZipFile(io.BytesIO(raw)) as archive:
        def read(name):
            if archive.namelist().count(name) != 1 or archive.getinfo(name).file_size > 2_000_000:
                raise ValueError('Missing, duplicate or oversized evidence file')
            return list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
        return dict(archive_sha256=hashlib.sha256(raw).hexdigest(), research_only=True,
                    workload=transfer_review(read('handoffs-2025.csv'), read('handoffs-2026.csv')),
                    touchdowns=touchdown_review(read('sunday-td.csv')))


if __name__ == '__main__':
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    print(json.dumps(review_archive(args.archive), indent=2, allow_nan=False))
