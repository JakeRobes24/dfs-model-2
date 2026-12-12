"""NFL receiving conversion challenger evaluated at a shared target forecast."""

import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np
import pandas as pd

from nfl_joint_workload_efficiency import FIELDS, K, LIMIT, POS, WEIGHTS, build, fit_efficiency, fit_volume, load, mae, rate, volume

RECEIVING = FIELDS['targets']


def _blend(count, observed_rate, peer_rate, strength):
    # An explicit zero-history row uses the peer rate when modeling conversion.
    # Its target projection remains zero under the existing workload policy.
    denominator = count + strength
    return (count * observed_rate + strength * peer_rate).div(
        denominator.where(denominator > 0)
    ).fillna(peer_rate)


def _receiving_inputs(rows):
    catches = rows['receptions_prior']
    peer_catches = rows['receptions_pool']
    eligible = (
        catches.between(0, 1) & peer_catches.gt(0) & peer_catches.le(1)
        & rows['receiving_tds_prior'].between(0, catches)
        & rows['receiving_tds_pool'].between(0, peer_catches)
        & ((catches > 0) | (rows['receiving_yards_prior'] == 0))
    )
    return rows.loc[eligible].copy()


def coherent_receiving(rows, targets, strengths):
    """Factor receiving production into targets, catches, and events per catch."""
    historical_catches = rows.prior_n * rows.receptions_prior
    catch_rate = _blend(rows.prior_n, rows.receptions_prior, rows.receptions_pool, strengths['receptions'])
    catches = targets * catch_rate
    predictions = {'receptions': catches}
    for key in ('receiving_yards', 'receiving_tds'):
        personal_rate = rows[key + '_prior'].div(rows.receptions_prior.where(rows.receptions_prior > 0)).fillna(0)
        peer_rate = rows[key + '_pool'] / rows.receptions_pool
        predictions[key] = catches * _blend(historical_catches, personal_rate, peer_rate, strengths[key])
    return pd.DataFrame(predictions, index=rows.index)


def _td_brier(count, rate_mean):
    # Poisson zero-count probability is an explicit approximation.
    probability = -np.expm1(-rate_mean)
    return float(np.square(probability - count.gt(0)).mean())


def _fit_coherent(train, targets):
    strengths = dict.fromkeys(RECEIVING, 0)
    for field in ('receptions', 'receiving_yards', 'receiving_tds'):
        actual = train[field + '_actual']

        def objective(strength):
            projected = coherent_receiving(train, targets, {**strengths, field: strength})[field]
            error = _td_brier(actual, projected) if field == 'receiving_tds' else mae(actual, projected)
            return round(error, 12), strength

        strengths[field] = min(K, key=objective)
    return strengths


def _summary(rows, methods=('trailing_four', 'incumbent', 'td_calibrated', 'coherent')):
    result = {
        'n': len(rows), 'players': int(rows.id.nunique()), 'games': int(rows.game.nunique()),
        'week_count': int(rows.week.nunique()),
    }
    if rows.empty:
        return result
    for method in methods:
        result[method] = {
            'subtotal_mae': mae(rows.actual_points, rows[method + '_points']),
            'subtotal_bias': float((rows[method + '_points'] - rows.actual_points).mean()),
            **{key + '_mae': mae(rows[key + '_actual'], rows[method + '_' + key]) for key in RECEIVING},
            'receiving_td_brier': _td_brier(rows.receiving_tds_actual, rows[method + '_receiving_tds']),
        }
    return result


def _score_forecasts(rows, targets, incumbent, td_strength, strengths):
    coherent = coherent_receiving(rows, targets, strengths)
    for field in RECEIVING:
        calibrated = td_strength if field == 'receiving_tds' else incumbent[field]
        rows['incumbent_' + field] = targets * rate(rows, field, incumbent[field])
        rows['td_calibrated_' + field] = targets * rate(rows, field, calibrated)
        rows['coherent_' + field] = coherent[field]


def _score_points(rows, methods):
    for method in ('actual', *methods):
        columns = {key: key + '_actual' if method == 'actual' else method + '_' + key for key in RECEIVING}
        rows[method + '_points'] = sum(WEIGHTS[key] * rows[col] for key, col in columns.items())


def evaluate(rows, *, train_year, test_year):
    if train_year >= test_year:
        raise ValueError('Training season must precede the test season')
    available = rows[(rows.metric == 'targets') & rows.season.isin((train_year, test_year))]
    valid = _receiving_inputs(available)
    train = valid[valid.season == train_year]
    holdout = valid[valid.season == test_year].copy()
    if train.empty or holdout.empty:
        raise ValueError('Both seasons need matched receiving observations')

    volume_weights = fit_volume(train)
    incumbent_strengths = fit_efficiency(train, RECEIVING)
    training_targets = volume(train, *volume_weights)
    tds = 'receiving_tds'
    td_strength = min(K, key=lambda k: (_td_brier(train[tds + '_actual'], training_targets * rate(train, tds, k)), k))
    coherent_strengths = _fit_coherent(train, training_targets)
    targets = volume(holdout, *volume_weights)
    _score_forecasts(holdout, targets, incumbent_strengths, td_strength, coherent_strengths)
    for field in RECEIVING:
        holdout['trailing_four_' + field] = holdout.baseline * rate(holdout, field, 0)
    _score_points(holdout, ('trailing_four', 'incumbent', 'td_calibrated', 'coherent'))

    by_week = {str(week): _summary(group) for week, group in holdout.groupby('week')}
    return {
        'train_year': train_year, 'test_year': test_year, 'train_rows': len(train),
        'incoherent_input_exclusions': len(available) - len(valid),
        'fit_volume': list(volume_weights), 'incumbent_strengths': incumbent_strengths,
        'coherent_strengths': coherent_strengths, 'direct_td_brier_strength': td_strength,
        'holdout': _summary(holdout),
        'coherent_week_wins_vs_incumbent': sum(
            week['coherent']['subtotal_mae'] < week['incumbent']['subtotal_mae'] for week in by_week.values()
        ),
        'by_week': by_week, 'by_position': {pos: _summary(group) for pos, group in holdout.groupby('position')},
        'positive_prior_targets': _summary(holdout[holdout.prior_n > 0]),
    }


def _valid_past(row, position):
    return (row is not None and row.position == position and row.offense_snaps > 0
            and np.isfinite([row.targets, row.receptions, row.receiving_yards, row.receiving_tds]).all()
            and 0 <= row.receiving_tds <= row.receptions <= row.targets <= row.offense_snaps
            and (row.receptions > 0 or row.receiving_yards == 0))


def _contest_history(contest, teams, observations, *, season, week, identity_label='week12_roster_exact'):
    earlier = {}
    by_player = {}
    for (_, _, pid), row in observations.items():
        if row.season == season and row.week < week and _valid_past(row, row.position):
            for table, key in ((earlier, row.position), (by_player, (row.position, pid))):
                total = table.setdefault(key, Counter())
                for field in ('targets', *RECEIVING):
                    total[field] += getattr(row, field)
    covered, excluded = [], Counter()
    for row in contest.to_dict('records'):
        team, pid, position = row['team'], row['gsis_id'], row['pos']
        if position not in POS:
            excluded['unsupported_position'] += 1
            continue
        if row['identity_match'] != identity_label or not isinstance(pid, str):
            excluded['unverified_player_identity'] += 1
            continue
        if not row['daily_exact_total_match']:
            excluded['unverified_daily_match'] += 1
            continue
        weeks = sorted(w for y, t, w in teams if y == season and t == team and w < week)[-4:]
        history = [observations.get((teams[season, team, w][0], team, pid)) for w in weeks]
        if len(history) != 4 or not all(_valid_past(r, position) for r in history):
            excluded['insufficient_player_history'] += 1
            continue
        own, cohort = by_player[position, pid], earlier[position]
        peer_targets = cohort['targets'] - own['targets']
        if peer_targets <= 0:
            excluded['insufficient_peer_history'] += 1
            continue
        prior_targets = sum(r.targets for r in history)
        row.update({'id': row['id'], 'position': position, 'week': week, 'prior_n': prior_targets})
        for field in RECEIVING:
            total = sum(getattr(r, field) for r in history)
            row[field + '_prior'] = total / prior_targets if prior_targets else 0
            row[field + '_pool'] = (cohort[field] - own[field]) / peer_targets
        covered.append(row)
    return pd.DataFrame(covered), excluded


def evaluate_archived_contest(archive, contest, policy, *, limits):
    """Use original Week 12 DAILY targets with pre-Week 12 rates and agreed outcomes."""
    season, week = 2026, 12
    if policy['test_year'] != season or limits[season] >= week:
        raise ValueError('Contest needs a policy tested before the 2026 Week 12 slate')
    # The original archive labels Jacksonville JAC while nflverse uses JAX.
    contest = contest.copy()
    contest['team'] = contest.team.replace({'JAC': 'JAX'})
    contest['game'] = contest.game.str.replace('JAC', 'JAX', regex=False)
    schedule = pd.read_csv(archive / 'schedule.csv')
    games = schedule[(schedule.season == season) & (schedule.week == week) & (schedule.game_type == 'REG')]
    scheduled = {f'{r.away_team}@{r.home_team}': {r.away_team, r.home_team} for r in games.itertuples()}
    if (contest.id.isna().any() or not contest.id.is_unique
            or any(row.team not in scheduled.get(row.game, ()) for row in contest.itertuples())):
        raise ValueError('Contest IDs and team/game schedule must reconcile')
    _, teams, _, observations, _ = load(archive, limits=limits)
    rows, excluded = _contest_history(contest, teams, observations, season=season, week=week)
    if rows.empty:
        raise ValueError('No archived contest rows have the required prior support')
    daily_columns = {'receiving_yards': 'daily_receivingYards', 'receiving_tds': 'daily_receivingTouchdowns',
                     'receptions': 'daily_receptions'}
    actual_columns = {'receiving_yards': 'rec_yards', 'receiving_tds': 'rec_td', 'receptions': 'receptions'}
    numeric = ['daily_targets', 'targets', *daily_columns.values(), *actual_columns.values()]
    valid = (~rows.conflict & np.isfinite(rows[numeric]).all(axis=1) & rows.daily_targets.ge(0)
             & rows.rec_td.between(0, rows.receptions) & rows.receptions.between(0, rows.targets))
    excluded['incomplete_or_disputed_components'] += int((~valid).sum())
    rows = _receiving_inputs(rows.loc[valid])
    for field in RECEIVING:
        rows[field + '_actual'] = rows[actual_columns[field]]
        rows['daily_' + field] = rows[daily_columns[field]]
    _score_forecasts(rows, rows.daily_targets, policy['incumbent_strengths'],
                     policy['direct_td_brier_strength'], policy['coherent_strengths'])
    methods = ('daily', 'incumbent', 'td_calibrated', 'coherent')
    _score_points(rows, methods)
    return {'all': _summary(rows, methods), 'excluded': dict(excluded),
            'by_position': {pos: _summary(data, methods) for pos, data in rows.groupby('position')}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--train-year', type=int, required=True)
    parser.add_argument('--test-year', type=int, required=True)
    parser.add_argument('--test-through-week', type=int, choices=range(5, 19))
    parser.add_argument('--week12-contest', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.test_year <= args.train_year:
        parser.error('Training season must precede test season')
    limits = {
        args.train_year: LIMIT.get(args.train_year, 18),
        args.test_year: args.test_through_week or LIMIT.get(args.test_year, 18),
    }
    rows, coverage, hashes = build(args.archive, limits=limits)
    result = {'coverage': coverage, 'input_hashes': hashes, **evaluate(
        rows, train_year=args.train_year, test_year=args.test_year,
    )}
    if args.week12_contest:
        result['week12_contest'] = evaluate_archived_contest(
            args.archive, pd.read_csv(args.week12_contest), result, limits=limits,
        )
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
