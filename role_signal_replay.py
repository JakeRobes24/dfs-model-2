"""Shadow tests for observed NBA starter changes and NFL receiving TD probability."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from math import isfinite
from pathlib import Path
from statistics import mean

import numpy as np
import pandas as pd

from nfl_coherent_receiving import RECEIVING, _receiving_inputs
from nfl_joint_workload_efficiency import K, LIMIT, build, fit_volume, rate, volume
from slate_import import game_code, player_key, team_code

ROLE_WEIGHTS = (0., .25, .5, .75, 1.)
TD_MULTIPLIERS = (.7, .85, 1., 1.15, 1.3)


def role_minutes(history, started):
    """Project about a verified role switch with evidence from both roles."""
    if (type(started) is not bool or len(history) != 8
            or any(type(r.get('started')) is not bool for r in history)
            or not all(isfinite(r['minutes']) and 0 < r['minutes'] <= 60 for r in history)):
        return None
    days = [r['game_date'][:10] for r in history]
    if days != sorted(set(days)) or history[-1]['started'] == started:
        return None
    same = [r['minutes'] for r in history if r['started'] == started]
    if not 2 <= len(same) <= 6:
        return None
    baseline = mean(r['minutes'] for r in history)
    return baseline, min(48., mean(same))


def _groups(records):
    groups = defaultdict(list)
    for row in records:
        groups[team_code(row['team']), row['nba_id']].append(row)
    return {key: sorted(rows, key=lambda r: r['game_date']) for key, rows in groups.items()}


def _mean_error(rows, key):
    if not rows:
        return {'n': 0}
    return {'n': len(rows), 'mae': mean(abs(r[key] - r['actual']) for r in rows),
            'bias': mean(r[key] - r['actual'] for r in rows)}


def nba_backtest(records, train_before):
    observed = []
    for history in _groups(records).values():
        counts = Counter(r['game_date'][:10] for r in history)
        for i in range(8, len(history)):
            target = history[i]
            day = target['game_date'][:10]
            prior = history[i-8:i]
            if (counts[day] != 1 or prior[-1]['game_date'][:10] >= day
                    or not isfinite(target['minutes']) or not 0 < target['minutes'] <= 60):
                continue
            forecast = role_minutes(prior, target.get('started'))
            if forecast is None:
                continue
            baseline, role = forecast
            observed.append({'day': day, 'actual': target['minutes'],
                             **{w: baseline + w * (role - baseline) for w in ROLE_WEIGHTS}})
    train = [r for r in observed if r['day'] < train_before]
    holdout = [r for r in observed if r['day'] >= train_before]
    if not train or not holdout:
        raise ValueError('Both NBA date blocks must have role-switch history')
    weight = min(ROLE_WEIGHTS, key=lambda w: _mean_error(train, w)['mae'])
    return {'train_before': train_before, 'train_n': len(train), 'weight': weight,
            'dates': len({r['day'] for r in holdout}),
            'holdout': {str(w): _mean_error(holdout, w) for w in ROLE_WEIGHTS}}


def nba_contest(records, forecast, actuals, *, day, weight):
    # False flags are usable as bench evidence only on complete five-starter teams.
    roles = forecast[forecast.confirmed_start.eq(True)].groupby(['team', 'game']).id.size()
    if forecast.id.duplicated().any() or actuals.id.duplicated().any():
        raise ValueError('Unique archived contest IDs required')
    if max(r['game_date'][:10] for r in records) >= day:
        raise ValueError('Role observations must all precede the contest')
    history = _groups(records)
    names = defaultdict(set)
    for (club, pid), rows in history.items():
        for r in rows:
            names[club, player_key(r['player'])].add(pid)
    values = forecast.merge(actuals[['id', 'team', 'game', 'actual_minutes', 'outcome_status', 'in_min']],
                            on='id', suffixes=('', '_outcome'), validate='one_to_one')
    if any(team_code(r.team) != team_code(r.team_outcome) or game_code(r.game) != game_code(r.game_outcome)
           or not np.isclose(r.in_min, r.in_min_outcome, rtol=0, atol=.00001, equal_nan=True)
           for r in values.itertuples()):
        raise ValueError('Outcome archive identity or forecast disagreement')
    estimates, excluded = [], Counter()
    for row in values.itertuples():
        if roles.get((row.team, row.game), 0) != 5 or not isinstance(row.confirmed_start, bool):
            excluded['unknown_pregame_role'] += 1
            continue
        club = team_code(row.team)
        ids = names[club, player_key(row.player)]
        if len(ids) != 1:
            excluded['unresolved_identity'] += 1
            continue
        scenario = role_minutes(history[club, next(iter(ids))][-8:], row.confirmed_start)
        if scenario is None:
            excluded['unsupported_role_switch'] += 1
            continue
        baseline, adjusted = scenario
        role = baseline + weight * (adjusted - baseline)
        if row.outcome_status != 'played_box' or not isfinite(row.actual_minutes) or not isfinite(row.in_min):
            excluded['unverified_played_outcome'] += 1
            continue
        estimates.append({'actual': row.actual_minutes, 'reviewed': row.in_min, 'daily': row.daily_min,
                          'history': baseline, 'role': role, 'half_review_and_role': (row.in_min + role) / 2})
    return {'matched_ids': len(values), 'teams_with_confirmed_five': int(roles.eq(5).sum()),
            'excluded': dict(excluded),
            'methods': {k: _mean_error(estimates, k) for k in ('daily', 'reviewed', 'history', 'role', 'half_review_and_role')}}


def td_probability(expected_count, multiplier=1.):
    """Poisson TD probability with a separately fitted rate multiplier."""
    return -np.expm1(-multiplier * expected_count)


def _probability_errors(td_actual, expected_count, multiplier):
    predicted = td_probability(expected_count, multiplier)
    event = td_actual.gt(0)
    if event.empty:
        return {'n': 0}
    return {'n': len(event), 'brier': float(np.square(predicted-event).mean()),
            'mean_probability': float(predicted.mean()), 'observed_event_rate': float(event.mean())}


def nfl_td_replay(rows, *, train_year, test_year):
    """Freeze count fit in weeks 5–12, calibrate in 13–18, test a later season."""
    if train_year >= test_year:
        raise ValueError('Training season must precede holdout')
    receiving = _receiving_inputs(rows[rows.metric == 'targets'])
    train = receiving[(receiving.season == train_year) & (receiving.week <= 12)]
    calibration = receiving[(receiving.season == train_year) & (receiving.week > 12)]
    test = receiving[receiving.season == test_year]
    if min(len(train), len(calibration), len(test)) < 100:
        raise ValueError('Insufficient train, calibration or holdout support')
    inputs = fit_volume(train)
    actual = 'receiving_tds_actual'
    train_targets = volume(train, *inputs)
    strength = min(K, key=lambda k: (_probability_errors(
        train[actual], train_targets * rate(train, 'receiving_tds', k), 1.)['brier'], k))
    expected = volume(calibration, *inputs) * rate(calibration, 'receiving_tds', strength)
    multiplier = min(TD_MULTIPLIERS, key=lambda m: (
        _probability_errors(calibration[actual], expected, m)['brier'], abs(m - 1)))
    def grade(frame):
        count = volume(frame, *inputs) * rate(frame, 'receiving_tds', strength)
        return {k: _probability_errors(frame[actual], count, m) for k, m in
                (('poisson', 1.), ('calibrated', multiplier))}
    uncalibrated = td_probability(volume(test, *inputs) * rate(test, 'receiving_tds', strength))
    bands = {
        'under_10_percent': test[uncalibrated < .10],
        '10_to_under_25_percent': test[(uncalibrated >= .10) & (uncalibrated < .25)],
        'at_least_25_percent': test[uncalibrated >= .25],
    }
    return {'seasons': [train_year, test_year], 'train_n': len(train), 'calibration_n': len(calibration),
            'strength': strength, 'team_volume_weights': inputs, 'multiplier': multiplier,
            'holdout': grade(test), 'by_probability_band': {p: grade(f) for p, f in bands.items()},
            'by_position': {p: grade(f) for p, f in test.groupby('position')}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('nba', 'forecast', 'actuals', 'nfl-old', 'nfl-recent', 'output'):
        parser.add_argument('--' + field, type=Path, required=True)
    args = parser.parse_args()
    records = json.loads(args.nba.read_bytes())
    nba = nba_backtest(records, '2026-11-18')
    nba['contest'] = nba_contest(records, pd.read_csv(args.forecast), pd.read_csv(args.actuals),
                                day='2026-11-27', weight=nba['weight'])
    nfl = []
    for archive, train, test in ((args.nfl_old, 2023, 2024), (args.nfl_recent, 2025, 2026)):
        rows, _, hashes = build(archive, limits={y: LIMIT.get(y, 18) for y in (train, test)})
        nfl.append({'input_sha256': hashes, **nfl_td_replay(rows, train_year=train, test_year=test)})
    hashes = {k: hashlib.sha256(getattr(args, k).read_bytes()).hexdigest() for k in ('nba', 'forecast', 'actuals')}
    args.output.write_text(json.dumps({'nba_input_sha256': hashes, 'nba': nba, 'nfl': nfl},
                                      indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
