"""Six-component NBA shadow forecast and chronological replay."""

import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from math import isfinite
from pathlib import Path
from statistics import mean

import pandas as pd

from nba_component_pool_replay import (
    component_history_groups,
    component_pool_forecast,
    component_windows,
    totals as pooled_totals,
)
from opportunity_evidence import FD_WEIGHTS
from slate_import import game_code, player_key, team_code

COMPONENTS = tuple(FD_WEIGHTS)
STRENGTHS = (0, 25, 50, 100, 200)


def _totals(rows):
    return {
        'minutes': sum(r['minutes'] for r in rows),
        'shot_opportunities': sum(r['fieldGoalsAttempted'] + .44 * r['freeThrowsAttempted'] for r in rows),
        **{key: sum(r[key] for r in rows) for key in COMPONENTS},
    }


def _score(stats):
    return sum(stats[key] * weight for key, weight in FD_WEIGHTS.items())


def forecast_components(personal, peers, minutes, strengths, *, shot_opportunities=None):
    """Project counting stats from earlier aggregates and a pregame minutes forecast.

    Points use estimated shot and free throw volume, while the other
    components use their own per-minute rates. A separately sourced pregame
    shot-volume forecast can replace the historical shot-volume estimate.
    """
    if not isfinite(minutes) or not 0 <= minutes <= 60:
        raise ValueError('Invalid projected minutes')
    if min(personal['minutes'], peers['minutes'], personal['shot_opportunities'],
           peers['shot_opportunities']) <= 0:
        return None
    if shot_opportunities is None:
        shot_opportunities = minutes * personal['shot_opportunities'] / personal['minutes']
    if not isfinite(shot_opportunities) or shot_opportunities < 0 or (minutes == 0 and shot_opportunities):
        raise ValueError('Invalid projected shot opportunities')
    estimates = {}
    for key in COMPONENTS:
        denominator, volume = ('shot_opportunities', shot_opportunities) if key == 'points' else ('minutes', minutes)
        strength = strengths[key]
        estimates[key] = volume * (
            personal[key] + strength * peers[key] / peers[denominator]
        ) / (personal[denominator] + strength)
    return estimates


def _peer_priors(daily, requests):
    """Snapshot prior-day totals and omit the focal player across all teams."""
    cumulative = _totals([])
    individual = defaultdict(lambda: _totals([]))
    priors = {}
    for day in sorted(daily.keys() | requests.keys()):
        for pid in requests.get(day, ()):
            priors[day, pid] = {key: value - individual[pid][key] for key, value in cumulative.items()}
        for row in daily.get(day, ()):
            stats = _totals([row])
            own = individual[str(row['nba_id'])]
            for key, value in stats.items():
                cumulative[key] += value
                own[key] += value
    return priors


def _training_strengths(rows):
    if not rows:
        raise ValueError('No eligible training windows')
    return {
        key: min(
            STRENGTHS,
            key=lambda strength: (
                mean(abs(choices[strength][key] - actual[key]) for choices, actual in rows),
                strength,
            ),
        )
        for key in COMPONENTS
    }


def _metrics(rows, columns, *, actual):
    return {
        key: {
            'mae': mean(abs(row[key] - row[actual]) for row in rows),
            'bias': mean(row[key] - row[actual] for row in rows),
        }
        for key in columns
    }


def evaluate_history(records, *, train_before, cutoff):
    if train_before >= cutoff:
        raise ValueError('Training must end before the exclusive holdout cutoff')
    groups, daily, rejected = component_history_groups(records, cutoff)
    windows = list(component_windows(groups, rejected))
    requests = defaultdict(set)
    for pid, _, _, target in windows:
        requests[target['day']].add(pid)
    priors = _peer_priors(daily, requests)
    pooled_by_day = {}
    cumulative = pooled_totals([])
    for day, observations in sorted(daily.items()):
        pooled_by_day[day] = cumulative.copy()
        for key, value in pooled_totals(observations).items():
            cumulative[key] += value
    training, holdout = [], []
    for pid, _, prior, target in windows:
        day = target['day']
        personal, peers = _totals(prior), priors[day, pid]
        minutes = personal['minutes'] / 4
        forecasts = {
            strength: forecast_components(personal, peers, minutes, dict.fromkeys(COMPONENTS, strength))
            for strength in STRENGTHS
        }
        incumbent = component_pool_forecast(prior, pooled_by_day[day])
        if forecasts[0] is None or incumbent is None:
            rejected['insufficient_opportunities'] += 1
            continue
        if day < train_before:
            training.append((forecasts, target))
        else:
            holdout.append((forecasts, target, incumbent[1]))
    strengths = _training_strengths(training)
    if not holdout:
        raise ValueError('No eligible held-out windows')
    scored, components = [], defaultdict(list)
    for forecasts, actual, pooled in holdout:
        predicted = {key: forecasts[strength][key] for key, strength in strengths.items()}
        conditional_pool = {**pooled, 'reb': forecasts[0]['reboundsTotal'] * FD_WEIGHTS['reboundsTotal']}
        scored.append({
            'date': actual['day'],
            'actual': _score(actual),
            'four_game': _score(forecasts[0]),
            'prior_pool': sum(conditional_pool.values()),
            'separate': _score(predicted),
        })
        for key in COMPONENTS:
            components[key].append({'actual': actual[key], 'four_game': forecasts[0][key], 'separate': predicted[key]})
    by_date = defaultdict(list)
    for row in scored:
        by_date[row['date'].isoformat()].append(row)
    methods = ('four_game', 'prior_pool', 'separate')
    daily_errors = {day: _metrics(rows, methods, actual='actual') for day, rows in sorted(by_date.items())}
    date_wins = {
        method: sum(errors['separate']['mae'] < errors[method]['mae'] for errors in daily_errors.values())
        for method in ('four_game', 'prior_pool')
    }
    return {
        'training_rows': len(training), 'holdout_rows': len(scored),
        'strengths': strengths, 'dates': len(by_date), 'rejected': dict(rejected),
        'fd_errors': _metrics(scored, methods, actual='actual'),
        'equal_date_mae': {method: mean(e[method]['mae'] for e in daily_errors.values()) for method in methods},
        'date_wins': date_wins, 'by_date': daily_errors,
        'components': {key: _metrics(rows, ('four_game', 'separate'), actual='actual') for key, rows in components.items()},
    }


def evaluate_contest(records, contest, *, day, strengths, project_window=None, shot_anchors=None, shot_anchor_weight=0.0):
    """Apply the frozen model to reviewed minutes on matched archived contest rows."""
    if not 0 <= shot_anchor_weight <= 1 or (shot_anchor_weight and (shot_anchors is None or project_window is not None)):
        raise ValueError('Shot anchoring requires verified shot forecasts and the standard component model')
    groups, daily, _ = component_history_groups(records, day)
    names = defaultdict(set)
    for (pid, team), rows in groups.items():
        for row in rows:
            names[player_key(row['player']), team_code(team)].add((pid, team))
    # The older history has no player rows from the contest date.
    requests = {day: {pid for pid, _ in groups}}
    priors = _peer_priors(daily, requests)
    if contest.id.isna().any() or not contest.id.is_unique:
        raise ValueError('Unique archived FanDuel IDs required')
    results, excluded = [], Counter()
    for row in contest.to_dict('records'):
        values = [row[key] for key in ('review_minutes', 'daily_fd', 'mid1530', 'actual_component_fd')]
        if not all(isinstance(value, (float, int)) and isfinite(value) for value in values):
            excluded['missing_forecast_or_outcome'] += 1
            continue
        team, game = team_code(row['team']), game_code(row['game'])
        identities = names[player_key(row['name']), team]
        if len(identities) != 1 or team not in game.split('@'):
            excluded['unresolved_history_identity'] += 1
            continue
        pid, archive_team = next(iter(identities))
        history = groups[pid, archive_team]
        prior = history[-4:]
        dates = Counter(r['day'] for r in history)
        if (len(prior) != 4 or day - prior[0]['day'] > timedelta(days=30)
                or any(dates[r['day']] != 1 or not r['complete'] for r in prior)):
            excluded['insufficient_history'] += 1
            continue
        peers = priors[day, pid]
        if project_window is None:
            personal = _totals(prior)
            minutes = row['review_minutes']
            opportunity = None
            if shot_anchor_weight:
                anchor = shot_anchors.get(row['id'])
                if anchor is None or not isfinite(anchor) or anchor < 0:
                    excluded['missing_shot_anchor'] += 1
                    continue
                historical = minutes * personal['shot_opportunities'] / personal['minutes']
                opportunity = (1 - shot_anchor_weight) * historical + shot_anchor_weight * anchor
            prediction = forecast_components(personal, peers, minutes, strengths, shot_opportunities=opportunity)
        else:
            prediction = project_window(prior, peers, row['review_minutes'], strengths)
        if prediction is None:
            excluded['insufficient_opportunities'] += 1
            continue
        challenger = _score(prediction)
        results.append({
            'id': row['id'], 'game': game, 'injury': row['in_game_injury'],
            'history_end': prior[-1]['day'].isoformat(),
            'actual': row['actual_component_fd'], 'daily': row['daily_fd'],
            'reviewed': row['mid1530'], 'separate': challenger,
            'reviewed_80_separate_20': .80 * row['mid1530'] + .20 * challenger,
        })
    methods = ('daily', 'reviewed', 'separate', 'reviewed_80_separate_20')

    def summarize(rows):
        return {
            'n': len(rows), 'games': len({row['game'] for row in rows}),
            'fd_errors': _metrics(rows, methods, actual='actual') if rows else {},
        }

    return {
        'all': summarize(results),
        'without_in_game_injury': summarize([row for row in results if not row['injury']]),
        'excluded': dict(excluded),
        'rows': results,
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
    if bool(args.contest) != bool(args.contest_day):
        parser.error('Supply both --contest and --contest-day')
    if not args.train_before < args.cutoff or (args.contest_day and args.contest_day < args.cutoff):
        parser.error('Require training before holdout and contest on or after the exclusive history cutoff')
    records = json.loads(args.history.read_bytes())
    results = evaluate_history(records, train_before=args.train_before, cutoff=args.cutoff)
    if args.contest:
        results['contest'] = evaluate_contest(
            records, pd.read_csv(args.contest), day=args.contest_day, strengths=results['strengths'],
        )
    args.output.write_text(json.dumps(results, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
