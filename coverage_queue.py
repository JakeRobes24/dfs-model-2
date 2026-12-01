"""Per-player coverage queue from existing reviewed NBA pool; no scoring changes."""
import pandas as pd

def coverage_queue(scored):
    required = {'fanduel_id','fanduel_name','team','game','salary','eligible','adjusted_fd_points','projection_source_count','blend_status'}
    missing = required - set(scored.columns)
    if missing:
        raise ValueError(f'Missing reviewed fields: {sorted(missing)}')
    p = scored[list(sorted(required))].copy()
    if p.fanduel_id.isna().any() or p.fanduel_id.duplicated().any() or p.fanduel_id.astype(str).str.strip().eq('').any():
        raise ValueError('Exact unique contest IDs required')
    if p.eligible.isna().any() or not p.eligible.isin([True, False]).all():
        raise ValueError('Explicit eligibility required')
    count = pd.to_numeric(p.projection_source_count, errors='coerce')
    count = count.where(count.ge(0) & count.mod(1).eq(0))
    points = pd.to_numeric(p.adjusted_fd_points, errors='coerce')
    salary = pd.to_numeric(p.salary, errors='coerce')
    p['coverage_state'] = 'two_or_more_fresh_families'
    p.loc[count.lt(2), 'coverage_state'] = 'fewer_than_two_fresh_families'
    p.loc[count.isna(), 'coverage_state'] = 'source_count_unknown'
    p['usable_forecast'] = points.gt(0) & points.lt(float('inf'))
    p['review_priority'] = 'covered'
    p.loc[count.lt(2)|count.isna(), 'review_priority'] = 'independent_research_gap'
    p.loc[~p.usable_forecast, 'review_priority'] = 'missing_usable_forecast'
    p.loc[~p.eligible.astype(bool), 'review_priority'] = 'ineligible_in_current_review'
    p['salary_band'] = 'unknown'
    p.loc[salary.ge(5000) & salary.lt(float('inf')), 'salary_band'] = '5000_plus'
    p.loc[salary.ge(0) & salary.lt(5000), 'salary_band'] = 'under_5000'
    p['projection_source_count'] = count
    return p.sort_values(['review_priority','salary','fanduel_id'], ascending=[True,False,True], kind='stable').reset_index(drop=True)

def coverage_summary(queue):
    eligible = queue[queue.eligible.astype(bool)]
    return {'contest_rows':len(queue),'eligible_rows':len(eligible),
            'eligible_missing_usable_forecast':int((~eligible.usable_forecast).sum()),
            'eligible_independent_gap_or_unknown':int(eligible.coverage_state.ne('two_or_more_fresh_families').sum()),
            'eligible_two_or_more_families':int(eligible.coverage_state.eq('two_or_more_fresh_families').sum()),
            'eligible_under_5000_independent_gap_or_unknown':int((eligible.salary_band.eq('under_5000') & eligible.coverage_state.ne('two_or_more_fresh_families')).sum()),
            'meaning':'Existing upstream consensus counts, not independent new evidence or scoring approval.'}
