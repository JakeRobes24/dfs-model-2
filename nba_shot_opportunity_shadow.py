"""Replay NBA production with the original DAILY shot opportunity forecast."""

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from nba_component_projection import evaluate_contest
from slate_import import game_code, reconcile_exports, team_code


def verified_shot_forecasts(contest_review, original):
    """Preserve only exact contest ID, team, matchup and baseline-value joins."""
    if original.fanduel_id.isna().any() or not original.fanduel_id.is_unique:
        raise ValueError('Original NBA contest player IDs must be unique')
    if contest_review.id.isna().any() or not contest_review.id.is_unique:
        raise ValueError('Archived NBA contest player IDs must be unique')
    review = contest_review.copy()
    review['team'] = review.team.map(team_code)
    review['game'] = review.game.map(game_code)
    fields = {
        'fanduel_id': 'id', 'projected_minutes': 'original_minutes',
        'projected_fd_points': 'original_fd', 'daily_box_fieldGoalsAttempted': 'fga',
        'daily_box_freeThrowsAttempted': 'fta',
    }
    projected = original[[*fields, 'team', 'game', 'identity_match']].rename(columns=fields)
    rows = review.merge(projected, on=['id', 'team', 'game'], validate='one_to_one')
    matches = (
        rows.identity_match.isin(['exact', 'known_alias'])
        & np.isclose(rows.minutes, rows.original_minutes, atol=.005, rtol=0)
        & np.isclose(rows.daily_fd, rows.original_fd, atol=.005, rtol=0)
        & rows.original_minutes.gt(0)
        & rows.review_minutes.between(0, 60, inclusive='right')
        & rows.fga.ge(0) & rows.fta.ge(0)
        & np.isfinite(rows[['fga', 'fta']]).all(axis=1)
    )
    rows = rows.loc[matches].copy()
    adjusted_shots = (rows.fga + .44 * rows.fta) * rows.review_minutes / rows.original_minutes
    anchors = dict(zip(rows.id, adjusted_shots))
    return anchors, {'archived_rows': len(review), 'verified_original_shot_rows': len(anchors)}


def evaluate_shot_anchor(history, review, projected, *, day, strengths):
    anchors, coverage = verified_shot_forecasts(review, projected)
    common_review = review[review.id.isin(anchors)]
    methods = {
        label: evaluate_contest(history, common_review, day=day, strengths=strengths,
                                shot_anchors=anchors, shot_anchor_weight=weight)
        for label, weight in (('history_only', 0.), ('half_daily_shot_rate', .5), ('daily_shot_rate', 1.))
    }
    baseline_ids = [r['id'] for r in methods['history_only']['rows']]
    if not baseline_ids or any([r['id'] for r in k['rows']] != baseline_ids for k in methods.values()):
        raise ValueError('Shot opportunity comparison requires identical supported players')
    return {'coverage': coverage, 'methods': methods}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('history', 'review', 'contest', 'daily', 'policy', 'output'):
        parser.add_argument('--' + field, type=Path, required=True)
    parser.add_argument('--day', type=date.fromisoformat, required=True)
    args = parser.parse_args()
    originals = {k: getattr(args, k).read_bytes() for k in ('history', 'review', 'contest', 'daily', 'policy')}
    projected, contest_id, _ = reconcile_exports(originals['contest'], originals['daily'])
    archive = pd.read_csv(args.review)
    if not archive.id.astype(str).str.startswith(contest_id + '-').all():
        raise ValueError('Archived rows refer to a different contest')
    out = evaluate_shot_anchor(
        json.loads(originals['history']), archive, projected, day=args.day,
        strengths=json.loads(originals['policy'])['strengths'],
    )
    hashes = {key: hashlib.sha256(raw).hexdigest() for key, raw in originals.items()}
    args.output.write_text(json.dumps({'contest_id': contest_id, 'sha256': hashes, **out}, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
