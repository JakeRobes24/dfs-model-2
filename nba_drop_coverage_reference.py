"""Parse the documented public JSON preview without assuming forecast basis."""

from collections import defaultdict
import json

from nba_distribution_review import bounded, timestamp
from slate_import import NBA_TEAMS, player_key, team_code

URL = 'https://thedropcoverage.com/data/projections.json'
COMPONENTS = {'PTS': 'reference_pts', 'REB': 'reference_rebounds', 'AST': 'reference_assists',
              '3PM': 'reference_three_pointers_made', 'STL': 'reference_steals',
              'BLK': 'reference_blocks', 'TOV': 'reference_turnovers'}


_TEAM_NAMES = dict(entry.split(':', 1) for entry in NBA_TEAMS.split(';'))


def _club_labels(code, club):
    name = _TEAM_NAMES[code]
    nickname = club.get('teamName')
    city = club.get('teamCity')
    if not city and isinstance(nickname, str) and name.endswith(' ' + nickname):
        city = name[:-(len(nickname) + 1)]
    return {code.casefold(), name.casefold()} | ({city.strip().casefold()} if isinstance(city, str) and city.strip() else set())


def drop_coverage_reference(raw, slate, observed, schedule):
    """Bind the free game's published components to a unique upcoming matchup."""
    when = timestamp(observed)
    payload = json.loads(raw)
    if (when is None or when.tz_convert('America/New_York').date() != slate
            or payload.get('slate_date') != slate.isoformat()):
        raise ValueError('Drop Coverage slate date does not match the observation')
    free_game = payload.get('free_game')
    if not isinstance(free_game, str) or not free_game.strip() or not isinstance(payload.get('rows'), list):
        raise ValueError('Drop Coverage public preview format unavailable')

    games = []
    for game in schedule:
        tip = timestamp(game.get('gameTimeUtc'))
        if (tip is None or tip <= when or tip.tz_convert('America/New_York').date() != slate
                or game.get('gameStatus') not in (None, 1, '1')):
            continue
        away, home = (game[side] for side in ('awayTeam', 'homeTeam'))
        away_code, home_code = (team_code(team.get('teamTricode', '')) for team in (away, home))
        if away_code and home_code and away_code != home_code:
            games.append((away_code, home_code, _club_labels(away_code, away), _club_labels(home_code, home)))

    rows = defaultdict(list)
    for record in payload['rows']:
        if not isinstance(record, dict) or record.get('game') != free_game:
            continue
        player, team, opponent = (record.get(k) for k in ('player', 'team', 'opp'))
        if not all(isinstance(value, str) and value.strip() for value in (player, team, opponent)):
            continue
        a, b = team.strip().casefold(), opponent.strip().casefold()
        matches = [(f'{away}@{home}', away if a in visitors else home)
                   for away, home, visitors, hosts in games
                   if (a in visitors and b in hosts) or (a in hosts and b in visitors)]
        provider_id = record.get('player_id')
        if len(matches) != 1 or type(provider_id) is not int or not player_key(player):
            continue
        matchup, club = matches[0]
        rows[player.strip(), club, matchup, provider_id].append(record)

    references = []
    for (player, club, matchup, provider_id), records in rows.items():
        minutes = {value for record in records if (value := bounded(record.get('minutes'), 0, 48)) is not None}
        if len(minutes) != 1:
            continue
        values = defaultdict(set)
        for record in records:
            name = COMPONENTS.get(record.get('stat'))
            projection = bounded(record.get('proj'), 0, 150)
            if name and projection is not None:
                values[name].add(projection)
        references.append(dict(player=player, team=club, game=matchup, provider_player_id=provider_id,
                               reference_minutes=minutes.pop(),
                               **{name: matches.pop() for name, matches in values.items() if len(matches) == 1}))
    if not references:
        raise ValueError('No verified public Drop Coverage preview rows for the contest games')
    return references
