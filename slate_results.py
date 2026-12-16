"""Compare an archived contest pool with final NBA box scores."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from cross_slate_identity import nba_roster_key
from model import norm
from nba_distribution_review import timestamp
from slate_import import contest_player_keys, game_code, matchup_key, player_key, team_code
from nba_official_box import confirmed_dnp, played_minutes, player_identity
from slate_research import ET, GAME_ID, final_schedule_entries, games_for_date, load_final_box

SCORE_WEIGHTS = {'points': 10, 'reboundsTotal': 12, 'assists': 15, 'steals': 30,
                 'blocks': 30, 'turnovers': -10}
VERIFIED_ABSENCES = {
    ('2026-11-18', 'CLE/MEM', 'CLE', 'rileyminix'):
        'https://www.nba.com/cavaliers/news/releases-zack-austin-261118',
}
# These source-name variants were confirmed in the saved November 18 identity audit.
BOX_NAME_ALIASES = {
    'michaelporterjr': 'michaelporter', 'treymurphyiii': 'treymurphy',
    'jabarismithjr': 'jabarismith', 'wendellcarterjr': 'wendellcarter',
    'jaimejaquezjr': 'jaimejaquez', 'kellyoubrejr': 'kellyoubre',
    'bobbyportisjr': 'bobbyportis', 'derecklivelyii': 'derecklively',
    'craigporterjr': 'craigporter', 'mikelbrownjr': 'mikelbrown',
    'walterclaytonjr': 'walterclayton', 'ronaldhollandii': 'ronhollandii',
    'morezjohnsonjr': 'morezjohnson', 'jaronpierrejr': 'jaronpierre',
    'garytrentjr': 'garytrent', 'larrynancejr': 'larrynance',
    'garypaytonii': 'garypayton', 'kevinmccullarjr': 'kevinmccullar',
    'labaronphilonjr': 'labaronphilon', 'scottypippenjr': 'scottypippen',
    'jimmybutleriii': 'jimmybutler', 'ernestudehjr': 'ernestudeh',
    'timhardawayjr': 'timhardaway',
}
SOURCE_ERRORS = (OSError, ValueError, TypeError, AttributeError, KeyError)


def result_name(name):
    return BOX_NAME_ALIASES.get(norm(name), player_key(name))


def game_matchup(game):
    return '@'.join(team_code(game[side]['teamTricode']) for side in ('awayTeam', 'homeTeam'))


def collect_final_boxes(day, matchups, *, load_page=None):
    """Use the dated league schedule and verify identity again on each final box."""
    entries = games_for_date(day) if load_page is None else games_for_date(day, load_page=load_page)
    candidates = [row for row in final_schedule_entries(entries)
                  if matchup_key(f'{row[1]}@{row[2]}') in matchups]

    def fetch_box(item):
        game_id, away, home, entry = item
        try:
            return load_final_box(day, game_id, away, home, schedule=entry, load_page=load_page)
        except SOURCE_ERRORS:
            return None

    with ThreadPoolExecutor(max_workers=8) as workers:
        return [box for box in workers.map(fetch_box, candidates) if box is not None]


def nba_outcomes(boxes):
    results = defaultdict(dict)
    verified_games = set()
    for game, source in boxes:
        matchup = matchup_key(game_matchup(game))
        verified_games.add(matchup)
        for side in ('awayTeam', 'homeTeam'):
            club = game[side]
            team = team_code(club['teamTricode'])
            players = [(row, False) for row in club.get('players', [])]
            players += [(row, True) for row in club.get('inactives', [])]
            for row, inactive in players:
                name = ' '.join(filter(None, (row.get('firstName'), row.get('familyName'))))
                try:
                    person, _ = player_identity(row)
                except ValueError:
                    continue
                stats = row.get('statistics') or {}
                minutes = played_minutes(stats.get('minutes'))
                values = [stats.get(field) for field in SCORE_WEIGHTS]
                if (minutes is not None and (not inactive and row.get('played') not in ('0', 0)
                        and row.get('status') != 'INACTIVE')
                        and all(type(value) is int and value >= 0 for value in values)):
                    points = sum(value * weight for value, weight in zip(values, SCORE_WEIGHTS.values())) / 10
                    outcome = ('Played', minutes, points, source, *(stats[key] for key in SCORE_WEIGHTS))
                elif confirmed_dnp(row, inactive=inactive):
                    outcome = ('Did not play', None, None, source, *([None]*len(SCORE_WEIGHTS)))
                else:
                    outcome = ('Needs review', None, None, source, *([None]*len(SCORE_WEIGHTS)))
                key = (matchup, team, result_name(name))
                existing = results[key].get(person)
                if existing is None or (existing[0] != 'Played' and outcome[0] != 'Needs review'):
                    results[key][person] = outcome
    return results, verified_games


def _scoped_finals(day, boxes):
    """Keep one dated NBA game ID per contest matchup, including during offline replay."""
    by_matchup = defaultdict(list)
    by_id = Counter()
    for game, source in boxes:
        game_id = str(game.get('gameId', ''))
        tip = timestamp(game.get('gameTimeUTC'))
        matchup = matchup_key(game_code(game_matchup(game)))
        if (game.get('gameStatus') == 3 and GAME_ID.fullmatch(game_id) and matchup
                and tip is not None and tip.tz_convert(ET).date() == day
                and isinstance(source, str) and source.strip()):
            by_matchup[matchup].append((game, source))
            by_id[game_id] += 1
    return {matchup: candidates[0] for matchup, candidates in by_matchup.items()
            if len(candidates) == 1 and by_id[str(candidates[0][0]['gameId'])] == 1}


def compare_results(pool, day, boxes, prior_scores):
    scoped = _scoped_finals(day, boxes)
    outcomes, finals = nba_outcomes(scoped.values())
    identities = [{nba_roster_key(result_name(name), row.team, row.game)
                   for name in contest_player_keys(row.fanduel_name, row.fanduel_id, team=row.team, game=row.game)} - {None}
                  for row in pool.itertuples()]
    counts = Counter(key for keys in identities for key in keys)
    matched = [{(person, outcome) for key in keys for person, outcome in outcomes.get(key, {}).items()}
               for keys in identities]
    # A provider ID may be reused on different slate dates. On this slate it
    # must identify a single FanDuel row across all teams and matchups.
    person_counts = Counter(person for candidates in matched for person in {pid for pid, _ in candidates})
    comparisons = []
    crosswalk = []
    for row, keys, candidates in zip(pool.itertuples(), identities, matched, strict=True):
        matchup = matchup_key(game_code(row.game))
        game_id = str(scoped[matchup][0]['gameId']) if matchup in finals else ''
        status = 'Needs review' if matchup in finals else 'Final box unavailable'
        outcome = (status, None, None, '', *([None]*len(SCORE_WEIGHTS)))
        unique = all(counts[key] == 1 for key in keys)
        proof = {VERIFIED_ABSENCES[(day.isoformat(), *key)] for key in keys
                 if (day.isoformat(), *key) in VERIFIED_ABSENCES}
        person = ''
        if not keys:
            identity_status = 'invalid_contest_identity'
        elif matchup not in finals:
            identity_status = 'final_box_unavailable'
        elif not unique:
            identity_status = 'ambiguous_contest_identity'
        elif len(candidates) > 1 or any(person_counts[pid] != 1 for pid, _ in candidates):
            identity_status = 'ambiguous_nba_identity'
        elif candidates:
            person, outcome = next(iter(candidates))
            identity_status = 'verified_nba_person'
        elif len(proof) == 1:
            outcome = ('Did not play', None, None, next(iter(proof)), *([None]*len(SCORE_WEIGHTS)))
            identity_status = 'verified_absence'
        else:
            identity_status = 'nba_identity_unresolved'
        comparisons.append(outcome)
        crosswalk.append((person, game_id, identity_status))
    stat_columns = ['nba_' + key for key in SCORE_WEIGHTS]
    columns = ['outcome', 'nba_actual_minutes', 'nba_fd_points', 'nba_source', *stat_columns]
    result = pool[['fanduel_id', 'fanduel_name', 'team', 'game']].copy()
    for name in ('projected_fd_points', 'adjusted_fd_points', 'adjusted_minutes'):
        result[name] = pd.to_numeric(pool.get(name), errors='coerce')
    for name in ('daily_baseline_usable', 'fallback_projection_applied', 'fallback_fd_points',
                 'fallback_method', 'fallback_reason'):
        if name in pool:
            result[name] = pool[name]
    result[columns] = pd.DataFrame(comparisons, columns=columns, index=pool.index)
    identity_columns = ['nba_person_id', 'nba_game_id', 'nba_identity_status']
    result[identity_columns] = pd.DataFrame(crosswalk, columns=identity_columns, index=pool.index)
    result['nba_identity_slate_date'] = day.isoformat()
    for name in ('nba_actual_minutes', 'nba_fd_points', *stat_columns):
        result[name] = pd.to_numeric(result[name], errors='coerce')
    result['recorded_fd_points'] = pd.to_numeric(result.fanduel_id.map(prior_scores), errors='coerce')
    result['actual_comparison'] = ''
    both = result.nba_fd_points.notna() & result.recorded_fd_points.notna()
    difference = (result.nba_fd_points - result.recorded_fd_points).abs()
    result.loc[both & difference.le(.05), 'actual_comparison'] = 'Agrees'
    result.loc[both & difference.gt(.05), 'actual_comparison'] = 'Differs'
    result.loc[result.outcome.eq('Did not play') & result.recorded_fd_points.fillna(0).ne(0),
               'actual_comparison'] = 'Differs'
    result['fd_projection_error'] = (result.nba_fd_points - result.adjusted_fd_points).round(2)
    result['minutes_projection_error'] = (result.nba_actual_minutes - result.adjusted_minutes).round(2)
    return result, finals


def lineup_review(lineups, results):
    if lineups is None or not {'lineup', 'fanduel_id'} <= set(lineups):
        return pd.DataFrame()
    from collections import Counter
    from model import point_multiplier, SINGLE_GAME_SLOTS

    slot_fields = ['slot'] if 'slot' in lineups else []
    joined = lineups[['lineup', 'fanduel_id', *slot_fields]].merge(
        results.drop(columns=slot_fields, errors='ignore'), on='fanduel_id', how='left', validate='many_to_one')
    joined['result_for_total'] = joined.nba_fd_points.where(joined.outcome.eq('Played')).mask(
        joined.outcome.eq('Did not play'), 0)
    scores = []
    for label, players in joined.groupby('lineup', sort=False):
        single_game = bool(slot_fields) and players.slot.eq('MVP').any()
        size = len(SINGLE_GAME_SLOTS) if single_game else 9
        if (len(players) != size or players.fanduel_id.nunique() != size
                or (single_game and Counter(players.slot) != Counter(SINGLE_GAME_SLOTS))):
            continue
        daily_points = players.projected_fd_points
        if 'daily_baseline_usable' in players:
            usable = players.daily_baseline_usable.astype('string').str.casefold().eq('true').fillna(False)
            daily_points = daily_points.where(usable)
        scale = players.slot.map(point_multiplier) if single_game else 1
        daily = (daily_points * scale).sum(min_count=size)
        adjusted = (players.adjusted_fd_points * scale).sum(min_count=size)
        actual = (players.result_for_total * scale).sum(min_count=size)
        paired = pd.notna(daily) and pd.notna(adjusted) and pd.notna(actual)
        row = {
            'Lineup': label,
            'DAILY projection': daily,
            'Pre-lock projection': adjusted,
            'NBA box-score FD': actual,
            'DAILY absolute error': abs(daily - actual) if paired else None,
            'Pre-lock absolute error': abs(adjusted - actual) if paired else None,
            'Players still unresolved': int(players.result_for_total.isna().sum()),
        }
        if 'fallback_projection_applied' in players:
            count = int(players.fallback_projection_applied.astype('string').str.casefold().eq('true').sum())
            if count:
                row['Fallback players'] = count
                row['Pre-lock absolute error with fallback'] = abs(adjusted - actual)
        scores.append(row)
    return pd.DataFrame(scores)
