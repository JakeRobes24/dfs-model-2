"""Official NBA pre-tip lineup observations from the dated, scoped live box."""
from collections import Counter
from datetime import datetime, timedelta
from functools import partial
from hashlib import sha256
import re

from execution_budget import acquired, acquire_sources
from nba_distribution_review import timestamp
from nba_official_box import ET, played_minutes, player_identity
from slate_import import matchup_key, team_code


MAX_PRETIP = timedelta(minutes=15)


def _box_source(game_id, matchup):
    from slate_research import NBA_WEB

    away, home = matchup.lower().split('@')
    return f'{NBA_WEB}/game/{away}-vs-{home}-{game_id}/box-score'

def league_starter(row):
    """Identify an observation from this exact official adapter for the coverage audit."""
    gid = str(row.get('game_id', ''))
    matchup = str(row.get('game', ''))
    return (bool(re.fullmatch(r'[A-Z]{2,3}@[A-Z]{2,3}', matchup)) and bool(re.fullmatch(r'\d{10}', gid))
            and row.get('source') == _box_source(gid, matchup)
            and row.get('independent_group') == 'nba' and row.get('starter_origin') == 'nba_live_box'
            and bool(re.fullmatch(r'[0-9a-f]{64}', str(row.get('capture_sha256', '')))))


def _teams(entry):
    return tuple(team_code((entry.get(side) or {}).get('teamTricode', ''))
                 for side in ('awayTeam', 'homeTeam'))


def _scheduled(schedule, games, checked_at, slate):
    scope = {matchup_key(game) for game in games}
    matchups = Counter(matchup_key('@'.join(_teams(entry))) for entry in schedule)
    numbers = Counter(str(entry.get('gameId')) for entry in schedule)
    for entry in schedule:
        away, home = _teams(entry)
        game = matchup_key(f'{away}@{home}')
        game_id = str(entry.get('gameId', ''))
        tip = timestamp(entry.get('gameTimeUtc'))
        if (game in scope and away and home and away != home
                and matchups[game] == numbers[game_id] == 1 and re.fullmatch(r'\d{10}', game_id)
                and str(entry.get('gameStatus')) == '1' and not entry.get('actualStartTimeUTC')
                and tip is not None and tip.tz_convert(ET).date() == slate
                and checked_at < tip <= checked_at + MAX_PRETIP):
            yield entry, game_id, f'{away}@{home}', tip


def starter_window(schedule, games, checked_at, slate):
    """Return the exact open contests near tip that are safe to check."""
    checked = timestamp(checked_at)
    if checked is None or checked.tz_convert(ET).date() != slate:
        return set()
    return {matchup_key(game) for _, _, game, _ in _scheduled(schedule, games, checked, slate)}


def _team_players(club, team):
    starters, ids = [], set()
    inactive = {player_identity(row)[0] for row in club.get('inactives', [])}
    for row in club.get('players', []):
        person, normalized_name = player_identity(row)
        if person in ids:
            raise ValueError('Duplicate player identity in the live box')
        ids.add(person)
        clock = (row.get('statistics') or {}).get('minutes')
        if str(row.get('played')) == '1' or played_minutes(clock):
            raise ValueError('The live box already records playing time')
        flag = row.get('starter')
        if flag is not None and str(flag) not in ('', '0', '1'):
            raise ValueError('Malformed official starter flag')
        if str(flag) == '1':
            if person in inactive or str(row.get('status', '')).strip().upper() == 'INACTIVE':
                raise ValueError('Official starter conflicted with an inactive identity')
            name = f"{row.get('firstName') or ''} {row.get('familyName') or ''}".strip()
            starters.append((person, normalized_name, name))
    if len(starters) != 5 or len({name for _, name, _ in starters}) != 5:
        return [], ids | inactive
    return [(team, person, name) for person, _, name in starters], ids | inactive


def _parse(raw, entry, game_id, matchup, tip, requested_at, retrieved_at, slate):
    from slate_research import decode_nba_page

    game = decode_nba_page(raw)['game']
    box_tip = timestamp(game.get('gameTimeUTC'))
    game_code = game.get('gameCode')
    period = game.get('period')
    live_clock = game.get('gameClock')
    if (str(game.get('gameId')) != game_id or str(game.get('gameStatus')) != '1'
            or game.get('actualStartTimeUTC') or box_tip != tip
            or not requested_at <= retrieved_at < tip
            or (game_code is not None and not str(game_code).startswith(f'{slate:%Y%m%d}/'))
            or period not in (0, None)
            or (live_clock not in ('', None) and played_minutes(live_clock, allow_zero=True) != 0)
            or re.search(r'final|postpon|cancel|delay|suspend|simulat', str(game.get('gameStatusText', '')), re.I)
            or re.search(r'preview|simulat', str(game.get('gameSubtype', '')), re.I)):
        raise ValueError('The league box did not identify the requested unstarted game')
    schedule_teams = _teams(entry)
    if _teams(game) != schedule_teams:
        raise ValueError('Live box away and home teams disagree with the dated schedule')

    players, numbers, team_ids = [], set(), set()
    for side, team in zip(('awayTeam', 'homeTeam'), schedule_teams):
        club = game[side]
        team_id = club.get('teamId')
        if (type(team_id) is not int or team_id <= 0 or team_id in team_ids
                or entry[side].get('teamId') not in (None, team_id) or club.get('score') not in (0, None)):
            raise ValueError('Live box team IDs or pre-tip scores could not be verified')
        team_ids.add(team_id)
        starters, identities = _team_players(club, team)
        if numbers.intersection(identities):
            raise ValueError('An NBA player ID appeared for both teams')
        numbers.update(identities)
        players.extend(starters)

    digest = sha256(raw).hexdigest()
    observed = retrieved_at.isoformat()
    return [dict(player=name, team=team, game=matchup, game_id=game_id, slate_date=slate.isoformat(),
                 nba_id=person, source=_box_source(game_id, matchup), independent_group='nba',
                 requested_at=requested_at.isoformat(), observed_at=observed, retrieved_at=observed,
                 published_at=None, capture_sha256=digest, starter_origin='nba_live_box',
                 official=True, status='', starter='starter', role='', minutes=None)
            for team, person, name in players]


def official_starter_research(slate, schedule, games, checked_at, *, load=None, clock=None):
    """Fetch only uniquely scheduled contest games in their final 15 minutes.

    Recognize complete, explicit starter fives without claiming bench status,
    inactivity, forecast minutes or a provider publication time. Use the actual
    response completion timestamp, including when a response crosses tip.
    """
    from slate_research import fetch_paired_provider, public_source_failure

    checked = timestamp(checked_at)
    if checked is None or checked.tz_convert(ET).date() != slate:
        return [], 'Not checked outside the exact slate date'
    scheduled = list(_scheduled(schedule, games, checked, slate))
    if not scheduled:
        return [], 'No uniquely scheduled contest games in the final 15 minutes'
    load = load or fetch_paired_provider
    clock = clock or (lambda: datetime.now(ET))

    def one(item):
        entry, game_id, matchup, tip = item
        try:
            requested = timestamp(clock())
            if requested is None or not checked <= requested < tip:
                return [], f'{matchup}: request after tip or inconsistent clock'
            raw = load(_box_source(game_id, matchup))
            received = timestamp(clock())
            if received is None:
                raise ValueError('Missing live box observation clock')
            rows = _parse(raw, entry, game_id, matchup, tip, requested, received, slate)
            return rows, f'{matchup}: {len(rows) // 5}/2 explicit starter fives'
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            return [], f'{matchup}: {public_source_failure(error)}'

    futures = acquire_sources([partial(one, item) for item in scheduled], workers=4)
    results = [acquired(future) if future is not None else
               ([], f'{item[2]}: acquisition budget expired') for item, future in zip(scheduled, futures)]
    return [row for rows, _ in results for row in rows], ' · '.join(detail for _, detail in results)
