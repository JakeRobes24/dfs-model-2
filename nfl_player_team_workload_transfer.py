"""Research-only player workload transfer from team opponent history.

Replay the existing private workload ZIP against the team matchup archive.
No current projection, role certification, lineup or scoring integration.
"""
import argparse
import csv
import hashlib
import io
import json
import math
from collections import Counter
from pathlib import Path
from statistics import mean
from zipfile import ZipFile

from nfl_sunday_transfer_review import workload_rows, WEIGHTS
from nfl_team_matchup_transfer import forecasts

METRIC_MAP = {'carries': 'rush_plays', 'targets': 'pass_plays',
              'offense_snaps': 'plays'}
TEAM_WEIGHT = .5


def mae(rows, strength):
    return mean(abs(r['actual'] - r['four_game'] *
                    (1 + strength * (r['ratio'] - 1))) for r in rows)


def compare_workloads(team_rows, training, evaluation):
    # Existing chronological validator requires paired games and strict prior
    # season/week windows. Use the already frozen team weight, not target data.
    lookup = {(r['game_id'], r['team'], r['metric']): r
              for r in forecasts(team_rows)}
    detail, excluded = [], Counter()
    for season, rows in ((2025, training), (2026, evaluation)):
        groups = workload_rows(rows, season)
        for metric, group in groups.items():
            for r in group:
                hit = lookup.get((r['game'], r['team'], METRIC_MAP[metric]))
                reason = None
                if hit is None:
                    reason = 'no_team_forecast'
                elif r['signal_game'] != hit['offense_history_games'][-1]:
                    reason = 'signal_not_latest_team_game'
                elif hit['baseline'] <= 0:
                    reason = 'nonpositive_team_baseline'
                if reason:
                    excluded[f'{season}|{metric}|{reason}'] += 1
                    continue
                base, opp = hit['baseline'], hit['opponent']
                blend = (1 - TEAM_WEIGHT) * base + TEAM_WEIGHT * opp
                ratio = blend / base
                if not math.isfinite(ratio) or ratio <= 0:
                    raise ValueError('Invalid team workload ratio')
                detail.append(dict(r, season=season, team_baseline=base,
                    team_opponent=opp, team_blend=blend, ratio=ratio,
                    team_prior=hit['offense_history_games'],
                    def_prior=hit['defense_history_games']))
    result = {}
    for metric in METRIC_MAP:
        train = [r for r in detail if r['season']==2025 and r['metric']==metric]
        test = [r for r in detail if r['season']==2026 and r['metric']==metric]
        train_games = len({r['game'] for r in train})
        test_games = len({r['game'] for r in test})
        if train_games < 20 or test_games < 10:
            raise ValueError('Insufficient matched game coverage')
        losses = [mae(train, w) for w in WEIGHTS]
        fit = next(w for w, loss in zip(WEIGHTS, losses)
                   if loss <= min(losses) + 1e-12)
        result[metric] = dict(train_n=len(train), test_n=len(test),
            train_games=train_games, test_games=test_games, train_mae=losses,
            fit=fit, test_baseline=mae(test, 0),
            test_full_team_adjustment=mae(test, 1), test_fitted=mae(test, fit),
            test_last_game=mean(abs(r['last_game']-r['actual']) for r in test),
            test_by_position={p:dict(n=len(g), baseline=mae(g,0),
                full=mae(g,1), fit=mae(g,fit))
                for p in sorted({r['position'] for r in test})
                for g in [[r for r in test if r['position']==p]]})
    return dict(research_only=True, summary=result, excluded=dict(excluded),
        detail=detail, warning='Selected historical workload transitions only. '
        'Team plays are proxies, not individual denominators. Player four-game '
        'history IDs and original publication chronology remain unverified. '
        'No injury/role inference, full roster allocation, or scoring promotion.')


def review_archives(team_path, player_path):
    team_raw, player_raw = team_path.read_bytes(), player_path.read_bytes()
    if max(len(team_raw), len(player_raw)) > 2_000_000:
        raise ValueError('Oversized research input')
    packet = json.loads(team_raw)
    with ZipFile(io.BytesIO(player_raw)) as archive:
        def read(name):
            if archive.namelist().count(name)!=1 or archive.getinfo(name).file_size>2_000_000:
                raise ValueError('Missing, duplicate or oversized workload archive member')
            return list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
        result = compare_workloads(packet['inputs'], read('handoffs-2025.csv'),
                                   read('handoffs-2026.csv'))
    return dict(result, team_sha256=hashlib.sha256(team_raw).hexdigest(),
                workload_sha256=hashlib.sha256(player_raw).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('team_archive', type=Path)
    parser.add_argument('workload_archive', type=Path)
    args = parser.parse_args()
    print(json.dumps(review_archives(args.team_archive, args.workload_archive),
                     indent=2, allow_nan=False))
