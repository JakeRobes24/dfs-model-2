"""Dec 8 reviewed missing-ceiling exception for NBA delivery."""
from hashlib import sha256

import pandas as pd


def snapshot_key(scored, scope):
    """Bind a fringe review to exact inputs and the underlying scored snapshot."""
    digest = sha256('|'.join(scope).encode())
    digest.update(scored.sort_values('fanduel_id', kind='stable').to_csv(index=False).encode())
    return digest.hexdigest()


def fringe_review(scored, selectable, snapshot, reviews=None):
    """Review missing P85 only. Contest eligibility and forecasts stay authoritative."""
    pool = scored.loc[scored.fanduel_id.isin(selectable)].copy()
    ceiling = pd.to_numeric(pool.ceiling_fd_points, errors='coerce')
    missing = pool.loc[ceiling.isna()]
    # A supplied but invalid ceiling is a meaningful gap, never a fringe hold.
    unsupported = ~ceiling.ge(pool.adjusted_fd_points) | ~ceiling.lt(float('inf'))
    gaps = set(pool.loc[unsupported, 'fanduel_id'])
    if reviews is not None and (reviews.fanduel_id.duplicated().any()
                                or not set(reviews.fanduel_id) <= set(scored.fanduel_id)):
        raise ValueError('Fringe reviews require distinct IDs from this exact contest.')
    approved = (reviews.loc[reviews.snapshot_sha256.eq(snapshot) & reviews.review_note.fillna('').str.strip().ne('')]
                .set_index('fanduel_id').review_note.to_dict() if reviews is not None else {})
    minimum_salary = scored.salary.where(scored.salary.gt(0)).min()
    rows = []
    for row in missing.itertuples():
        workload = [row.projected_minutes, row.adjusted_minutes, row.projected_fd_points, row.adjusted_fd_points]
        role_signals = [getattr(row, field, None) for field in ('independent_minutes', 'independent_fd_points')]
        has_role = (getattr(row, 'prelock_starter', '') == 'starter'
                    or str(getattr(row, 'prelock_role', '')).strip().lower() not in {'', 'projected bench'}
                    or any(pd.notna(value) and value > 3 for value in role_signals)
                    or 'Review source disagreement' in str(getattr(row, 'research_attention', '')))
        reviewable = row.salary == minimum_salary and all(pd.notna(value) and 0 <= value <= 3 for value in workload) and not has_role
        rows.append(dict(fanduel_id=row.fanduel_id, player=row.fanduel_name, snapshot_sha256=snapshot,
                         eligible_for_fringe_review=bool(reviewable), review_note=approved.get(row.fanduel_id, '')))
    reviewable = {row['fanduel_id'] for row in rows if row['eligible_for_fringe_review'] and row['review_note']}
    # A partial set of documented holds must not narrow the mean-only pool.
    holds = sorted(reviewable) if gaps and gaps == reviewable and len(gaps) < len(pool) else []
    return dict(snapshot_sha256=snapshot, submitted=len(approved), held_ids=holds,
                unresolved_ceiling_ids=sorted(gaps - set(holds)), review_rows=rows)
