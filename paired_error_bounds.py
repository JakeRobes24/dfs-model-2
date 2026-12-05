"""Retrospective absolute-error comparison with unresolved outcome bounds."""
from math import isfinite


def paired_error_bounds(rows):
    """Rows: unique id, baseline, adjusted, actual (None if unknown), played.

    Only verified played outcomes contribute observed residuals. Unknown
    participation/outcomes may contribute at most |baseline-adjusted| to
    either direction by the reverse triangle inequality. Missing forecasts
    are excluded, not imputed. This is not a prospective accuracy guarantee.
    """
    seen = set()
    observed = unresolved = unpaired = excluded = 0
    advantage = radius = 0.0
    for row in rows:
        key = row['id']
        if key in seen:
            raise ValueError('duplicate player id')
        seen.add(key)
        b, a = row['baseline'], row['adjusted']
        if b is None or a is None:
            unpaired += 1
            continue
        if not all(isfinite(x) for x in (b, a)):
            raise ValueError('nonfinite forecast')
        if row['played'] is False:
            excluded += 1
            continue
        y = row['actual']
        if row['played'] is True and y is not None:
            if not isfinite(y):
                raise ValueError('nonfinite outcome')
            observed += 1
            advantage += abs(b-y)-abs(a-y)
        else:
            unresolved += 1
            radius += abs(b-a)
    return dict(observed=observed, unresolved=unresolved, unpaired=unpaired,
                excluded=excluded, observed_advantage=advantage,
                uncertainty_radius=radius, lower=advantage-radius,
                upper=advantage+radius,
                adjusted_direction_guaranteed=advantage-radius > 0)
