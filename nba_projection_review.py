"""Paired post-slate assessment of frozen DAILY and adjusted projections."""
import numpy as np
import pandas as pd


REQUIRED_COLUMNS = {
    'fanduel_id', 'eligible', 'verified_outcome', 'daily_minutes',
    'adjusted_minutes', 'actual_minutes', 'daily_points', 'adjusted_fd_points',
    'actual_points',
}
METHOD_COLUMNS = ('minutes_method', 'projection_method')


def reviewed_outcome_support(results):
    """Classify the final NBA evidence accepted by both replay and archive grades."""
    source = results.nba_source.map(lambda value: isinstance(value, str) and bool(value.strip()))
    minutes = pd.to_numeric(results.nba_actual_minutes, errors='coerce')
    points = pd.to_numeric(results.nba_fd_points, errors='coerce')
    recorded = pd.to_numeric(results.recorded_fd_points, errors='coerce')
    played = results.outcome.eq('Played')
    dnp = results.outcome.eq('Did not play')
    conflict = ((played & np.isfinite(points) & np.isfinite(recorded) & (points - recorded).abs().gt(.05))
                | (dnp & (points.fillna(0).ne(0) | recorded.fillna(0).ne(0))))
    if 'actual_comparison' in results:
        conflict |= results.actual_comparison.astype('string').str.strip().str.casefold().eq('differs')
    conflict = conflict.fillna(False)
    sourced = source & ~conflict
    did_play = played & minutes.gt(0) & minutes.le(60) & np.isfinite(points)
    did_not_play = (dnp & (results.nba_actual_minutes.isna() | minutes.eq(0))
                    & (results.nba_fd_points.isna() | points.eq(0)))
    status = pd.Series('needs_review', index=results.index, dtype='string')
    status.loc[(sourced & did_play).fillna(False)] = 'played'
    status.loc[(sourced & did_not_play).fillna(False)] = 'did_not_play'
    return status, conflict


def _paired_samples(replay):
    if not REQUIRED_COLUMNS <= set(replay) or not replay.fanduel_id.is_unique:
        raise ValueError('Use one frozen replay with unique FanDuel player IDs.')
    eligible = replay.loc[replay.eligible.eq(True)]
    played = eligible.verified_outcome.eq('played')
    did_not_play = eligible.verified_outcome.eq('did_not_play')
    baseline_usable = (eligible.daily_baseline_usable.astype('string').str.casefold().eq('true').fillna(False)
                       if 'daily_baseline_usable' in eligible else pd.Series(True, index=eligible.index))
    for metric, baseline, adjusted, outcome, scope in [
        ('FanDuel points', 'daily_points', 'adjusted_fd_points', 'actual_points', played | did_not_play),
        ('Minutes', 'daily_minutes', 'adjusted_minutes', 'actual_minutes', played),
    ]:
        values = eligible.loc[scope & baseline_usable, [baseline, adjusted, outcome]].apply(pd.to_numeric, errors='coerce')
        values = values.replace([np.inf, -np.inf], np.nan)
        if metric == 'FanDuel points':
            values.loc[did_not_play.reindex(values.index), outcome] = 0
        values = values.dropna()
        sample = pd.DataFrame({
            'daily_error': values[baseline] - values[outcome],
            'adjusted_error': values[adjusted] - values[outcome],
            'changed': (values[adjusted] - values[baseline]).abs().gt(.01),
        })
        yield metric, sample, int(scope.sum())


def _metrics(sample):
    daily_mae = sample.daily_error.abs().mean()
    adjusted_mae = sample.adjusted_error.abs().mean()
    return {
        'Paired players': len(sample),
        'DAILY MAE': daily_mae, 'Adjusted MAE': adjusted_mae,
        'MAE improvement': daily_mae - adjusted_mae,
        'DAILY bias': sample.daily_error.mean(), 'Adjusted bias': sample.adjusted_error.mean(),
    }


def compare_frozen_projections(replay):
    """Score both projections on identical player rows with verified outcomes."""
    rows = []
    for metric, sample, available in _paired_samples(replay):
        for group, paired in [('All paired players', sample), ('Changed projections', sample.loc[sample.changed])]:
            rows.append({'Metric': metric, 'Sample': group, 'Eligible with verified outcome': available,
                         **_metrics(paired)})
    return pd.DataFrame(rows)


def grade_fallback_projections(replay):
    """Grade the frozen missing-DAILY cohort separately from paired DAILY accuracy."""
    fields = {'fallback_projection_applied', 'fallback_fd_points', 'fallback_method'}
    if not fields <= set(replay):
        return pd.DataFrame()
    if not REQUIRED_COLUMNS <= set(replay) or not replay.fanduel_id.is_unique:
        raise ValueError('Use one frozen replay with unique FanDuel player IDs.')
    applied = replay.fallback_projection_applied.astype('string').str.casefold().eq('true').fillna(False)
    players = replay.loc[applied & replay.eligible.eq(True)].copy()
    points = pd.to_numeric(players.fallback_fd_points, errors='coerce')
    adjusted = pd.to_numeric(players.adjusted_fd_points, errors='coerce')
    if not (np.isfinite(points) & points.gt(0) & points.eq(adjusted)).fillna(False).all():
        raise ValueError('Fallback points do not match the frozen reviewed projections.')
    actual = pd.to_numeric(players.actual_points, errors='coerce')
    played = players.verified_outcome.eq('played') & np.isfinite(actual)
    players['error'] = (points - actual).where(played)
    players['nonparticipant'] = players.verified_outcome.eq('did_not_play')
    rows = []
    for method, group in players.groupby('fallback_method', dropna=False):
        graded = int(group.error.notna().sum())
        dnp = int(group.nonparticipant.sum())
        rows.append({'Fallback method': method, 'Forecasts': len(group), 'Verified played': graded,
                     'Verified DNP': dnp, 'Unresolved': len(group) - graded - dnp,
                     'Played MAE': group.error.abs().mean(), 'Played bias': group.error.mean()})
    return pd.DataFrame(rows)


def compare_adjustment_methods(replay):
    """Report paired errors for changed projections by their recorded methods."""
    if not set(METHOD_COLUMNS) <= set(replay):
        return pd.DataFrame()
    replay = replay.reset_index(drop=True)
    methods = replay[list(METHOD_COLUMNS)].fillna('').replace('', 'Unrecorded')
    rows = []
    for metric, sample, _ in _paired_samples(replay):
        changed = sample.loc[sample.changed].join(methods)
        for (minutes, points), paired in changed.groupby(list(METHOD_COLUMNS), sort=True):
            rows.append({'Metric': metric, 'Minutes method': minutes, 'Points method': points, **_metrics(paired)})
    return pd.DataFrame(rows)


def grade_archive_diagnostics(pool, results, slate, contest, *, compatible_workload=False,
                              submitted_entries=None):
    """Read-only adapter for the existing archived-pool post-slate review.

    Original file bytes and actual entry completeness are not independently
    established by a saved pool. Preserve that limitation in the gate report.
    Submitted entries, if supplied, are operator-attested final receipts;
    saved generated candidates must never be substituted for them.
    """
    from slate_replay_capture import build_replay_rows
    from post_slate_completion_gate import review_contest
    from nba_historical_field import _rosters, MAX_FIELD_ENTRIES

    required = {'fanduel_id', 'team', 'game', 'salary'}
    actual_required = {'fanduel_id', 'team', 'game', 'outcome', 'nba_source',
                       'actual_comparison', 'nba_actual_minutes', 'nba_fd_points',
                       'recorded_fd_points'}
    if (not required <= set(pool) or not actual_required <= set(results)
            or not pool.fanduel_id.is_unique or not results.fanduel_id.is_unique
            or not set(results.fanduel_id) <= set(pool.fanduel_id)):
        raise ValueError('Require unique archived identities, salaries and reviewed box results.')
    original = pool.set_index('fanduel_id')
    observed = results.set_index('fanduel_id')
    if not observed[['team', 'game']].eq(original.loc[observed.index, ['team', 'game']]).all().all():
        raise ValueError('Result identity differs from the archived pool.')
    replay = build_replay_rows(pool, results, slate)
    frozen = replay[['fanduel_id', 'eligible', 'daily_points', 'adjusted_fd_points',
                     'daily_minutes', 'adjusted_minutes']].copy()
    if 'daily_baseline_usable' in replay:
        usable = replay.daily_baseline_usable.astype('string').str.casefold().eq('true').fillna(False)
        frozen[['daily_points', 'daily_minutes']] = frozen[['daily_points', 'daily_minutes']].where(usable)
    frozen['salary'] = frozen.fanduel_id.map(original.salary)
    frozen = frozen.rename(columns={'fanduel_id': 'id'})
    support, conflicts = reviewed_outcome_support(results)
    outcomes = []
    for row, status, conflict in zip(results.itertuples(index=False), support, conflicts):
        participation = {'played': 'played', 'did_not_play': 'confirmed_dnp'}.get(status, 'unknown')
        outcomes.append(dict(id=row.fanduel_id, participation=participation,
                             actual_fd=0 if status == 'did_not_play' else row.nba_fd_points,
                             source=row.nba_source if isinstance(row.nba_source, str) else '',
                             verified=status != 'needs_review', evidence_conflict=bool(conflict),
                             actual_minutes=row.nba_actual_minutes, minutes_verified=status == 'played'))
    entries = None
    if submitted_entries is not None:
        columns = {'entry_id', 'group', 'source', 'slot', 'fanduel_id'}
        if (not columns <= set(submitted_entries) or submitted_entries.empty
                or len(submitted_entries) > 9 * MAX_FIELD_ENTRIES
                or submitted_entries[list(columns)].isna().any().any()):
            raise ValueError('Supply a bounded final entry CSV with entry_id, group, source, slot and fanduel_id.')
        _rosters(pool, submitted_entries, 'entry_id')
        entries = []
        for label, group in submitted_entries.groupby('entry_id', sort=False):
            if (group.group.nunique() != 1 or group.source.nunique() != 1
                    or group.group.iloc[0] not in {'model', 'personal', 'leader'}
                    or not str(group.source.iloc[0]).strip()):
                raise ValueError('Each entry requires one group and one nonempty receipt source.')
            entries.append(dict(entry_id=str(label), group=group.group.iloc[0],
                                source=group.source.iloc[0], verified=True,
                                player_ids=group.fanduel_id.tolist()))
    options = {}
    if compatible_workload:
        options = dict(workload_fields=dict(daily_points='daily_points',
                                           reviewed_points='adjusted_fd_points',
                                           daily_minutes='daily_minutes',
                                           reviewed_minutes='adjusted_minutes'),
                       workload_basis='compatible_conditional_on_playing')
    report = review_contest(
        contest_id=contest, expected_ids=frozen.id.tolist(),
        frozen_csv=frozen.to_csv(index=False).encode(), forecast_fields=['daily_points', 'adjusted_fd_points'],
        outcomes=outcomes, eligible_field='eligible', nba_salary_field='salary',
        nba_verified_entries=entries, entries_reconciled=entries is not None, **options)
    report['archive_scope'] = {
        'slate_date': slate.isoformat(),
        'contest_input_sha256': str(replay.replay_contest_sha256.iloc[0]),
        'daily_input_sha256': str(replay.replay_daily_sha256.iloc[0]),
        'captured_at': str(replay.replay_captured_at_utc.iloc[0]),
        'salary_basis': 'saved contest pool; original input bytes not independently reopened',
        'entries_basis': 'operator-attested supplied final entries only' if entries is not None else 'not supplied',
        'warning': 'Saved pre-tip structure checked; derived report hash is not an original-file receipt. '
                   'No independent certification of completeness, entry submission, or source capture.'}
    return report
