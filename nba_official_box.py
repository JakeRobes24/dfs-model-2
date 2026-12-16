"""Validation shared by NBA rotation research and post-slate official outcomes."""
from datetime import datetime
import re
from zoneinfo import ZoneInfo

from slate_import import player_key, team_code


ET = ZoneInfo('America/New_York')
FD_FIELDS = ('points', 'reboundsTotal', 'assists', 'steals', 'blocks', 'turnovers')
EXPLICIT_NONPARTICIPATION = re.compile(r'^(?:DNP|DND)\b', re.I)


def played_minutes(value, *, allow_zero=False):
    """Read explicit clock or ISO durations. Zero is meaningful only with separate absence evidence."""
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r'(\d{1,2}):(\d{2})', value)
    if match:
        whole, seconds = int(match[1]), int(match[2])
    else:
        match = re.fullmatch(r'PT(?:(\d{1,2})M)?(?:(\d{1,2}(?:\.\d{1,6})?)S)?', value)
        if not match or not any(match.groups()):
            return None
        whole, seconds = int(match[1] or 0), float(match[2] or 0)
    if seconds >= 60:
        return None
    minutes = whole + seconds / 60
    return minutes if 0 < minutes <= 60 or (allow_zero and minutes == 0) else None


def confirmed_dnp(player, *, inactive=False):
    stats = player.get('statistics') or {}
    clock = stats.get('minutes')
    flag = player.get('played')
    if flag is not None and (type(flag) not in (str, int) or str(flag) not in ('0', '1')):
        return False
    explicit = (inactive or str(flag) == '0'
                or player.get('status') == 'INACTIVE'
                or bool(EXPLICIT_NONPARTICIPATION.match(str(player.get('comment', '')))))
    return (explicit and str(flag) != '1'
            and (clock in ('', None) or played_minutes(clock, allow_zero=True) == 0)
            and all(field not in stats or (type(stats[field]) is int and stats[field] == 0)
                    for field in FD_FIELDS))


def player_identity(player):
    person = str(player.get('personId', ''))
    name = player_key(f"{player.get('firstName') or ''} {player.get('familyName') or ''}")
    if not re.fullmatch(r'[1-9]\d{0,12}', person) or not name:
        raise ValueError('Official box player identity is missing or malformed')
    return person, name


def _validate_team(club, duration):
    identities, active = {}, set()
    players = club['players']
    points, minute_sum = 0, 0.0
    for player in players:
        person, name = player_identity(player)
        if person in identities:
            raise ValueError('Duplicate official player identity in one team roster')
        identities[person] = name
        stats = player.get('statistics') or {}
        clock = stats.get('minutes')
        minutes = played_minutes(clock, allow_zero=True)
        values = [stats.get(field) for field in FD_FIELDS]
        flag = player.get('played')
        if flag is not None and (type(flag) not in (str, int) or str(flag) not in ('0', '1')):
            raise ValueError('Invalid official player participation flag')
        if minutes:
            if (player.get('played') in ('0', 0) or player.get('status') == 'INACTIVE'
                    or EXPLICIT_NONPARTICIPATION.match(str(player.get('comment', '')))):
                raise ValueError('Conflicting official player participation')
            if any(type(value) is not int or value < 0 for value in values):
                raise ValueError('Missing or invalid official player scoring counts')
            active.add(person)
            points += stats['points']
            minute_sum += minutes
        elif (player.get('played') in ('1', 1) or (clock not in ('', None) and minutes is None)
              or any(value is not None and (type(value) is not int or value != 0) for value in values)):
            raise ValueError('Missing or conflicting official player minutes')
    inactive_ids = set()
    for player in club.get('inactives', []):
        person, name = player_identity(player)
        if (person in inactive_ids or person in active or (person in identities and identities[person] != name)
                or not confirmed_dnp(player, inactive=True)):
            raise ValueError('Conflicting official inactive player identity')
        inactive_ids.add(person)
        identities[person] = name
    # Official per-player clocks can be rounded separately by up to one second each.
    if len(active) < 5 or abs(minute_sum - 5 * duration) * 60 > len(active) + 1e-6:
        raise ValueError('Official player minutes do not reconcile to complete team time')
    score = club.get('score')
    if type(score) is not int or score <= 0 or score != points:
        raise ValueError('Official player points do not reconcile to the final team score')
    periods = club.get('periods')
    if periods:
        period_scores = [row.get('score') for row in periods]
        if any(type(value) is not int or value < 0 for value in period_scores) or sum(period_scores) != score:
            raise ValueError('Official period scores do not reconcile to the final team score')
    return identities.keys(), score


def validate_final_box(game, day, game_id, away, home, *, schedule=None):
    """Require an exact, complete official final before history or actuals can use its rows."""
    if (not re.fullmatch(r'\d{10}', game_id) or str(game.get('gameId')) != game_id
            or game.get('gameStatus') != 3):
        raise ValueError('NBA box is not the requested official final')
    status = str(game.get('gameStatusText', '')).strip()
    subtype = str(game.get('gameSubtype', ''))
    if ((status and not re.fullmatch(r'Final(?:[/ ]\d*OT)?', status, re.I))
            or re.search(r'preview|simulat', subtype, re.I)):
        raise ValueError('NBA box does not report a real final')
    stamp = game.get('gameTimeUTC')
    tip = datetime.fromisoformat(stamp.replace('Z', '+00:00')) if isinstance(stamp, str) else None
    if tip is None or tip.tzinfo is None or tip.astimezone(ET).date() != day:
        raise ValueError('Official box date does not match the requested ET date')
    code = game.get('gameCode')
    if code and (not isinstance(code, str) or not code.startswith(f'{day:%Y%m%d}/')):
        raise ValueError('Official box game code disagrees with the requested ET date')
    period, regular = game.get('period'), game.get('regulationPeriods', 4)
    if type(regular) is not int or regular != 4 or type(period) is not int or period < regular:
        raise ValueError('Official NBA final does not identify a complete regulation or overtime period')
    if game.get('gameClock') not in (None, '') and played_minutes(game['gameClock'], allow_zero=True) != 0:
        raise ValueError('Official final NBA clock has not expired')
    team_ids, scores, players = set(), [], set()
    for side, expected in (('awayTeam', away), ('homeTeam', home)):
        team = game[side]
        team_id = team.get('teamId')
        if (not expected or team_code(team.get('teamTricode', '')) != expected
                or type(team_id) is not int or team_id <= 0 or team_id in team_ids):
            raise ValueError('Official box team identity does not match')
        team_ids.add(team_id)
        if schedule is not None:
            scheduled = schedule[side]
            if any(scheduled.get(field) not in (None, team.get(field)) for field in ('score', 'teamId')):
                raise ValueError('Official box team or final score conflicts with the dated league schedule')
        identities, score = _validate_team(team, 48 + 5 * (period - regular))
        if players.intersection(identities):
            raise ValueError('Official player identity appears for both teams')
        players.update(identities)
        scores.append(score)
    if away == home or scores[0] == scores[1]:
        raise ValueError('Official NBA final requires two teams and a winner')
