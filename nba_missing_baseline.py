"""Evidence-gated forecasts for NBA contest players without a usable DAILY baseline."""
from datetime import date, timedelta
from statistics import median
import json
import math
import re

import numpy as np
import pandas as pd

from evidence import independent_forecasts, publication_times, source_family, unconditional_mask


METHOD_VERSION = 'nba-missing-baseline-v1'
POINT_SPREAD = 5
RELATIVE_SPREAD = .25
MINUTE_SPREAD = 4
BOX_WEIGHTS = {'points': 1, 'reboundsTotal': 1.2, 'assists': 1.5, 'steals': 3, 'blocks': 3, 'turnovers': -1}
BOX_URL = re.compile(r'https://www\.nba\.com/game/[a-z0-9-]+-(\d{10})/box-score')


def usable_daily(frame):
    points = pd.to_numeric(frame.projected_fd_points, errors='coerce')
    minutes = pd.to_numeric(frame.projected_minutes, errors='coerce')
    return (np.isfinite(points) & points.gt(0) & minutes.gt(0) & minutes.le(48)).fillna(False)


def dated_unconditional(frame, as_of):
    """Only an explicit forecast basis, publication and retrieval can replace DAILY."""
    if frame.empty or not {'published_at', 'retrieved_at', 'projection_basis'} <= set(frame):
        return frame.iloc[:0]
    published = publication_times(frame.published_at)
    retrieved = publication_times(frame.retrieved_at)
    as_of = pd.Timestamp(as_of)
    return frame.loc[unconditional_mask(frame) & published.between(as_of - pd.Timedelta(hours=6), as_of)
                     & retrieved.ge(published) & retrieved.le(as_of)]


def official_rate_samples(logs):
    """Retain dated, exact-ID final NBA box inputs for scoring and checkpoint replay."""
    samples = []
    for row in logs:
        url = BOX_URL.fullmatch(str(row.get('source', '')))
        game = str(row.get('game_id', ''))
        if not url or url[1] != game or row.get('effective_basis') != 'verified_final_observation':
            continue
        minutes = pd.to_numeric(row.get('minutes'), errors='coerce')
        counts = [pd.to_numeric(row.get(key), errors='coerce') for key in BOX_WEIGHTS]
        if not (8 <= minutes <= 60 and all(0 <= value <= 150 and value == int(value) for value in counts)):
            continue
        samples.append(dict(game_id=game, day=row['game_date'].isoformat(), minutes=float(minutes),
                            fd=float(sum(value * weight for value, weight in zip(counts, BOX_WEIGHTS.values()))),
                            source=row['source'], fetched=row.get('retrieved_at'),
                            started=row.get('started'), nba_id=str(row['nba_id'])))
    return json.dumps(samples, sort_keys=True)


def _history(raw, as_of, role):
    if not isinstance(raw, str):
        return []
    samples = json.loads(raw)
    slate_day = as_of.tz_convert('America/New_York').date()
    accepted = {}
    conflicted = set()
    for item in samples:
        day = date.fromisoformat(item['day'])
        stamp = item.get('fetched')
        fetched = pd.Timestamp(stamp) if stamp else pd.NaT
        if (not slate_day - timedelta(days=21) <= day < slate_day or pd.isna(fetched)
                or fetched.tzinfo is None or not day <= fetched.tz_convert('America/New_York').date()
                or fetched > as_of or (role in {'starter', 'bench'} and item.get('started') is not (role == 'starter'))):
            continue
        if day in accepted and accepted[day] != item:
            conflicted.add(day)
        accepted[day] = item
    valid = [accepted[day] for day in sorted(set(accepted) - conflicted)[-5:]]
    return valid if len(valid) >= 3 and len({item['nba_id'] for item in valid}) == 1 else []


def _workload(records, as_of, cutoffs):
    frame = dated_unconditional(pd.DataFrame(records), as_of)
    if frame.empty:
        return {}, set()
    family = frame.source.map(source_family)
    if 'registered_review_family' in frame:
        from nba_registered_provider import family_for_provider_url

        verified = frame.source.map(family_for_provider_url)
        reviewed = frame.get('registered_review', pd.Series(index=frame.index, dtype=object)).map(lambda value: isinstance(value, dict))
        family = family.mask(reviewed & verified.eq(frame.registered_review_family), verified)
    frame = frame.assign(family=family,
                         time=publication_times(frame.published_at),
                         minutes=pd.to_numeric(frame.minutes, errors='coerce'))
    if not cutoffs.empty:
        boundary = frame.fanduel_id.map(cutoffs)
        frame = frame.loc[boundary.isna() | frame.time.ge(boundary)]
    frame = frame.loc[frame.family.notna() & frame.minutes.between(0, 48)]
    keys = ['fanduel_id', 'family']
    frame = frame.loc[frame.time.eq(frame.groupby(keys).time.transform('max'))].drop_duplicates(keys + ['minutes'])
    conflicts = set(frame.loc[frame.duplicated(keys, keep=False), 'fanduel_id'])
    frame = frame.loc[~frame.fanduel_id.isin(conflicts)]
    frame, overlapping = independent_forecasts(frame, 'fanduel_id', 'minutes')
    conflicts.update(overlapping)
    frames = {}
    for player, group in frame.groupby('fanduel_id'):
        minutes = group.minutes
        if minutes.min() <= 0 or minutes.max() - minutes.min() > MINUTE_SPREAD:
            conflicts.add(player)
        frames[player] = group[['source', 'family', 'minutes', 'published_at', 'retrieved_at']].to_dict('records')
    return frames, conflicts


def apply_missing_baseline(scored, points, minute_records, as_of, cutoffs):
    """Set solver inputs only on missing DAILY rows, with exact evidence or an abstention reason."""
    as_of = pd.Timestamp(as_of)
    scored['daily_baseline_usable'] = usable_daily(scored)
    scored['fallback_projection_applied'] = False
    scored['fallback_fd_points'] = np.nan
    scored['fallback_method'] = ''
    scored['fallback_reason'] = ''
    scored['fallback_inputs_json'] = ''
    missing = scored.loc[~scored.daily_baseline_usable]
    if missing.empty:
        return scored
    minute_records = list(minute_records)
    for player, row in points.iterrows():
        if pd.notna(row.inputs_json):
            for item in json.loads(row.inputs_json):
                if item['paired_minutes'] is not None:
                    minute_records.append(dict(item, fanduel_id=player, minutes=item['paired_minutes']))
    minutes_by_id, minute_conflicts = _workload(minute_records, as_of, cutoffs)
    for row in missing.itertuples():
        player, index = row.fanduel_id, row.Index
        point = points.loc[player] if player in points.index else {}
        source_rows = json.loads(point.get('inputs_json', '[]')) if pd.notna(point.get('inputs_json')) else []
        minute_rows = minutes_by_id.get(player, [])
        minute_votes = [item['minutes'] for item in minute_rows]
        workload = median(minute_votes) if len(minute_votes) >= 2 else None
        role = row.prelock_starter
        last_news = cutoffs.get(player)
        sample = _history(getattr(row, 'fallback_rate_history_json', None), as_of, role)
        historical_rate = (sum(item['fd'] for item in sample) / sum(item['minutes'] for item in sample)) if sample else None
        if workload is None and sample and last_news is None:
            recent = median(item['minutes'] for item in sample)
            if len(minute_votes) == 1 and abs(minute_votes[0] - recent) <= MINUTE_SPREAD:
                workload = minute_votes[0]
        reason = 'Needs two agreeing point families or verified minutes and recent production'
        method, forecast = '', None
        unavailable = (not row.eligible or row.prelock_status in {'out', 'inactive', 'suspended', 'doubtful', 'questionable'}
                       or (str(row.injury_flag).upper() in {'O', 'OUT', 'D', 'Q', 'GTD'}
                           and row.prelock_status not in {'available', 'probable'}))
        conflict = (point.get('conflicted', False) or player in minute_conflicts
                    or (len(source_rows) >= 2 and (min(item['points'] for item in source_rows) <= 0
                        or point.spread >= min(POINT_SPREAD, RELATIVE_SPREAD * point.points))))
        if unavailable:
            reason = 'Availability or eligibility hold'
        elif conflict or 'Conflicting official starter' in row.prelock_change:
            reason = 'Conflicting current numerical or role evidence'
        elif len(source_rows) >= 2:
            method, forecast = 'independent_points', float(point.points)
        elif len(minute_votes) >= 2 and historical_rate is not None and 0 < historical_rate <= 5:
            estimate = workload * historical_rate
            if source_rows and abs(estimate - point.points) >= min(POINT_SPREAD, RELATIVE_SPREAD * estimate):
                reason = 'Current points disagree with expected minutes and historical production'
            elif 0 < estimate <= 150:
                method, forecast = 'reviewed_minutes_times_historical_rate', estimate
        evidence = dict(version=METHOD_VERSION, points=source_rows, minutes=minute_rows,
                        historical_boxes=sample, official_cutoff=last_news.isoformat() if pd.notna(last_news) else None,
                        starter=role, status=row.prelock_status, role=row.prelock_role)
        scored.at[index, 'fallback_inputs_json'] = json.dumps(evidence, default=str, allow_nan=False, sort_keys=True)
        if forecast is None or not math.isfinite(forecast):
            if row.eligible and pd.notna(row.adjusted_fd_points) and row.adjusted_fd_points > 0:
                scored.at[index, 'adjusted_fd_points'] = np.nan
            scored.at[index, 'fallback_reason'] = reason
            scored.at[index, 'projection_method'] = 'No usable DAILY or verified fallback'
            continue
        scored.loc[index, ['fallback_fd_points', 'adjusted_fd_points']] = forecast
        scored.at[index, 'fallback_projection_applied'] = True
        scored.at[index, 'fallback_method'] = method
        scored.at[index, 'fallback_reason'] = ('Corroborated current points; expected minutes unresolved' if workload is None
                                               else 'Corroborated independent projection')
        scored.at[index, 'confidence'] = 'medium' if workload is not None and method == 'independent_points' else 'low'
        scored.at[index, 'projection_method'] = ('Fallback: agreeing independent FD forecasts' if method == 'independent_points'
                                                 else 'Fallback: verified minutes × historical FD per minute')
        scored.at[index, 'projection_warning'] = ('Fallback uses independent forecasts; verify before entry'
                                                   if workload is not None else 'Fallback has points only; simulation needs workload')
        scored.at[index, 'adjusted_minutes'] = workload if workload is not None else np.nan
        scored.at[index, 'minutes_method'] = 'fallback_reviewed_minutes' if workload is not None else 'fallback_minutes_unresolved'
    return scored


def apply_reviewed_missing_baseline(scored, index, chosen, observations, as_of, cutoffs):
    """Apply an experimental, explicitly reviewed points estimate with verified workload."""
    from nba_numerical_agreement import review_missing_workload

    player = scored.loc[index]
    last_news = cutoffs.get(player.fanduel_id)
    single = chosen.get('gap_role_review') is True
    if single and player.prelock_status != 'available':
        return 'Single-source missing DAILY requires explicit current availability'
    estimates, workload_reason = review_missing_workload(observations['minutes'], gap_role_review=single)
    if not estimates:
        return workload_reason
    if single:
        from provider_identity import forecast_lineage_keys
        target_keys = forecast_lineage_keys(chosen['votes'][0])
        estimates = [row for row in estimates if not target_keys.intersection(forecast_lineage_keys(row))]
        if not estimates:
            return 'Single-source missing DAILY needs distinct original workload lineage'
    minutes = [row['value'] for row in estimates]
    samples = _history(player.get('fallback_rate_history_json'), pd.Timestamp(as_of), player.prelock_starter)
    if len(minutes) == 1 and not single:
        if pd.notna(last_news) or not samples or abs(minutes[0] - median(item['minutes'] for item in samples)) > MINUTE_SPREAD:
            return 'Needs independent current workload corroboration or matching recent official minutes'
    elif max(minutes) - min(minutes) > MINUTE_SPREAD:
        return 'Conflicting reviewed workload for missing DAILY'
    workload = median(minutes)
    established_minutes = player.minutes_method in {'fallback_reviewed_minutes', 'prelock_independent_consensus'}
    if established_minutes and pd.notna(player.adjusted_minutes) and abs(player.adjusted_minutes - workload) > MINUTE_SPREAD:
        return 'Reviewed and established workload estimates disagree'
    method = 'reviewed_published_projection' if chosen['published_projection'] else 'reviewed_expected_mean'
    reason = 'Reviewed independent forecast consensus and corroborated current workload'
    if single:
        method = 'reviewed_single_forecast_workload'
        reason = 'Candidate single published projection with separately reviewed independent current workload'
    scored.loc[index, ['fallback_fd_points', 'adjusted_fd_points', 'adjusted_minutes']] = [chosen['estimate'], chosen['estimate'], workload]
    scored.at[index, 'fallback_projection_applied'] = True
    scored.at[index, 'fallback_method'] = method
    scored.at[index, 'fallback_reason'] = reason
    scored.at[index, 'fallback_inputs_json'] = json.dumps(dict(version=METHOD_VERSION, points=chosen['votes'],
        minutes=estimates, historical_boxes=samples if len(minutes) == 1 and not single else [],
        official_cutoff=last_news.isoformat() if pd.notna(last_news) else None,
        status=player.prelock_status, starter=player.prelock_starter, role=player.prelock_role), sort_keys=True)
    scored.at[index, 'projection_method'] = 'Fallback: reviewed published FD projections' if chosen['published_projection'] else 'Fallback: reviewed independent expected FD points'
    scored.at[index, 'projection_warning'] = 'Reviewed missing-DAILY projection; confirm availability before entry'
    scored.at[index, 'minutes_method'] = 'fallback_reviewed_minutes'
    scored.at[index, 'confidence'] = 'low' if single else 'medium'
    return reason
