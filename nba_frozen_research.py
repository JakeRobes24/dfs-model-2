"""Restore source observations for a specific original NBA upload pair before scoring."""
from datetime import date
from hashlib import sha256
import json

import pandas as pd

from evidence import publication_times, unconditional_mask
from slate_import import game_code, matchup_key, team_code
from model import norm
from slate_research import POINT_SOURCE_GROUPS, PROPSIMS, ROTOGRINDERS, historical_context, match_public


def restore_research(raw, pool, contest, daily, slate, as_of):
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError('Research file exceeds 8 MiB.')
    data = json.loads(raw)
    if (data['contest_sha256'], data['daily_sha256'], data['slate_date']) != (
            sha256(contest).hexdigest(), sha256(daily).hexdigest(), slate.isoformat()):
        raise ValueError('Research belongs to a different slate or original CSV pair.')
    review = pd.DataFrame(data['full_pool'])
    if review.fanduel_id.duplicated().any() or set(review.fanduel_id) != set(pool.fanduel_id):
        raise ValueError('Research must account for each original contest ID exactly once.')
    identities = pool.set_index('fanduel_id')
    original = identities.loc[review.fanduel_id]
    if (not review.team.map(team_code).eq(review.fanduel_id.map(identities.team)).all()
            or review.game.map(game_code).map(matchup_key).tolist() != original.game.map(matchup_key).tolist()
            or review.player.map(norm).tolist() != original.fanduel_name.map(norm).tolist()
            or pd.to_numeric(review.salary, errors='coerce').tolist() != original.salary.tolist()):
        raise ValueError('Research player, team, game or salary disagrees with the original contest.')
    logs = pd.DataFrame(data['history'])
    if not logs.empty:
        if (logs.duplicated(['fanduel_id', 'day']).any() or
                not logs.team.map(team_code).eq(logs.fanduel_id.map(identities.team)).all() or
                not logs.day.map(date.fromisoformat).lt(slate).all()):
            raise ValueError('Historical player, team or game date failed verification.')
        logs = logs.assign(slate_date=logs.day, name=logs.fanduel_id.map(identities.fanduel_name),
                           actual_minutes=pd.to_numeric(logs.minutes, errors='raise'))
        logs = logs.loc[logs.played.eq(True)]
    history = historical_context(pool, logs, [], slate)
    points, notes = [], []
    candidates = [dict(row, submitted_id=row.get('fanduel_id')) for row in data['providers']
                  if (row.get('source') in POINT_SOURCE_GROUPS and row.get('projection_basis') == 'unconditional'
                      and row.get('fallback_basis_attested') is not False)]
    providers = match_public(pool, candidates)
    for row, unconditional in zip(providers, unconditional_mask(pd.DataFrame(providers)), strict=True):
        if not unconditional or row.pop('submitted_id') not in (None, row['fanduel_id']):
            continue
        stamps = publication_times(pd.Series([row.get('published_at'), row.get('retrieved_at')]))
        if stamps.isna().any() or not stamps[0] <= stamps[1] <= as_of:
            continue
        points.append(dict(row, observed_at=row['published_at']))
        if row['source'] in (PROPSIMS, ROTOGRINDERS) and row.get('paired_minutes') is not None:
            notes.append(dict(row, observed_at=row['published_at'], minutes=row['paired_minutes'],
                              official=False, status='', starter='', role='',
                              independent_group=POINT_SOURCE_GROUPS[row['source']]))
    for row in data['official']:
        if row['fanduel_id'] not in identities.index:
            raise ValueError('Official report includes an unknown contest ID.')
        # Frozen status inputs carry official availability only. Provider evidence uses the separate path above.
        if (row.get('official') is not True or row.get('independent_group') != 'nba'
                or not str(row.get('source', '')).startswith('https://ak-static.cms.nba.com/referee/injury/Injury-Report_')
                or row.get('minutes') not in (None, '') or row.get('starter') or row.get('role')):
            raise ValueError('Invalid frozen official availability record.')
        if row.get('retrieved_at'):
            times = publication_times(pd.Series([row['observed_at'], row['retrieved_at']]))
            if times.isna().any() or not times[0] <= times[1] <= as_of:
                continue
        notes.append(row)
    return history, notes, points, review


def combine_history(live, frozen):
    if frozen.empty:
        return live
    if live.empty:
        return frozen
    combined = (pd.concat([frozen, live], ignore_index=True)
                .sort_values(['history_latest', 'history_games'], kind='stable')
                .drop_duplicates('player', keep='last').copy())
    rate_column = 'fallback_rate_history_json'
    if rate_column in live:
        rate_samples = combined.player.map(live.set_index('player')[rate_column])
        missing = combined[rate_column].fillna('[]').eq('[]')
        combined.loc[missing & rate_samples.notna(), rate_column] = rate_samples
    return combined


def mark_conditional_pool(scored, include_questionable=False):
    """Keep reported status and point forecasts intact in both operator scenarios."""
    return scored.assign(questionable_hold=scored.prelock_status.eq('questionable') & (not include_questionable))
