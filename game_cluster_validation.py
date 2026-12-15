"""Matched game-cluster sensitivity for archived forecasts; no policy promotion."""
from collections import defaultdict
from math import isfinite
from statistics import mean


def review_game_clusters(rows):
    """Use unique contest-scoped IDs and complete matched numerical outcomes.

    Call separately for each contest and forecast pair. Missing values are
    excluded, never imputed. Positive improvement means lower adjusted MAE.
    Removing one game is descriptive sensitivity, not a confidence interval.
    """
    seen, groups = set(), defaultdict(list)
    excluded = 0
    for r in rows:
        pid, game = r.get('id'), r.get('game')
        if not isinstance(pid, str) or not pid.strip() or pid in seen:
            raise ValueError('Unique exact player IDs required')
        if not isinstance(game, str) or not game.strip():
            raise ValueError('Game identity required')
        seen.add(pid)
        values = [r.get(k) for k in ('actual', 'baseline', 'adjusted')]
        if not all(type(v) in (int, float) and isfinite(v) for v in values):
            excluded += 1
            continue
        a, b, c = values
        groups[game].append((abs(b-a), abs(c-a)))
    all_rows = [x for g in groups.values() for x in g]
    n = len(all_rows)
    if not n:
        return dict(n=0, excluded=excluded, games=0, baseline_mae=None,
                    adjusted_mae=None, improvement=None, equal_game_improvement=None,
                    by_game={}, leave_one_game_out={}, certified=False)
    def delta(xs):
        return mean(b-c for b, c in xs)
    by_game = {k: dict(n=len(v), improvement=delta(v)) for k,v in sorted(groups.items())}
    leave_one_out = {k: delta([x for other, g in groups.items() if other != k for x in g])
                     for k in sorted(groups) if len(groups[k]) < n}
    return dict(n=n, excluded=excluded, games=len(groups),
                baseline_mae=mean(x[0] for x in all_rows),
                adjusted_mae=mean(x[1] for x in all_rows), improvement=delta(all_rows),
                equal_game_improvement=mean(x['improvement'] for x in by_game.values()),
                by_game=by_game, leave_one_game_out=leave_one_out, certified=False)
