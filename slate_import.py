"""Read the original FanDuel and DAILY exports without changing contest authority."""
import csv
from io import StringIO
import re

import numpy as np
import pandas as pd

from model import SLOTS, allowed_slots, norm
from pool_coverage import VERIFIED_ALIASES


TEAM_ALIASES = {
    'bkn': 'BKN', 'brk': 'BKN', 'bro': 'BKN', 'gs': 'GSW', 'no': 'NOP',
    'ny': 'NYK', 'sa': 'SAS', 'utah': 'UTA', 'wsh': 'WAS', 'pho': 'PHX',
}
NBA_TEAMS = (
    'ATL:Atlanta Hawks;BOS:Boston Celtics;BKN:Brooklyn Nets;CHA:Charlotte Hornets;'
    'CHI:Chicago Bulls;CLE:Cleveland Cavaliers;DAL:Dallas Mavericks;DEN:Denver Nuggets;'
    'DET:Detroit Pistons;GSW:Golden State Warriors;HOU:Houston Rockets;IND:Indiana Pacers;'
    'LAC:LA Clippers;LAL:Los Angeles Lakers;MEM:Memphis Grizzlies;MIA:Miami Heat;'
    'MIL:Milwaukee Bucks;MIN:Minnesota Timberwolves;NOP:New Orleans Pelicans;NYK:New York Knicks;'
    'OKC:Oklahoma City Thunder;ORL:Orlando Magic;PHI:Philadelphia 76ers;PHX:Phoenix Suns;'
    'POR:Portland Trail Blazers;SAC:Sacramento Kings;SAS:San Antonio Spurs;TOR:Toronto Raptors;'
    'UTA:Utah Jazz;WAS:Washington Wizards'
)
TEAM_CODES = {norm(name): code for code, name in (item.split(':') for item in NBA_TEAMS.split(';'))}
TEAM_CODES.update({'losangelesclippers': 'LAC', **TEAM_ALIASES})
VALID_TEAMS = set(TEAM_CODES.values())


def team_code(value):
    key = norm(value)
    return TEAM_CODES.get(key, key.upper() if key.upper() in VALID_TEAMS else '')


def game_code(value):
    teams = [team_code(team) for team in re.split(r'\s*(?:@|\bvs\.?\s+)\s*', str(value), flags=re.I)]
    return '@'.join(teams) if len(teams) == 2 and all(teams) and teams[0] != teams[1] else ''


def read_export(raw, header_fields):
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError('Each slate CSV must be smaller than 8 MiB.')
    lines = raw.decode('utf-8-sig').splitlines(keepends=True)
    for index, line in enumerate(lines[:40]):
        if header_fields <= {norm(col) for col in next(csv.reader([line]))}:
            return pd.read_csv(StringIO(''.join(lines[index:])), dtype=str, keep_default_na=False)
    raise ValueError('The CSV header was not recognized. Use the original player-list or DAILY export.')


def field(frame, *names, required=True):
    headers = {norm(col): col for col in frame}
    for name in names:
        if norm(name) in headers:
            return frame[headers[norm(name)]].str.strip()
    if required:
        raise ValueError('CSV is missing the ' + names[0] + ' column.')
    return pd.Series('', index=frame.index)


def number(series):
    return pd.to_numeric(series.str.replace(r'[$,]', '', regex=True), errors='coerce').replace(
        [np.inf, -np.inf], np.nan,
    )


def player_key(value):
    key = norm(value)
    return VERIFIED_ALIASES.get(key, key)


# These shortened FanDuel names were verified against the original Nov. 22
# contest and DAILY exports. Require both the player suffix and the short name.
VERIFIED_SUFFIX_ALIASES = {
    '84676': ('wendellcarter', 'wendellcarterjr'),
    '228120': ('walterclayton', 'walterclaytonjr'),
    '248942': ('morezjohnson', 'morezjohnsonjr'),
    '84679': ('marvinbagley', 'marvinbagleyiii'),
    '58519': ('garypayton', 'garypaytonii'),
    '20992': ('larrynance', 'larrynancejr'),
    '248943': ('chriscenac', 'chriscenacjr'),
    '171660': ('ronharper', 'ronharperjr'),
    '84683': ('jarenjackson', 'jarenjacksonjr'),
    '203732': ('daronholmes', 'daronholmesii'),
    '15846': ('timhardaway', 'timhardawayjr'),
    # Verified November 25 exact contest ID/name/team/matchup pairs.
    '66968': ('derrickjones', 'derrickjonesjr'),
    '84682': ('michaelporter', 'michaelporterjr'),
    '84695': ('garytrent', 'garytrentjr'),
    '157834': ('boneshyland', 'nahshonhyland'),
    '171661': ('scottypippen', 'scottypippenjr'),
    '188422': ('jaimejaquez', 'jaimejaquezjr'),
    '188444': ('ggjackson', 'gregoryjackson'),
    '189467': ('craigporter', 'craigporterjr'),
    '203719': ('terrenceshannon', 'terrenceshannonjr'),
    # December 1 original CSVs agree on player, team and game. DAILY lists the suffix.
    '248944': ('labaronphilon', 'labaronphilonjr'),
    '248950': ('christiananderson', 'christianandersonjr'),
    # Official December 12 report and original FanDuel identity.
    '249041': ('ernestudeh', 'ernestudehjr'),
}


VERIFIED_CONTEST_ALIASES = {
    # December 19 exact original FanDuel/DAILY and official Orlando identity.
    '138232-110345': ('ORL', 'ATL/ORL', ('kevinporter', 'kevinporterjr')),
    # Original December 19 contest IDs and exact official NBA injury report names.
    '138232-228106': ('POR', 'CHA/POR', ('yanghansen', 'hansenyang')),
    '138232-188425': ('DAL', 'CHI/DAL', ('derecklively', 'derecklivelyii')),
    '138232-84708': ('POR', 'CHA/POR', ('robertwilliams', 'robertwilliamsiii')),
    # Original Dec. 15 FanDuel team/game and NBA report/box identities.
    '138042-228106': ('POR', 'DEN/POR', ('yanghansen', 'hansenyang')),
    '138042-248952': ('SAS', 'CLE/SAS', ('tarrisreed', 'tarrisreedjr')),
    '138042-84708': ('POR', 'DEN/POR', ('robertwilliams', 'robertwilliamsiii')),
    # December 16 exact original FanDuel and DAILY rows agree on team and game.
    '138097-248954': ('SAC', 'OKC/SAC', ('dariusacuff', 'dariusacuffjr')),
    '138097-157847': ('BKN', 'BKN/DAL', ('treymurphy', 'treymurphyiii')),
    '138097-110345': ('ORL', 'CLE/ORL', ('kevinporter', 'kevinporterjr')),
    '138097-248952': ('SAS', 'SAS/TOR', ('tarrisreed', 'tarrisreedjr')),
}


def _verified_name_variants(fanduel_id, team, game):
    exact = VERIFIED_CONTEST_ALIASES.get(fanduel_id)
    if exact is not None and (team_code(team), matchup_key(game_code(game))) == exact[:2]:
        return exact[2]
    # December 7 exact original contest/DAILY pair; not a global player alias.
    scoped = {'137688-157847': ('treymurphy', 'treymurphyiii'),
              '137658-248954': ('dariusacuff', 'dariusacuffjr')}
    return scoped.get(fanduel_id, VERIFIED_SUFFIX_ALIASES.get(fanduel_id.rsplit('-', 1)[-1]))


def contest_player_key(name, fanduel_id, *, team=None, game=None):
    key = player_key(name)
    alias = _verified_name_variants(fanduel_id, team, game)
    return alias[1] if alias and key in alias else key


def contest_player_keys(name, fanduel_id, *, team=None, game=None):
    key = player_key(name)
    alias = _verified_name_variants(fanduel_id, team, game)
    return set(alias) if alias and key in alias else {key}


def matchup_key(game):
    return '/'.join(sorted(game.split('@'))) if game else ''


NBA_SINGLE_GAME_ROLES = {'MVP - 1.5X POINTS': 'MVP', 'MVP': 'MVP', 'UTIL': 'UTIL'}
NBA_SINGLE_GAME_SLOT_SET = {'MVP', 'UTIL'}
CONTEST_SALARY_COLUMNS = {'contestid', 'fanduelcontestid', 'fdcontestid', 'mvp15xsalary', 'mvpsalary'}
SALARY_TOKEN = r'\$?(?:[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)(?:\.0+)?'


def _single_game_columns(contest, pool):
    """Use explicit FanDuel roster and salary fields to identify the format."""
    headers = [norm(re.sub(r'\.\d+$', '', column.strip())) for column in contest]
    salary_columns = [column for column, header in zip(contest, headers) if header == 'mvp15xsalary']
    has_mvp = pool.roster_eligibility.str.contains(r'(?:^|/)\s*MVP\b', regex=True).any()
    if not salary_columns and not has_mvp:
        return False
    if len(salary_columns) != 1:
        raise ValueError('Expected one original FanDuel NBA single-game MVP 1.5x Salary column.')
    if headers.count('salary') != 1 or not field(contest, 'Salary').str.fullmatch(SALARY_TOKEN).all():
        raise ValueError('Invalid original FanDuel NBA single-game UTIL salary.')
    if pool.game.nunique() != 1 or set(pool.team) != set(pool.game.iloc[0].split('@')):
        raise ValueError('FanDuel NBA single-game contests require one exact matchup and both teams.')

    eligibility = pool.roster_eligibility.map(
        lambda text: {NBA_SINGLE_GAME_ROLES.get(role.strip(), '') for role in text.split('/')})
    if (not eligibility.map(lambda roles: roles <= NBA_SINGLE_GAME_SLOT_SET).all()
            or set().union(*eligibility) != NBA_SINGLE_GAME_SLOT_SET):
        raise ValueError('Expected FanDuel NBA single-game MVP and UTIL roster eligibility.')

    salary_text = contest[salary_columns[0]].str.strip().reset_index(drop=True)
    valid_salary = salary_text.str.fullmatch(SALARY_TOKEN)
    mvp_salary = number(salary_text.where(valid_salary))
    needs_mvp_salary = eligibility.map(lambda roles: 'MVP' in roles) | salary_text.ne('')
    if (needs_mvp_salary & ~mvp_salary.between(1, 60000)).any():
        raise ValueError('Missing or invalid original FanDuel NBA single-game MVP salary.')

    pool['contest_format'] = 'single_game'
    pool['mvp_salary'] = mvp_salary.astype('Int64')
    pool['roster_eligibility'] = eligibility.map(lambda roles: '/'.join(sorted(roles)))
    return True


def reconcile_exports(contest_raw, daily_raw):
    contest = read_export(contest_raw, {'id', 'salary', 'game'})
    daily_omitted = daily_raw == b''
    daily = (pd.DataFrame(columns=['Player', 'Team', 'GameInfo', 'Minutes', 'Fantasy'], dtype='str')
             if daily_omitted else read_export(daily_raw, {'player', 'minutes', 'fantasy'}))
    # Some FanDuel templates carry entry fields to the left of the player list.
    id_columns = [col for col in contest if re.fullmatch(r'id(?:\.\d+)?', col.strip(), re.I)]
    player_id_columns = [col for col in id_columns if contest[col].str.fullmatch(r'\d+-\d+').any()]
    if len(player_id_columns) != 1:
        raise ValueError('Could not identify one FanDuel player ID column.')
    ids = contest[player_id_columns[0]].str.strip()
    valid_rows = ids.ne('') | field(contest, 'Salary').ne('')
    contest, ids = contest.loc[valid_rows], ids.loc[valid_rows]
    if ids.empty or not ids.str.fullmatch(r'\d+-\d+').all() or ids.duplicated().any():
        raise ValueError('Expected distinct FanDuel player IDs in the format contest-player.')
    contest_ids = ids.str.split('-').str[0].unique()
    if len(contest_ids) != 1:
        raise ValueError('This file mixes FanDuel contest IDs. Load one contest at a time.')

    display = field(contest, 'Nickname', 'Player Name', required=False)
    full_name = (field(contest, 'First Name', required=False) + ' '
                 + field(contest, 'Last Name', required=False)).str.strip()
    pool = pd.DataFrame({
        'fanduel_id': ids, 'fanduel_name': display.where(display.ne(''), full_name),
        'game': field(contest, 'Game').map(game_code),
        'team': field(contest, 'Team').map(team_code),
        'salary': number(field(contest, 'Salary')),
        'position': field(contest, 'Position'),
        'roster_eligibility': field(contest, 'Roster Position', 'Roster Eligibility').str.upper(),
        'injury_flag': field(contest, 'Injury Indicator', 'Injury Flag', required=False).str.upper().replace('OUT', 'O'),
    }).reset_index(drop=True)
    if (pool.fanduel_name.eq('').any() or pool.position.eq('').any() or not pool.salary.between(1, 60000).all()
            or pool.salary.mod(1).ne(0).any() or pool.game.eq('').any()
            or not all(team in game.split('@') for team, game in zip(pool.team, pool.game))):
        raise ValueError('Contest rows must have valid NBA teams, games, salary, names and positions.')
    single_game = _single_game_columns(contest, pool)
    if not single_game:
        valid_slots = set(SLOTS)
        eligibility = pool.roster_eligibility.map(allowed_slots)
        if (not eligibility.map(lambda slots: bool(slots) and slots <= valid_slots).all()
                or set().union(*eligibility) != valid_slots):
            raise ValueError('Contest rows must have complete FanDuel NBA classic roster eligibility.')
    pool['salary'] = pool.salary.astype(int)
    matchups = pool.game.map(matchup_key)
    canonical = [contest_player_key(row.fanduel_name, row.fanduel_id, team=row.team, game=row.game)
                 for row in pool.itertuples()]
    pool['daily_key'] = list(zip(canonical, pool.team, matchups))
    scoped_aliases = {(alias, key[1], key[2]): key
                      for row in pool.itertuples() for key in (row.daily_key,)
                      for alias in contest_player_keys(row.fanduel_name, row.fanduel_id,
                                                       team=row.team, game=row.game) if alias != key[0]}
    # A second contest player with the same short key makes the mapping ambiguous.
    pool['daily_key'] = pool.daily_key.map(lambda key: scoped_aliases.get(key, key))
    daily['daily_name'] = field(daily, 'Player')
    daily['daily_key'] = list(zip(daily.daily_name.map(player_key), field(daily, 'Team').map(team_code),
                                 field(daily, 'GameInfo', 'Game').map(game_code).map(matchup_key)))
    daily['daily_key'] = daily.daily_key.map(lambda key: scoped_aliases.get(key, key))
    daily['projected_minutes'] = number(field(daily, 'Minutes')).where(lambda x: x.gt(0) & x.le(48))
    daily['projected_fd_points'] = number(field(daily, 'Fantasy')).where(lambda x: x.ge(0))
    salary_text = field(daily, 'Salary', required=False)
    missing_salary = salary_text.str.upper().isin({'', 'N/A', 'NA'})
    valid_salary = salary_text.str.fullmatch(SALARY_TOKEN)
    daily['daily_salary'] = number(salary_text.where(valid_salary))
    daily['daily_salary_state'] = np.select([missing_salary, valid_salary & daily.daily_salary.between(1, 60000)],
                                          ['missing', 'provided'], default='malformed')
    stat_columns = ['daily_points', 'daily_rebounds', 'daily_assists']
    for column in stat_columns:
        values = number(field(daily, column.removeprefix('daily_'), required=False))
        daily[column] = values.where(values.ge(0))
    # Optional original component forecasts, distinct from replay daily_points (FD).
    box_stats = ['points', 'rebounds', 'assists', 'steals', 'blocks', 'turnovers',
                 'fieldGoalsAttempted', 'freeThrowsAttempted']
    for stat in box_stats:
        column = 'daily_box_' + stat
        values = number(field(daily, stat, required=False))
        daily[column] = values.where(values.between(0, 150))
        stat_columns.append(column)
    daily['duplicate_daily'] = daily.daily_key.duplicated(keep=False) | daily.daily_key.isin(
        set(pool.loc[pool.daily_key.duplicated(keep=False), 'daily_key'])
    )
    duplicate_keys = set(daily.loc[daily.duplicate_daily, 'daily_key'])
    matched = pool.merge(
        daily.loc[~daily.duplicate_daily, ['daily_key', 'daily_name', 'projected_minutes',
                                          'projected_fd_points', 'daily_salary', 'daily_salary_state', *stat_columns]],
        on='daily_key', how='left', validate='many_to_one',
    )
    unmatched = matched.daily_name.isna()
    matched['identity_match'] = np.select(
        [matched.daily_key.isin(duplicate_keys), unmatched,
         matched.fanduel_name.map(norm).ne(matched.daily_name.map(norm))],
        ['ambiguous', 'unmatched', 'known_alias'], default='exact',
    )
    # A slate-wide DAILY can provide the same player's forecast but price a
    # different roster format. The original contest owns both single-game prices.
    if single_game and not CONTEST_SALARY_COLUMNS.intersection(map(norm, daily.columns)):
        unscoped_price = (matched.identity_match.isin({'exact', 'known_alias'})
                          & matched.daily_salary_state.eq('provided') & matched.daily_salary.ne(matched.salary))
        matched.loc[unscoped_price, 'daily_salary_state'] = 'unscoped_reference'
    other_scope = unmatched & matched.daily_key.map(lambda key: key[0]).isin(set(daily.daily_name.map(player_key)))
    matched['import_issue'] = np.select([
        matched.daily_key.isin(duplicate_keys), other_scope, unmatched,
        matched.daily_salary_state.eq('malformed'),
        matched.projected_minutes.isna() | matched.projected_fd_points.isna(),
        matched.daily_salary_state.eq('unscoped_reference'),
        matched.daily_salary.notna() & matched.daily_salary.ne(matched.salary),
    ], ['Ambiguous identity', 'DAILY name found under a different team or game',
        'DAILY export not provided' if daily_omitted else 'No verified DAILY name/team/game match',
        'Malformed DAILY salary', 'Missing or invalid DAILY minutes/points',
        'DAILY price has no contest scope. FanDuel single-game salary used.',
        'DAILY salary differs. FanDuel salary used.'], default='')
    extra_rows = int((~daily.daily_key.isin(set(pool.daily_key))).sum())
    return matched.drop(columns='daily_key'), str(contest_ids[0]), extra_rows
