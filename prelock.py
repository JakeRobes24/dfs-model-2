"""Apply dated, reviewed pre-lock evidence without replacing the contest pool."""
from evidence import independent_forecasts, publication_times, source_family, unconditional_mask, retrieval_review

import json

import numpy as np
import pandas as pd

REQUIRED = {'fanduel_id', 'source', 'independent_group', 'observed_at', 'official',
            'status', 'starter', 'role', 'minutes'}
OFFICIAL_OUT = {'out', 'inactive', 'suspended'}
OFFICIAL_STATUS = OFFICIAL_OUT | {'available', 'probable', 'questionable', 'doubtful'}
STARTING_STATUS = {'starter', 'bench'}


def independent_workload_median(minutes):
    """Native workload rule after identity, timing and source deduplication."""
    if len(minutes) >= 2 and max(minutes) - min(minutes) <= 4:
        return float(np.median(minutes))
    return None


def official_changes(notes):
    """First observed state and actual transitions. Simultaneous conflicts form a distinct state."""
    events = []
    for field, allowed in [('status', OFFICIAL_STATUS), ('starter', STARTING_STATUS)]:
        rows = notes.loc[notes.official & notes[field].str.casefold().isin(allowed)].copy()
        rows['state'] = rows[field].str.casefold()
        states = rows.groupby(['fanduel_id', 'observed_at']).state.agg(frozenset).reset_index()
        previous = states.groupby('fanduel_id').state.shift()
        states['transition'] = previous.notna()
        events.append(states.loc[states.state.ne(previous)])
    return pd.concat(events, ignore_index=True)


def team_opportunity_changes(pool, changes):
    """Include first official clearances that overturn an original contest hold."""
    loss = changes.state.map(lambda state: bool(state & (OFFICIAL_OUT | {'doubtful'}))).astype(bool)
    if 'injury_flag' not in pool:
        return changes.loc[changes.transition | loss]
    flags = pool.set_index('fanduel_id').injury_flag.astype('string').str.strip().str.upper()
    original_hold = changes.fanduel_id.map(flags).isin({'O', 'OUT', 'D', 'DOUBTFUL', 'Q', 'GTD', 'QUESTIONABLE'})
    clearance = changes.state.map(lambda state: state in ({'available'}, {'probable'})).astype(bool)
    return changes.loc[changes.transition | loss | (original_hold & clearance)]


def review_prelock_evidence(pool, evidence, as_of, max_age_hours=6):
    """Normalize and audit evidence once, before any projection adjustment."""
    missing = REQUIRED - set(evidence.columns)
    if missing:
        raise ValueError(f'Pre-lock evidence missing columns: {sorted(missing)}')
    if pool.fanduel_id.isna().any() or pool.fanduel_id.duplicated().any():
        raise ValueError('Contest pool must contain unique FanDuel IDs')
    cutoff = pd.Timestamp(as_of)
    if pd.isna(cutoff) or cutoff.tzinfo is None:
        raise ValueError('Enter an as-of timestamp with a UTC offset')
    if not np.isfinite(max_age_hours) or max_age_hours <= 0:
        raise ValueError('Evidence age must be positive')

    notes = evidence.copy()
    notes['observed_at'] = publication_times(notes.observed_at)
    notes['source'] = notes.source.astype('string').fillna('').astype(str).str.strip()
    notes['independent_group'] = notes.independent_group.astype('string').fillna('').astype(str).str.strip().str.casefold()
    # Normalize declared provider families without inventing a missing declaration.
    family = notes.source.map(source_family)
    notes['independent_group'] = family.where(notes.independent_group.ne('') & family.notna(), notes.independent_group)
    notes['official'] = notes.official.astype('string').fillna('').astype(str).str.casefold().isin({'true', '1'})
    for col in ('status', 'starter', 'role'):
        notes[col] = notes[col].astype('string').fillna('').astype(str).str.strip()
    notes['minutes'] = pd.to_numeric(notes.minutes, errors='coerce').where(lambda x: x.between(0, 48))
    notes['review'] = np.select(
        [~notes.fanduel_id.isin(pool.fanduel_id), notes.source.eq(''), notes.observed_at.isna(),
         notes.observed_at.gt(cutoff), notes.observed_at.lt(cutoff - pd.Timedelta(hours=max_age_hours))],
        ['Unknown contest ID', 'Missing source', 'Missing/invalid timestamp', 'After as-of time', 'Stale'],
        default='Reviewed',
    )
    # A conditional numeric estimate cannot corroborate ordinary minutes.
    # Keep legacy notes without a declared basis under their existing contract.
    conditional = notes.minutes.notna() & ~unconditional_mask(notes)
    notes.loc[notes.review.eq('Reviewed') & conditional, 'review'] = 'Conditional minutes estimate'
    retrieval = retrieval_review(notes, notes.observed_at, cutoff)
    rejected = notes.review.eq('Reviewed') & retrieval.ne('')
    notes.loc[rejected, 'review'] = retrieval.loc[rejected]
    return notes


def official_state_history(reviewed, as_of):
    """Retain valid stale official observations only for transition detection.

    They cannot supply current status, role, minutes or eligibility. A report
    aging out must not turn a later unchanged report into a new transition.
    """
    return reviewed.loc[reviewed.official & reviewed.review.isin(['Reviewed', 'Stale'])
                        & retrieval_review(reviewed, reviewed.observed_at, as_of).eq('')].copy()


def apply_prelock(pool, evidence, as_of, max_age_hours=6):
    notes = review_prelock_evidence(pool, evidence, as_of, max_age_hours)
    result = pool.copy()
    result['prelock_prior_fd_points'] = result.adjusted_fd_points
    result['prelock_change'] = ''
    result['prelock_status'] = ''
    result['prelock_starter'] = ''
    result['prelock_role'] = ''
    result['prelock_sources'] = ''
    result['prelock_minutes_sources_json'] = '[]'
    reviewed = notes.loc[notes.review.eq('Reviewed')].sort_values('observed_at')
    by_id = dict(tuple(reviewed.groupby('fanduel_id')))
    changes = official_changes(official_state_history(notes, as_of))
    role_checkpoints = changes.groupby('fanduel_id').observed_at.max()
    for idx, player in result.iterrows():
        entries = by_id.get(player.fanduel_id)
        if entries is None:
            continue
        result.at[idx, 'prelock_sources'] = ' | '.join(dict.fromkeys(entries.source))
        labels = []
        official = entries[entries.official]
        for column, values in [('status', OFFICIAL_STATUS), ('starter', STARTING_STATUS)]:
            decisions = official[official[column].str.casefold().isin(values)]
            if decisions.empty:
                continue
            latest = decisions[decisions.observed_at.eq(decisions.observed_at.max())]
            distinct = latest[column].str.casefold().unique()
            if len(distinct) == 1:
                result.at[idx, 'prelock_' + column] = distinct[0]
                labels.append(f'{column}: {distinct[0]}')
            else:
                labels.append(f'Conflicting official {column}')
                if column == 'status':
                    result.at[idx, 'eligible'] = False

        roles = entries.loc[entries.role.ne(''), 'role'].unique()
        if len(roles) == 1:
            result.at[idx, 'prelock_role'] = roles[0]
            labels.append('role: ' + roles[0])
        elif len(roles) > 1:
            labels.append('Conflicting roles')
        if result.at[idx, 'prelock_status'] in OFFICIAL_OUT:
            result.at[idx, 'eligible'] = False
            result.at[idx, 'adjusted_minutes'] = 0.0
            if pd.notna(player.adjusted_fd_points):
                result.at[idx, 'adjusted_fd_points'] = 0.0
            result.at[idx, 'minutes_method'] = 'official_out'
            result.at[idx, 'confidence'] = 'excluded'
        # A fresh official available decision may correct a stale contest OUT.
        # Restore the original forecast, never the zeroed OUT projection.
        if (result.at[idx, 'prelock_status'] == 'available'
                and str(player.get('injury_flag', '')).upper() in {'O', 'OUT'}
                and player.get('minutes_method') == 'contest_out'):
            result.at[idx, 'eligible'] = True
            baseline = pd.to_numeric(player.get('projected_minutes'), errors='coerce')
            rate = pd.to_numeric(player.get('fppm'), errors='coerce')
            usable = pd.notna(baseline) and np.isfinite(baseline) and 0 < baseline <= 48
            result.at[idx, 'adjusted_minutes'] = float(baseline) if usable else np.nan
            result.at[idx, 'adjusted_fd_points'] = (float(rate) * baseline
                if usable and pd.notna(rate) and np.isfinite(rate) and rate >= 0 else np.nan)
            result.at[idx, 'minutes_method'] = 'official_available_baseline'
            result.at[idx, 'confidence'] = 'low' if usable else 'missing'
            labels.append('Official available supersedes contest OUT; reassess role/minutes')
        if result.at[idx, 'eligible']:
            estimates = entries[entries.minutes.notna() & entries.independent_group.ne('')]
            # Estimates predating a reviewed official role/status change
            # cannot confirm the player's current minutes.
            last_change = role_checkpoints.get(player.fanduel_id, pd.NaT)
            if pd.notna(last_change):
                estimates = estimates.loc[estimates.observed_at.ge(last_change)]
            latest = estimates.loc[estimates.observed_at.eq(
                estimates.groupby('independent_group').observed_at.transform('max'))]
            conflict = latest.groupby('independent_group').minutes.nunique().gt(1).any()
            latest = latest.drop_duplicates('independent_group', keep='last')
            latest, lineage_conflicts = independent_forecasts(latest, 'fanduel_id', 'minutes')
            minutes = None if conflict or lineage_conflicts else independent_workload_median(latest.minutes)
            if minutes is not None:
                result.at[idx, 'adjusted_minutes'] = minutes
                if pd.notna(player.fppm):
                    result.at[idx, 'adjusted_fd_points'] = float(player.fppm) * minutes
                result.at[idx, 'minutes_method'] = 'prelock_independent_consensus'
                contributors = []
                for note in latest.itertuples(index=False):
                    metadata = getattr(note, 'numerical_capture', None)
                    review = getattr(note, 'registered_review', None)
                    token = metadata.get('sha256') if isinstance(metadata, dict) else None
                    if token is None:
                        token = review.get('capture_sha256') if isinstance(review, dict) else None
                    if token is None:
                        recorded = getattr(note, 'capture_sha256', None)
                        token = recorded if isinstance(recorded, str) else None
                    contributors.append(dict(source=note.source, family=note.independent_group,
                                             minutes=float(note.minutes), observed_at=note.observed_at.isoformat(),
                                             capture_sha256=token))
                result.at[idx, 'prelock_minutes_sources_json'] = json.dumps(contributors, sort_keys=True)
                result.at[idx, 'confidence'] = 'medium'
                if pd.isna(player.adjusted_minutes) or abs(minutes - player.adjusted_minutes) >= 2:
                    labels.append('Verified minutes changed')
            elif len(estimates):
                labels.append('Minutes estimates need corroboration')
        result.at[idx, 'prelock_change'] = ' | '.join(labels)
    return result, notes
