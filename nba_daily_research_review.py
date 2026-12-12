"""Unify existing NBA research priorities before optimization; advisory only."""
import pandas as pd


def _indexed(frame, ids, label):
    if frame is None or frame.empty:
        return pd.DataFrame(index=pd.Index([],name='fanduel_id'))
    if 'fanduel_id' not in frame or frame.fanduel_id.isna().any() or not frame.fanduel_id.is_unique:
        raise ValueError(f'{label} requires unique contest IDs')
    if not set(frame.fanduel_id) <= ids:
        raise ValueError(f'{label} includes IDs outside the eligible reviewed pool')
    return frame.set_index('fanduel_id')


def daily_review(coverage, paired, rates, readiness, team_review, disagreements, references=None):
    if coverage.fanduel_id.isna().any() or not coverage.fanduel_id.is_unique:
        raise ValueError('Unique full contest coverage required')
    q = coverage.loc[coverage.eligible.eq(True)].copy().set_index('fanduel_id')
    ids = set(q.index)
    p = _indexed(paired,ids,'Paired evidence')
    r = _indexed(rates,ids,'Rate evidence')
    h = _indexed(readiness,ids,'Historical evidence')
    t = _indexed(team_review,ids,'Team news')
    d = _indexed(disagreements,ids,'Disagreement evidence')
    def col(frame,name):
        return frame[name].reindex(q.index) if name in frame else pd.Series(index=q.index,dtype=object)
    q['paired_provider_count'] = pd.to_numeric(col(p,'Paired providers'),errors='coerce')
    q['post_news_rate_families'] = pd.to_numeric(col(r,'Paired rate families'),errors='coerce')
    q['observed_fppm'] = pd.to_numeric(col(r,'Observed FD/min'),errors='coerce')
    q['reviewed_fppm'] = pd.to_numeric(col(r,'Reviewed FD/min'),errors='coerce')
    q['rate_gap_fd'] = pd.to_numeric(col(r,'Review magnitude FD'),errors='coerce')
    q['historical_context'] = col(r,'Historical context')
    q['eight_game_recent_usable'] = col(h,'history_eight_recent_usable')
    q['four_game_pooled_usable'] = col(h,'history_pooled_usable')
    q['team_news_review'] = col(t,'Opportunity review')
    q['disagreement_reason'] = col(d,'review_reason')
    q['reference_flags'] = 0
    if references is not None and not references.empty:
        if 'fanduel_id' not in references or references.fanduel_id.isna().any() or not set(references.fanduel_id)<=ids:
            raise ValueError('Reference priorities must match eligible contest IDs')
        q['reference_flags'] = references.groupby('fanduel_id').size().reindex(q.index,fill_value=0)
    checks = [
        ('projection_missing',~q.usable_forecast),
        ('independent_points_gap',q.coverage_state.ne('two_or_more_fresh_families')),
        ('paired_rate_gap',~q.post_news_rate_families.ge(2)),
        ('observed_rate_gap',q.observed_fppm.isna()),
        ('historical_window_gap',~(q.eight_game_recent_usable.eq(True)|q.four_game_pooled_usable.eq(True))),
        ('team_news_review',q.team_news_review.notna()),
        ('disagreement_review',q.disagreement_reason.notna()),
        ('reference_review',q.reference_flags.gt(0)),
    ]
    q['review_reasons'] = ''
    for reason,mask in checks:
        q.loc[mask,'review_reasons'] += reason+'; '
    q['review_reasons'] = q.review_reasons.str.rstrip('; ')
    q['gap_count'] = sum(mask.astype(int) for _,mask in checks)
    q['_missing'] = ~q.usable_forecast
    q['_news'] = q.team_news_review.notna()
    q = q.reset_index().sort_values(['_missing','_news','gap_count','rate_gap_fd','fanduel_id'],
               ascending=[False,False,False,False,True],na_position='last').drop(columns=['_missing','_news'])
    summary={'eligible_players':len(q),'players_needing_review':int(q.gap_count.gt(0).sum()),
             'by_reason':{reason:int(mask.sum()) for reason,mask in checks},
             'meaning':'Advisory priorities from existing evidence; unavailable support is not zero production or a player exclusion.'}
    return q,summary
