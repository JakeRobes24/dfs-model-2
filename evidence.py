"""Evidence validation and post-slate evaluation; never fetches or invents observations."""
import pandas as pd
import numpy as np
from model import norm


def numerical_forecast_definition(metric, statistic=None, basis=None, conditional=None):
    """Classify a provider observation while retaining its original terminology."""
    def tag(value):
        return value.strip().casefold().replace(' ', '_') if isinstance(value, str) else ''

    stat, availability, quantity = tag(statistic), tag(basis), tag(metric)
    conditional_basis = any(not value.startswith('unconditional') and
                            ('conditional' in value or 'given_play' in value) for value in (stat, availability))
    is_conditional = (conditional is True or (type(conditional) in (int, float) and conditional == 1)
                      or tag(conditional) in {'true', 'yes', '1', '1.0'} or conditional_basis)
    if 'median' in stat or quantity in {'median', 'median_fd'}:
        kind = 'median'
    elif quantity in {'p85', 'p85_fd', 'fd_p85', 'ceiling'} or 'p85' in stat or 'percentile' in stat:
        kind = 'ceiling'
    elif quantity in {'minutes', 'expected_minutes'}:
        kind = 'projected_minutes'
    elif quantity in {'points', 'mean_candidate', 'projection_fd', 'unknown_basis'}:
        if stat in {'mean', 'expected_value', 'expected_points', 'expected_fd_points', 'average'}:
            kind = 'expected_mean'
        elif stat in {'projection', 'published_fd_projection'} or quantity == 'mean_candidate':
            kind = 'published_projection'
        else:
            kind = 'unclassified_points'
    else:
        kind = 'workload_or_component'
    if is_conditional and kind in {'expected_mean', 'published_projection', 'unclassified_points'}:
        kind = 'conditional_projection'
    return dict(kind=kind, metric=metric, statistic=statistic, availability_basis=basis,
                conditional_on_playing=is_conditional)


def publication_times(values):
    """Require an original explicit timezone before normalizing to UTC."""
    dated = values.astype('string').fillna('').str.strip()
    has_offset = dated.str.contains(r'(?:Z|[+-]\d{2}:?\d{2})$', regex=True)
    return pd.to_datetime(dated.where(has_offset), utc=True, errors='coerce', format='mixed')


def unconditional_mask(frame):
    """Keep explicitly conditional rows out of ordinary scoring inputs.

    Legacy inputs without a basis column keep their existing contract.
    If a basis column is supplied, require an explicitly unconditional value.
    """
    good = pd.Series(True, index=frame.index)
    if 'projection_basis' in frame:
        good &= frame.projection_basis.astype('string').fillna('').str.strip().str.casefold().eq('unconditional')
    if 'conditional_on_playing' in frame:
        good &= ~frame.conditional_on_playing.astype('string').fillna('').str.strip().str.casefold().isin({'true', '1', '1.0', 'yes'})
    return good


def retrieval_review(frame, publication, as_of):
    """Validate supplied retrieval times without fabricating missing metadata.

    Missing retrieval is a legacy coverage gap, not evidence of a successful
    fetch. A supplied timestamp must be aware and between publication and cutoff.
    """
    reason = pd.Series('', index=frame.index, dtype=object)
    if 'retrieved_at' not in frame:
        return reason
    raw = frame.retrieved_at.astype('string').fillna('').str.strip()
    supplied = raw.ne('')
    retrieved = publication_times(raw)
    reason.loc[supplied & retrieved.isna()] = 'Invalid retrieval timestamp'
    reason.loc[supplied & retrieved.notna() & publication.notna()
               & retrieved.lt(publication)] = 'Retrieved before publication'
    reason.loc[supplied & retrieved.notna()
               & retrieved.gt(pd.Timestamp(as_of))] = 'Retrieved after as-of time'
    return reason


def source_family(source):
    """Canonicalize established provider names and their own URL domains."""
    from urllib.parse import urlsplit
    aliases = {
        'propsims': 'propsims', 'propsimscom': 'propsims',
        'dailyfantasyfuel': 'daily-fantasy-fuel', 'dailyfantasyfuelcom': 'daily-fantasy-fuel',
        'rotogrinders': 'rotogrinders', 'rotogrinderscom': 'rotogrinders',
        'nbahouse': 'nba-house', 'nbahousenet': 'nba-house',
        'rotowire': 'rotowire', 'rotowirecom': 'rotowire',
        'lineupexperts': 'lineupexperts', 'lineupexpertscom': 'lineupexperts',
    }
    label = str(source).strip()
    try:
        host = urlsplit(label).hostname if '://' in label else None
    except ValueError:
        host = None
    return aliases.get(norm(host.removeprefix('www.') if host else label))


def validate_sources(df):
    required={'player','source','minutes'}
    missing=required-set(df.columns)
    if missing: raise ValueError(f'Missing source columns: {sorted(missing)}')
    e=df.copy()
    e['minutes']=pd.to_numeric(e.minutes,errors='coerce')
    e['valid_minutes']=e.minutes.between(0,48) & unconditional_mask(e)
    supplied=e.get('independent_group',e.source).astype('string').fillna('').str.strip().str.casefold()
    fallback=e.source.astype('string').fillna('').str.strip().str.casefold()
    supplied=supplied.where(supplied.ne(''), fallback)
    e['independent_group']=e.source.map(source_family).fillna(supplied)
    e['key']=e.player.map(norm)
    e['duplicate_group']=e.duplicated(['key','independent_group'],keep=False)
    if 'published_at' in e and 'observed_at' in e and 'original_observed_at' not in e:
        e['original_observed_at'] = e.observed_at
    dates = e.get('published_at', e.get('observed_at', pd.Series(pd.NA, index=e.index, dtype='string')))
    e['observed_at'] = publication_times(dates)
    e['stale_or_undated'] = e.observed_at.isna()
    return e


def evaluate_minutes(predictions,actuals):
    """predictions: player,source,minutes; actuals: player,actual_minutes.
    Report observed error without treating unobserved outcomes as zero.
    """
    p=predictions.copy();a=actuals.copy()
    if not {'player','source','minutes'}.issubset(p):raise ValueError('Predictions require player,source,minutes')
    if not {'player','actual_minutes'}.issubset(a):raise ValueError('Actuals require player,actual_minutes')
    p['key']=p.player.map(norm);a['key']=a.player.map(norm)
    p['minutes']=pd.to_numeric(p.minutes,errors='coerce');a['actual_minutes']=pd.to_numeric(a.actual_minutes,errors='coerce')
    x=p.merge(a[['key','actual_minutes']],on='key',how='inner')
    x=x[x.minutes.between(0,48)&x.actual_minutes.between(0,60)].copy()
    x['absolute_error']=(x.minutes-x.actual_minutes).abs();x['squared_error']=(x.minutes-x.actual_minutes)**2
    summary=x.groupby('source',as_index=False).agg(samples=('absolute_error','size'),mae=('absolute_error','mean'),mse=('squared_error','mean'))
    summary['rmse']=np.sqrt(summary.mse)
    summary=summary.drop(columns='mse').sort_values(['mae','samples'],ascending=[True,False])
    return x,summary

def scenario_projections(pool, changes):
    """changes: player,minutes_delta[,status]. Explicit scenario only; no claims of probability."""
    d=pool.copy();c=changes.copy()
    if not {'player','minutes_delta'}.issubset(c):raise ValueError('Scenario requires player,minutes_delta')
    c['key']=c.player.map(norm);d['key']=d.fanduel_name.map(norm)
    if c.key.duplicated().any():raise ValueError('Duplicate player in scenario')
    c['minutes_delta']=pd.to_numeric(c.minutes_delta,errors='coerce')
    if c.minutes_delta.isna().any():raise ValueError('Invalid minutes delta')
    d=d.merge(c[['key','minutes_delta']],on='key',how='left');d['minutes_delta']=d.minutes_delta.fillna(0)
    d['adjusted_minutes']=(d.adjusted_minutes+d.minutes_delta).clip(0,48)
    d['adjusted_fd_points']=d.fppm*d.adjusted_minutes
    d['scenario_changed']=d.minutes_delta.ne(0)
    return d.drop(columns=['key'])
