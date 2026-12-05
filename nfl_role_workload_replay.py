"""Walk-forward NFL carry and target projections with persistent snap-share changes."""

import argparse
from pathlib import Path
import json

from nfl_joint_workload_efficiency import FIELDS, LIMIT, POS, fit_volume, load, mae, make_pairs, volume

STRENGTHS = (0.0, 0.25, 0.5, 0.75, 1.0)
MINIMUM_CHANGED_TRAINING = 20


def shift_workload(rows, incumbent, strength):
    """Transfer only persistent prior snap-share changes to future opportunity.

    Use team-relative snap share to avoid assigning team pace twice. The
    incumbent already incorporates player opportunity share, so its recent
    share weight is refit with this modifier rather than added unchanged.
    """
    adjustment = ((rows.snap2 / rows.snap4) - 1).where(rows.persistent_snap_shift, 0.0)
    return incumbent * (1 + strength * adjustment)


def fit_role_model(train, weights):
    """Select recency and snap strengths jointly on the earlier season."""
    if int(train.persistent_snap_shift.sum()) < MINIMUM_CHANGED_TRAINING:
        return (*weights, 0.0)
    _, opponent = weights
    candidates = [
        (recent, opponent, strength)
        for strength in STRENGTHS for recent in STRENGTHS
    ]
    return min(candidates, key=lambda values: (
        round(mae(train.actual, shift_workload(train, volume(train, *values[:2]), values[2])), 12),
        values[2],
        abs(values[0] - weights[0]),
        values[0],
    ))


def _score(rows):
    if rows.empty:
        return {'n': 0}
    return {
        'n': len(rows),
        'games': int(rows.game.nunique()),
        'shift_rows': int(rows.persistent_snap_shift.sum()),
        **{label: mae(rows.actual, rows[label]) for label in ('baseline', 'incumbent', 'position_only', 'role')},
    }


def evaluate(rows, *, train_year, test_year):
    if train_year >= test_year:
        raise ValueError('Training season must precede the test season')
    result = {}
    for metric in FIELDS:
        metric_rows = rows[rows.metric == metric]
        train = metric_rows[metric_rows.season == train_year]
        test = metric_rows[metric_rows.season == test_year].copy()
        if train.empty or test.empty:
            raise ValueError(f'Missing comparable training or test rows for {metric}')
        weights = fit_volume(train)
        test['incumbent'] = volume(test, *weights)
        test['role'] = test['incumbent']
        test['position_only'] = test['incumbent']
        parameters = {}
        for position in POS:
            train_role = train[train.position == position]
            test_role = test[test.position == position]
            selected = fit_role_model(train_role, weights)
            position_weights = (
                min(STRENGTHS, key=lambda share: (
                    round(mae(train_role.actual, volume(train_role, share, weights[1])), 12),
                    abs(share - weights[0]),
                )),
                weights[1],
            ) if not train_role.empty else weights
            test.loc[test_role.index, 'position_only'] = volume(test_role, *position_weights)
            parameters[position] = {
                'train_n': len(train_role),
                'changed_train_n': int(train_role.persistent_snap_shift.sum()),
                'recent_share': selected[0], 'opponent': selected[1], 'snap_strength': selected[2],
                'position_only_recent_share': position_weights[0],
            }
            test.loc[test_role.index, 'role'] = shift_workload(
                test_role, volume(test_role, *selected[:2]), selected[2]
            )
        result[metric] = {
            'train_n': len(train),
            'incumbent_weights': weights,
            'parameters': parameters,
            'holdout': _score(test),
            'persistent_shift_holdout': _score(test[test.persistent_snap_shift]),
            'by_position': {pos: _score(group) for pos, group in test.groupby('position')},
            'by_week': {str(week): _score(group) for week, group in test.groupby('week')},
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--train-year', type=int, required=True)
    parser.add_argument('--test-year', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    limits = {year: LIMIT.get(year, 18) for year in (args.train_year, args.test_year)}
    manifest, teams, totals, observations, coverage = load(args.archive, limits=limits)
    rows, excluded = make_pairs(teams, totals, observations, 0, include_snap_history=True)
    result = {
        'coverage': coverage, 'excluded': excluded, 'input_hashes': {k: v['sha256'] for k, v in manifest.items()},
        'train_year': args.train_year, 'test_year': args.test_year,
        'analysis': evaluate(rows, train_year=args.train_year, test_year=args.test_year),
    }
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
