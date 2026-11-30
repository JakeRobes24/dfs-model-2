"""Test whether matching a player's prior minutes role improves component forecasts."""

import argparse
from collections import defaultdict
from datetime import date
from functools import partial
import json
from math import isfinite
from pathlib import Path
from statistics import mean

import pandas as pd

from nba_component_pool_replay import component_history_groups, component_windows
from nba_component_projection import (
    COMPONENTS,
    _peer_priors,
    _score,
    _totals,
    evaluate_contest,
    evaluate_history,
    forecast_components,
)

BANDWIDTHS = (None, 12.0, 8.0, 4.0)


def project_role_components(window, peers, minutes, strengths, *, bandwidth=None, shot_opportunities=None):
    """Weight past counting stats by their minutes distance to a pregame forecast.

    Role is a proxy based on the supplied minutes. Every stat and its
    denominator see the same weights. The weights sum to the window size so
    recency alone does not change the size of the personal sample.
    """
    if not isfinite(minutes) or not 0 <= minutes <= 60:
        raise ValueError('Invalid projected minutes')
    if not window:
        raise ValueError('An earlier player window is required')
    if bandwidth is None:
        personal = _totals(window)
    else:
        if not isfinite(bandwidth) or bandwidth <= 0:
            raise ValueError('Bandwidth must be positive')
        weights = [1 / (1 + ((row['minutes'] - minutes) / bandwidth) ** 2) for row in window]
        normalized = [weight / mean(weights) for weight in weights]
        observations = [_totals([row]) for row in window]
        personal = {
            key: sum(row[key] * weight for row, weight in zip(observations, normalized))
            for key in observations[0]
        }
    return forecast_components(personal, peers, minutes, strengths, shot_opportunities=shot_opportunities)


def _equal_date_mae(rows, bandwidth):
    by_date = defaultdict(list)
    for day, actual, forecasts in rows:
        by_date[day].append(abs(_score(actual) - _score(forecasts[bandwidth])))
    return mean(mean(errors) for errors in by_date.values())


def _summary(rows, bandwidth):
    days = sorted({day for day, _, _ in rows})
    return {
        'n': len(rows),
        'dates': len(days),
        'equal_date_fd_mae': _equal_date_mae(rows, bandwidth),
        'fd_mae': mean(abs(_score(actual) - _score(predicted[bandwidth])) for _, actual, predicted in rows),
        'component_mae': {
            key: mean(abs(actual[key] - predicted[bandwidth][key]) for _, actual, predicted in rows)
            for key in COMPONENTS
        },
        'date_fd_mae': {
            day.isoformat(): _equal_date_mae([row for row in rows if row[0] == day], bandwidth)
            for day in days
        },
    }


def evaluate_role_history(records, *, train_before, cutoff):
    """Fit all parameters before the same holdout in the component replay."""
    prior_result = evaluate_history(records, train_before=train_before, cutoff=cutoff)
    strengths = prior_result['strengths']
    groups, daily, excluded = component_history_groups(records, cutoff)
    windows = list(component_windows(groups, excluded))
    requests = defaultdict(set)
    for pid, _, _, target in windows:
        requests[target['day']].add(pid)
    priors = _peer_priors(daily, requests)
    train, test = [], []
    for pid, _, history, outcome in windows:
        day = outcome['day']
        peers = priors[day, pid]
        minutes = mean(row['minutes'] for row in history)
        forecasts = {
            bandwidth: project_role_components(history, peers, minutes, strengths, bandwidth=bandwidth)
            for bandwidth in BANDWIDTHS
        }
        if any(estimate is None for estimate in forecasts.values()):
            excluded['insufficient_opportunities'] += 1
            continue
        (train if day < train_before else test).append((day, outcome, forecasts))
    if not train or not test:
        raise ValueError('Training and holdout must both contain comparable forecasts')
    # Tie order keeps the existing forecast as the operational fallback.
    losses = [_equal_date_mae(train, bandwidth) for bandwidth in BANDWIDTHS]
    index = min(range(len(BANDWIDTHS)), key=lambda i: (round(losses[i], 12), i))
    bandwidth = BANDWIDTHS[index]
    return {
        'train_n': len(train),
        'train_equal_date_mae': dict(zip(map(str, BANDWIDTHS), losses)),
        'chosen_bandwidth': bandwidth,
        'strengths': strengths,
        'baseline': _summary(test, None),
        'selected': _summary(test, bandwidth),
        'by_bandwidth': {str(b): _summary(test, b) for b in BANDWIDTHS},
        'excluded': dict(excluded),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('history', type=Path)
    parser.add_argument('--train-before', type=date.fromisoformat, required=True)
    parser.add_argument('--cutoff', type=date.fromisoformat, required=True)
    parser.add_argument('--contest', type=Path)
    parser.add_argument('--contest-day', type=date.fromisoformat)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if bool(args.contest) != bool(args.contest_day) or (args.contest_day and args.contest_day < args.cutoff):
        parser.error('Supply an archived contest and its date on or after the history cutoff')
    history = json.loads(args.history.read_bytes())
    result = evaluate_role_history(history, train_before=args.train_before, cutoff=args.cutoff)
    if args.contest:
        contest = pd.read_csv(args.contest)
        selected = partial(project_role_components, bandwidth=result['chosen_bandwidth'])
        common = dict(day=args.contest_day, strengths=result['strengths'])
        baseline = evaluate_contest(history, contest, **common)
        role = evaluate_contest(history, contest, **common, project_window=selected)
        if [r['id'] for r in baseline['rows']] != [r['id'] for r in role['rows']]:
            raise ValueError('Contest comparisons require identical support')
        result['contest'] = {'baseline': baseline, 'selected': role}
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
