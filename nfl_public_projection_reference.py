"""Public NFL FanDuel references with exact contest reconciliation."""

from collections import defaultdict
from base64 import b64encode
from datetime import date, datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
import re

from bs4 import BeautifulSoup

from cross_slate_identity import nfl_contest_name_keys
from execution_budget import acquired, acquire_sources, request_timeout
from nfl_daily_audit import TEAMS, game, norm, number, team
from nfl_projection_review import stamp

POSITIONS = ('QB', 'RB', 'WR', 'TE', 'K', 'DEF')
PAGES = 'https://www.4for4.com/fantasy-football-projections/fanduel'
FIELDS = {
    'ffpts': 'projection_fd', 'ruatt': 'rushing_attempts', 'ruydsrushing': 'rushing_yards',
    'rutd': 'rushing_td', 'rec': 'receptions', 'tgt': 'targets', 'recydsreceiving': 'receiving_yards',
    'rectd': 'receiving_td', 'att': 'pass_attempts', 'payds': 'passing_yards',
    'patdpassing': 'passing_td', 'int': 'interceptions',
}
OPPORTUNITY_CONTEXT_FIELDS = {
    'comp': 'completions', 'pa1d': 'passing_first_downs', 'ru1d': 'rushing_first_downs',
    'rec1d': 'receiving_first_downs', 'fum': 'fumbles',
}
KICKER_FIELDS = {'ffpts': 'projection_fd', 'xp': 'extra_points', 'fg': 'field_goals'}
DEFENSE_FIELDS = {
    'ffpts': 'projection_fd', 'pointsallowed': 'points_allowed', 'ydsallowed': 'yards_allowed',
    'sacks': 'sacks', 'forcedturnovers': 'forced_turnovers',
}
DEFENSE_NAMES = {norm(name.split()[-1]): code for code, name in TEAMS.items()}
MAX_HTML = 2 * 1024 * 1024
FOURFORFOUR_HTML = '4for4_fanduel_html'
DFF_NFL = 'https://www.dailyfantasyfuel.com/nfl/projections/fanduel/'
DFF_NFL_SINGLE = 'https://www.dailyfantasyfuel.com/nfl/showdown-single-game-projections/fanduel'
DFF_NFL_HTML = 'dailyfantasyfuel_nfl_fanduel_html'
DFS_STUDIO_HTML = 'dfs_studio_nfl_fanduel_html'
FOOTBALLGUYS_HTML = 'footballguys_nfl_fanduel_html'
FOOTBALLGUYS_FD = 'https://www.footballguys.com/projections/duration/fanduel'


def parse_4for4_page(html, *, season, week, position, include_opportunity_context=False):
    soup = BeautifulSoup(html, 'html.parser')
    title = soup.find('h1')
    expected = f'{season} Fantasy Football Projections - FanDuel - {position} - Week {week}'
    if title is None or title.get_text(' ', strip=True) != expected:
        raise ValueError('Wrong week, format or position.')
    times = {s.strip() for s in soup.find_all(string=lambda s: s and 'Projections as of ' in s)}
    if len(times) != 1:
        raise ValueError('Publication timestamp missing or conflicting.')
    match = re.fullmatch(r'Projections as of (.+) (EST|EDT)', times.pop())
    if not match:
        raise ValueError('Unrecognized publication timestamp.')
    published = datetime.strptime(match[1], '%A, %B %d, %Y at %I:%M %p').replace(
        tzinfo=ZoneInfo('America/New_York'))
    if published.tzname() != match[2]:
        raise ValueError('Conflicting publication timezone.')
    tables = soup.select('table.table_4for4')
    if len(tables) != 1:
        raise ValueError('Public projection table unavailable.')
    table = tables[0]
    columns = [norm(c.get_text(' ', strip=True)) for c in table.select('thead th')]
    is_defense = position == 'DEF'
    required = {'teamdefense', 'vs', *DEFENSE_FIELDS} if is_defense else {'player', 'team', 'opp', 'ffpts'}
    if position == 'K':
        required |= set(KICKER_FIELDS)
    if len(set(columns)) != len(columns) or not required <= set(columns):
        raise ValueError('Public projection table schema changed.')
    rows = []
    for row in table.select('tbody tr'):
        cells = row.find_all('td', recursive=False)
        if len(cells) != len(columns):
            continue
        by_field = dict(zip(columns, cells))
        if is_defense:
            link = by_field['teamdefense'].select_one('a[href^="/news/team/"]')
        else:
            link = by_field['player'].select_one('a[href^="/player/"]')
        if link is None:
            continue
        values = {key: cell.get_text(' ', strip=True) for key, cell in by_field.items()}
        player_name = link.get_text(' ', strip=True)
        if is_defense:
            own = team(player_name) or DEFENSE_NAMES.get(norm(player_name), '')
            if not own or link['href'].rstrip('/').rsplit('/', 1)[-1] != TEAMS[own].lower().replace(' ', '-'):
                continue
        else:
            own = team(values['team'])
        opp_raw = values['vs' if is_defense else 'opp']
        opp = team(opp_raw.removeprefix('@').strip())
        matchup = game(f'{opp}@{own}' if not opp_raw.startswith('@') else f'{own}@{opp}')
        fields = DEFENSE_FIELDS if is_defense else KICKER_FIELDS if position == 'K' else FIELDS
        components = {target: number(values.get(header)) for header, target in fields.items()}
        points = components.pop('projection_fd')
        if not matchup or points is None or not -30 <= points <= 150:
            continue
        opportunity_context = {}
        if include_opportunity_context:
            opportunity_context = {metric: value for header, metric in OPPORTUNITY_CONTEXT_FIELDS.items()
                                   if (value := number(values.get(header))) is not None and value >= 0}
        rows.append(dict(player=TEAMS[own] if is_defense else player_name, team=own, game=matchup,
                         position=position, projection_fd=points,
                         components={k: v for k, v in components.items() if v is not None and v >= 0},
                         provider_player=link['href'],
                         **({'opportunity_context': opportunity_context} if opportunity_context else {})))
    return published, rows


def _contest_keys(audit):
    keys = defaultdict(list)
    for player in audit['players']:
        club = team(player['team'])
        names = {'dst'} if player['positions'] == ['DEF'] else nfl_contest_name_keys(player)
        for name_key in names:
            keys[name_key, club, game(player['game'])].append(player)
    return keys


def _match_fd_rows(audit, rows):
    keys = _contest_keys(audit)
    matches = []
    for row in rows:
        position = row['position']
        name = 'dst' if position == 'DEF' else norm(row['player'])
        hit = keys[name, row['team'], row['game']]
        if (len(hit) != 1 or position not in hit[0]['positions']
                or ('provider_salary' in row and row['provider_salary'] != hit[0].get('salary'))):
            continue
        player = hit[0]
        if player['status'] not in {'out', 'inactive', 'ir', 'suspended'}:
            matches.append((player, row))
    return matches


def reparse_4for4_capture(raw, capture, audit):
    """Bind exact provider HTML to official contest rows without certifying its basis."""
    season, week, position = (capture[k] for k in ('season', 'week', 'position'))
    if (capture.get('format') != FOURFORFOUR_HTML or type(season) is not int or not 2000 <= season <= 2100
            or type(week) is not int or not 1 <= week <= 18 or position not in POSITIONS
            or capture['source'] != f'{PAGES}/{position.lower()}/{season}/week{week}'):
        raise ValueError('invalid_original_4for4_scope')
    binding = ('contest_id', 'contest_sha256', 'daily_sha256')
    if any(capture.get(k) != audit[k] for k in binding):
        raise ValueError('capture_scope_mismatch')
    version = capture.get('opportunity_context_version')
    if version is not None and (type(version) is not int or version != 1):
        raise ValueError('invalid_original_4for4_opportunity_context_version')
    published, rows = parse_4for4_page(raw, season=season, week=week, position=position,
                                       include_opportunity_context=version == 1)
    if stamp(capture['published_at']) != published:
        raise ValueError('conflicting_publication_clock')
    return published, _match_fd_rows(audit, rows)


def collect_4for4_reference(audit, *, season, week, cutoff_utc, now=None, include_originals=False):
    """Collect the publicly visible rows at a known time. Never backdate observation."""
    if type(season) is not int or not 2000 <= season <= 2100 or type(week) is not int or not 1 <= week <= 18:
        raise ValueError('Use an NFL season and regular-season week.')
    cutoff = stamp(cutoff_utc)
    clock = now if now is not None else lambda: datetime.now(timezone.utc)

    def read(position):
        url = f'{PAGES}/{position.lower()}/{season}/week{week}'
        try:
            with urlopen(Request(url, headers={'User-Agent': 'DFSModelReference/2.0'}), timeout=request_timeout(8)) as response:
                if response.geturl() != url:
                    raise ValueError('Unexpected reference page redirect.')
                page = response.read(MAX_HTML + 1)
            observed = clock()
            if len(page) > MAX_HTML:
                raise ValueError('Public page exceeds size limit.')
            published, rows = parse_4for4_page(page, season=season, week=week, position=position,
                                               include_opportunity_context=True)
        except (OSError, ValueError):
            return position, url, None, None, [], 'Public page unavailable or invalid', None
        if not published <= observed <= cutoff or cutoff - published > timedelta(hours=24):
            return position, url, published, observed, rows, 'Outside decision window', page
        return position, url, published, observed, rows, 'Public reference read', page

    scope = {k: audit[k] for k in ('contest_id', 'contest_sha256', 'daily_sha256')}
    coverage, matches, originals = [], defaultdict(list), []
    futures = acquire_sources([partial(read, position) for position in POSITIONS])
    for position, future in zip(POSITIONS, futures):
        if future is None:
            url = f'{PAGES}/{position.lower()}/{season}/week{week}'
            coverage.append(dict(position=position, url=url, status='Acquisition budget expired',
                                 visible_rows=0, matched_rows=0, published_at=None, observed_at=None))
            continue
        position, url, published, observed, rows, status, page = acquired(future)
        capture = {}
        if include_originals and page:
            token = sha256(page).hexdigest()
            originals.append(dict(scope, source=url, format=FOURFORFOUR_HTML, season=season, week=week,
                position=position, published_at=published.isoformat(), observed_at=observed.isoformat(),
                sha256=token, payload_b64=b64encode(page).decode('ascii'), opportunity_context_version=1))
            capture['original_capture_sha256'] = token
        hits = _match_fd_rows(audit, rows) if status == 'Public reference read' else ()
        for player, row in hits:
            matches[player['player_id']].append({**row, **capture, 'source': url,
                'published_at': published.isoformat(), 'observed_at': observed.isoformat(),
                'player_id': player['player_id'], 'daily_fd': player['projection_fd']})
        coverage.append(dict(position=position, url=url, status=status, visible_rows=len(rows),
                             matched_rows=len(hits), published_at=published.isoformat() if published else None,
                             observed_at=observed.isoformat() if observed else None))
    return dict(scope, cutoff_utc=cutoff_utc, season=season, week=week,
                coverage=coverage, rows=[v[0] for v in matches.values() if len(v) == 1],
                ambiguous_ids=sorted(k for k, v in matches.items() if len(v) != 1),
                **({'original_captures': originals} if include_originals else {}),
                purpose='Public weekly comparison. No consensus vote or projection replacement.')


def parse_dff_nfl_page(raw, *, slate_date, week, single_game=False):
    soup = BeautifulSoup(raw, 'html.parser')
    title = soup.find('h1')
    clocks = soup.select('time[data-type="updated"][itemprop="dateModified"][datetime]')
    boards = [table for table in soup.select('table')
              if any(header.get_text(' ', strip=True) == 'FD FP PROJECTED' for header in table.select('th'))]
    label = 'nfl projections: showdown & single-game' if single_game else 'fanduel nfl projections'
    if (title is None or title.get_text(' ', strip=True).casefold() != label
            or len(clocks) != 1 or len(boards) != 1):
        raise ValueError('Daily Fantasy Fuel publication or FanDuel board could not be verified.')
    published = stamp(clocks[0]['datetime'])
    et = published.astimezone(ZoneInfo('America/New_York'))
    if clocks[0].get_text(' ', strip=True) != f'{et:%a, %b} {et.day}, {et:%Y}, {et.strftime("%I:%M").lstrip("0")} {et:%p} ET':
        raise ValueError('Daily Fantasy Fuel publication clocks disagree.')
    rows = []
    for row in boards[0].select('tr.projections-listing'):
        if row.get('data-start_date') != slate_date or row.get('data-week') != str(week):
            continue
        name, position = row.get('data-name', '').strip(), row.get('data-pos')
        position = 'DEF' if position in {'D', 'DST', 'D/ST'} else position
        own, opp = team(row.get('data-team')), team(row.get('data-opp'))
        location = row.get('data-loc')
        matchup = game(f'{own}@{opp}' if location == '@' else f'{opp}@{own}') if location in ('@', 'vs') else None
        points, salary = number(row.get('data-ppg_proj')), number(row.get('data-salary'))
        player_key = row.get('data-player_id', '')
        if (not name or position not in POSITIONS or not matchup or points is None or not -30 <= points <= 150
                or salary is None or not 0 < salary <= 60000 or int(salary) != salary
                or not re.fullmatch(r'[A-Za-z0-9_-]+', player_key)):
            continue
        rows.append(dict(player=name, team=own, game=matchup, position=position, provider_salary=int(salary),
                         projection_fd=points, provider_player=player_key, components={},
                         provider_injury_note=row.get('data-inj', '')))
    return published, rows


def reparse_dff_nfl_capture(raw, capture, audit):
    single_game = audit['single_game']
    expected_url = DFF_NFL_SINGLE if single_game else DFF_NFL
    if (capture.get('format') != DFF_NFL_HTML or capture['source'] != expected_url
            or type(capture.get('week')) is not int or not 1 <= capture['week'] <= 18
            or any(capture.get(k) != audit[k] for k in ('contest_id', 'contest_sha256', 'daily_sha256'))):
        raise ValueError('invalid_original_dff_nfl_scope')
    published, rows = parse_dff_nfl_page(raw, slate_date=capture['slate_date'], week=capture['week'], single_game=single_game)
    if stamp(capture['published_at']) != published:
        raise ValueError('conflicting_publication_clock')
    return published, _match_fd_rows(audit, rows)


def collect_dff_nfl_reference(audit, *, slate, season, week, cutoff_utc):
    if not 1 <= week <= 18:
        raise ValueError('Daily Fantasy Fuel NFL reference requires a regular-season week.')
    single_game = audit['single_game']
    source = DFF_NFL_SINGLE if single_game else DFF_NFL
    with urlopen(Request(source, headers={'User-Agent': 'DFSModelReference/2.0'}), timeout=request_timeout(8)) as response:
        if response.geturl() not in (source, source + '/'):
            raise ValueError('Unexpected reference page redirect.')
        raw = response.read(MAX_HTML+1)
    observed = datetime.now(timezone.utc)
    if len(raw) > MAX_HTML or observed > stamp(cutoff_utc):
        raise ValueError('Daily Fantasy Fuel response missed size or decision limits.')
    scope = {k: audit[k] for k in ('contest_id', 'contest_sha256', 'daily_sha256')}
    published, rows = parse_dff_nfl_page(raw, slate_date=slate.isoformat(), week=week, single_game=single_game)
    if published > observed:
        raise ValueError('Daily Fantasy Fuel publication postdates retrieval.')
    token=sha256(raw).hexdigest()
    original=dict(scope, source=source, format=DFF_NFL_HTML, season=season, week=week, slate_date=slate.isoformat(),
                  published_at=published.isoformat(), observed_at=observed.isoformat(), sha256=token,
                  payload_b64=b64encode(raw).decode('ascii'))
    matches = defaultdict(list)
    for p, row in _match_fd_rows(audit, rows):
        matches[p['player_id']].append(dict(row, player_id=p['player_id'], source=source,
            original_capture_sha256=token, published_at=original['published_at'], observed_at=original['observed_at']))
    return dict(scope, season=season, week=week, cutoff_utc=cutoff_utc, rows=[r[0] for r in matches.values() if len(r)==1],
                ambiguous_ids=sorted(pid for pid,r in matches.items() if len(r)!=1), original_captures=[original])


def dfs_studio_url(audit, slate_date):
    matchups = {game(row['game']) for row in audit['players']}
    if not audit['single_game'] or len(matchups) != 1 or '' in matchups or None in matchups:
        raise ValueError('DFS Studio requires one exact FanDuel single-game matchup.')
    away, home = next(iter(matchups)).lower().split('@')
    contest = audit['contest_id']
    if not re.fullmatch(r'[0-9]+', contest) or date.fromisoformat(slate_date).isoformat() != slate_date:
        raise ValueError('DFS Studio requires an exact original contest ID and date.')
    return f'https://dfs.studio/projections/fanduel/nfl/{slate_date}/{away}-at-{home}-single-game-1000{contest}'


def _untimed_boards(raw, capture, audit):
    kind = capture['format']
    scope = ('contest_id', 'contest_sha256', 'daily_sha256')
    if any(capture.get(key) != audit[key] for key in scope) or capture.get('published_at') is not None:
        raise ValueError('Untimed provider capture scope or publication differs.')
    soup = BeautifulSoup(raw, 'html.parser')
    title = soup.find('h1')
    board_name = title.get_text(' ', strip=True) if title else ''
    boards = []
    if kind == DFS_STUDIO_HTML:
        source = dfs_studio_url(audit, capture['slate_date'])
        if (capture['source'] != source
                or [link['href'] for link in soup.select('link[rel=canonical][href]')] != [source]):
            raise ValueError('DFS Studio page does not match the exact FanDuel contest.')
        if 'perfect lineup' in board_name.casefold() or any(
                h.get_text(' ', strip=True) == 'Top 10 scores' for h in soup.select('h2')):
            raise ValueError('DFS Studio returned the postgame page.')
        for header in soup.find_all('h2'):
            if header.get_text(' ', strip=True) in {'Top 10 by projection', 'Top 10 by value, at most 2 of each position'}:
                boards.extend(header.parent.select('table'))
        for board in boards:
            if [cell.get_text(' ', strip=True) for cell in board.select('thead th')] != ['#', 'Player', 'Salary', 'Proj', 'Value']:
                raise ValueError('DFS Studio projection table schema changed.')
    elif kind == FOOTBALLGUYS_HTML:
        if (capture['source'] != FOOTBALLGUYS_FD or board_name !=
                f"FanDuel {capture['season']} Week {capture['week']} Projections"):
            raise ValueError('Footballguys page is for a different scoring format, season or week.')
        boards = soup.select('table#projections_table')
        headers = ['Rank', 'Player', 'Pos', 'Salary', 'Matchup', 'Points']
        if len(boards) != 1 or not any([cell.get_text(' ', strip=True) for cell in row.select('th')][:6] == headers
                                        for row in boards[0].select('thead tr')):
            raise ValueError('Footballguys projection table schema changed.')
    else:
        raise ValueError('Unsupported untimed NFL provider.')
    if not boards:
        raise ValueError('Provider projection table unavailable.')
    return kind, boards


def reparse_untimed_nfl_capture(raw, capture, audit):
    kind, boards = _untimed_boards(raw, capture, audit)
    rows = {}
    for board in boards:
        for row in board.select('tbody tr'):
            cells = row.find_all(['td', 'th'], recursive=False)
            if kind == DFS_STUDIO_HTML and len(cells) == 5:
                _, player, salary, points, _ = cells
                link = player.select_one('a[href^="/projections/nfl/players/"]')
                team_position = player.select_one('.p-sub')
                if link is None or team_position is None:
                    continue
                position, separator, text = team_position.get_text(' ', strip=True).partition(' · ')
                match = re.fullmatch(r'([A-Z]{2,3}) (@|vs) ([A-Z]{2,3})', text) if separator else None
                if match is None:
                    continue
                club, side, opponent = match.groups()
                name, provider_id = link.get_text(' ', strip=True), link['href']
            elif kind == FOOTBALLGUYS_HTML and len(cells) >= 6:
                _, player, position_cell, salary, opponent_cell, points = cells[:6]
                club_tag = player.select_one('.team')
                match = re.match(r'(@|v) ([A-Z]{2,3})\b', opponent_cell.get_text(' ', strip=True))
                detail = opponent_cell.select_one('small')
                slate_day = date.fromisoformat(capture['slate_date']).strftime('%a')
                if club_tag is None or match is None or detail is None or not detail.get_text(strip=True).startswith(slate_day + ' '):
                    continue
                side, opponent = match.groups()
                club, position = club_tag.get_text(strip=True), position_cell.get_text(strip=True)
                name, provider_id = row.get('data-playername', ''), row.get('data-playerid', '')
            else:
                continue
            club, opponent = team(club), team(opponent)
            matchup = game(f'{club}@{opponent}' if side == '@' else f'{opponent}@{club}')
            position = {'D/ST': 'DEF', 'DST': 'DEF', 'PK': 'K'}.get(position, position)
            amount, projection = number(salary.get_text(strip=True)), number(points.get_text(strip=True))
            if (not name or not provider_id or not matchup or position not in POSITIONS
                    or amount is None or not 0 < amount <= 60_000 or int(amount) != amount
                    or projection is None or not -30 <= projection <= 150):
                continue
            item = dict(player=name, provider_player=provider_id, team=club, game=matchup,
                        position=position, provider_salary=int(amount), projection_fd=projection, components={})
            rows.setdefault((provider_id, club, matchup), [])
            if item not in rows[provider_id, club, matchup]:
                rows[provider_id, club, matchup].append(item)
    return None, _match_fd_rows(audit, [row for group in rows.values() for row in group])


NFL_HTML_CAPTURES = {FOURFORFOUR_HTML: reparse_4for4_capture, DFF_NFL_HTML: reparse_dff_nfl_capture,
                     DFS_STUDIO_HTML: reparse_untimed_nfl_capture, FOOTBALLGUYS_HTML: reparse_untimed_nfl_capture}


def collect_untimed_nfl_reference(audit, *, kind, slate, season, week, cutoff_utc, now=None):
    source = dfs_studio_url(audit, slate.isoformat()) if kind == DFS_STUDIO_HTML else FOOTBALLGUYS_FD
    with urlopen(Request(source, headers={'User-Agent': 'DFSModelReference/2.0'}), timeout=request_timeout(8)) as response:
        if response.geturl() != source:
            raise ValueError('Unexpected NFL reference page redirect.')
        raw = response.read(MAX_HTML + 1)
    observed = (now or (lambda: datetime.now(timezone.utc)))()
    if len(raw) > MAX_HTML or observed >= stamp(cutoff_utc):
        raise ValueError('NFL projection response missed size or decision limits.')
    scope = {key: audit[key] for key in ('contest_id', 'contest_sha256', 'daily_sha256')}
    token = sha256(raw).hexdigest()
    capture = dict(scope, source=source, format=kind, season=season, week=week, slate_date=slate.isoformat(),
                   published_at=None, observed_at=observed.isoformat(), sha256=token,
                   payload_b64=b64encode(raw).decode('ascii'))
    _, matched = reparse_untimed_nfl_capture(raw, capture, audit)
    groups = defaultdict(list)
    for player, row in matched:
        groups[player['player_id']].append(dict(row, player_id=player['player_id'], source=source, published_at=None,
            observed_at=capture['observed_at'], original_capture_sha256=token))
    return dict(scope, season=season, week=week, cutoff_utc=cutoff_utc,
                rows=[values[0] for values in groups.values() if len(values) == 1],
                ambiguous_ids=sorted(pid for pid, values in groups.items() if len(values) > 1),
                original_captures=[capture])


PROPSIMS_FD = 'https://propsims.com/dfs/fanduel/'
DAILY_TIPS = 'https://dailyfantasy.tips/nfl/'


def compare_daily_tips(html, audit):
    """Compare exact FanDuel contest IDs on the public FanDuel-specific table."""
    soup = BeautifulSoup(html, 'html.parser')
    headers = ['Player', 'Pos', 'Team', 'Opp', 'Salary', 'Proj', 'Value', 'FD ID']
    tables = [table for table in soup.select('table')
              if [c.get_text(' ', strip=True) for c in table.select('thead th')] == headers]
    if len(tables) != 1:
        raise ValueError('Expected one platform-specific FanDuel board.')
    providers = defaultdict(list)
    for row in tables[0].select('tbody tr'):
        cells = [cell.get_text(' ', strip=True) for cell in row.find_all('td', recursive=False)]
        if len(cells) == len(headers) and re.fullmatch(r'[0-9]+-[0-9]+', cells[-1]):
            providers[cells[-1]].append(cells)
    contest = audit['contest_id']
    if not providers or {pid.split('-')[0] for pid in providers} != {contest}:
        raise ValueError('The FanDuel reference is for a different contest.')
    counts = defaultdict(int)
    rows = []
    for player in audit['players']:
        pid = player['player_id']
        options = providers.get(pid, ())
        if len(options) != 1:
            counts['missing_or_duplicate'] += 1
            continue
        name, position, club, opponent, salary, points, _, _ = options[0]
        club, opponent = team(club), team(opponent)
        contest_club, matchup = team(player['team']), game(player['game']).split('@')
        projection = number(points)
        position = 'DEF' if position in {'DST', 'D/ST'} else position
        if (club != contest_club or opponent == club or opponent not in matchup
                or position not in player['positions'] or number(salary) != player['salary']
                or projection is None or not -30 <= projection <= 150):
            counts['details_disagree'] += 1
            continue
        if player['status'] in {'out', 'inactive', 'ir', 'suspended'}:
            counts['contest_unavailable'] += 1
            continue
        rows.append(dict(player_id=pid, player=player['player'], provider_name=name, team=club,
                         game=player['game'], position=position,
                         reference_fd=projection, daily_fd=player['projection_fd']))
    return dict(source=DAILY_TIPS, contest_id=contest, contest_sha256=audit['contest_sha256'],
                daily_sha256=audit['daily_sha256'], published_at=None, provider_ids=len(providers),
                coverage=dict(counts, eligible_matches=len(rows)), rows=rows)


def collect_daily_tips(audit, *, cutoff_utc=None, now=None, include_originals=False):
    """Read the public comparison board and retain an actual observation time."""
    try:
        with urlopen(Request(DAILY_TIPS, headers={'User-Agent': 'DFSModelReference/2.0'}),
                     timeout=request_timeout(8)) as response:
            if response.geturl() != DAILY_TIPS:
                raise ValueError('Unexpected reference page redirect.')
            body = response.read(MAX_HTML + 1)
    except OSError as exc:
        raise ValueError('DailyFantasy.tips public board is unavailable.') from exc
    clock = now if now is not None else lambda: datetime.now(timezone.utc)
    observed = clock().isoformat()
    if len(body) > MAX_HTML:
        raise ValueError('Public page exceeds size limit.')
    if cutoff_utc is not None and stamp(observed) > stamp(cutoff_utc):
        raise ValueError('Reference observation missed the decision window.')
    extra = {'cutoff_utc': cutoff_utc} if cutoff_utc is not None else {}
    if include_originals:
        extra['advisory_original'] = dict(source=DAILY_TIPS, observed_at=observed, sha256=sha256(body).hexdigest(),
                                           payload_b64=b64encode(body).decode('ascii'))
    return dict(compare_daily_tips(body, audit), observed_at=observed, **extra)


def parse_propsims_fanduel(html, *, week, observed_at, games):
    """Return dated Sunday main-slate reference rows matched to scheduled games.

    Games map oriented matchups to timezone-aware kickoff strings. This
    captures a market-informed provider, without any scoring or contest claims.
    """
    cutoff = stamp(observed_at)
    soup = BeautifulSoup(html, 'html.parser')
    heading = soup.find('h1')
    times = soup.select('time[datetime]')
    table = soup.select_one('table#dfstable')
    if (heading is None or heading.get_text(' ', strip=True) != f'FanDuel projections: Week {week} main slate'
            or len(times) != 1 or table is None):
        raise ValueError('Wrong week, scoring format, or source timestamp')
    published = stamp(times[0]['datetime'])
    if not published <= cutoff:
        raise ValueError('Future publication timestamp')
    columns = [c.get_text(' ', strip=True) for c in table.select('thead th')]
    if columns != ['Player', 'Salary', 'Median', 'Ceiling', 'Value']:
        raise ValueError('Unrecognized FanDuel reference columns')
    matches = defaultdict(list)
    for tr in table.select('tbody tr'):
        cells = tr.find_all('td', recursive=False)
        if len(cells) != len(columns):
            continue
        name = cells[0].select_one('.pn')
        info = cells[0].select_one('.psub')
        if name is None or info is None:
            continue
        matchup = re.fullmatch(r'(QB|RB|WR|TE|K|DST|DEF) · ([A-Z]{2,3}) (vs|@) ([A-Z]{2,3})',
                               info.get_text(' ', strip=True))
        if not matchup:
            continue
        position, own, direction, opponent = matchup.groups()
        own, opponent = team(own), team(opponent)
        away_key, home_key = game(f'{own}@{opponent}'), game(f'{opponent}@{own}')
        # The board labels both sides “vs”. When no away marker is supplied,
        # require a unique scheduled match and take its official orientation.
        options = [key for key in (away_key, home_key) if key and key in games]
        if len(options) != 1 or (direction == '@' and options[0] != away_key):
            continue
        game_key = options[0]
        kickoff = games.get(game_key)
        if not kickoff or not cutoff < stamp(kickoff):
            continue
        kickoff_stamp = stamp(kickoff).astimezone(ZoneInfo('America/New_York'))
        if kickoff_stamp.weekday() != 6 or not 13 <= kickoff_stamp.hour < 19:
            continue
        player = name.get_text(' ', strip=True)
        link = name.select_one('a[href^="/players/"]')
        provider_id = link['href'] if link is not None else None
        median, ceiling = (number(cell.get_text(strip=True)) for cell in cells[2:4])
        if not norm(player) or median is None or ceiling is None or not -10 <= median <= ceiling <= 120:
            continue
        matches[norm(player), own, game_key].append(dict(
            player=player, team=own, game=game_key, position=position, provider_player=provider_id,
            median_fd=median, p85_fd=ceiling, published_at=published.isoformat(),
            observed_at=cutoff.isoformat(), kickoff=kickoff_stamp.isoformat(), source=PROPSIMS_FD))
    return [rows[0] for rows in matches.values() if len(rows) == 1]


def match_propsims_contest(audit, rows):
    """Match a schedule-verified public board to exact uploaded contest IDs."""
    keys = _contest_keys(audit)
    matches = defaultdict(list)
    for row in rows:
        club = row['team']
        position = 'DEF' if row['position'] in {'DEF', 'DST'} else row['position']
        name = norm(row['player'])
        if position == 'DEF':
            tokens = {norm(TEAMS[club]), norm(TEAMS[club].split()[-1]), norm(club)}
            if name.removesuffix('dst').removesuffix('def') not in tokens:
                continue
            name = 'dst'
        hit = keys[name, club, row['game']]
        if len(hit) != 1 or position not in hit[0]['positions']:
            continue
        player, = hit
        if player['status'] in {'out', 'inactive', 'ir', 'suspended'}:
            continue
        matches[player['player_id']].append(dict(row, player_id=player['player_id'],
                                              daily_fd=player['projection_fd']))
    return ([records[0] for records in matches.values() if len(records) == 1],
            sorted(pid for pid, records in matches.items() if len(records) != 1))


def collect_propsims_reference(audit, *, season, week, slate, cutoff_utc, now=None, include_originals=False, schedule=None):
    """Collect a Sunday FanDuel reference with full contest schedule verification."""
    from nfl_weather import SCOREBOARD, ET, fetch_json, match_schedule

    if slate.weekday() != 6 or not 1 <= week <= 18:
        raise ValueError('PropSims covers Sunday main-slate Classic games.')
    cutoff = stamp(cutoff_utc)
    clock = now if now is not None else lambda: datetime.now(timezone.utc)
    matchups = {game(player['game']) for player in audit['players']}
    schedule_url = f'{SCOREBOARD}?dates={slate:%Y%m%d}'
    try:
        schedule = schedule if schedule is not None else fetch_json(schedule_url)
        week_events = [event for event in schedule['events']
                       if event.get('season', {}).get('year') == season
                       and event.get('season', {}).get('type') == 2
                       and event.get('week', {}).get('number') == week]
        competitions = match_schedule({'events': week_events}, slate, matchups)
        games = {matchup: item['date'] for matchup, item in competitions.items()
                 if item.get('status', {}).get('type', {}).get('state') == 'pre'
                 and 13 <= stamp(item['date']).astimezone(ET).hour < 19}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError('Sunday schedule unavailable or incomplete.') from exc
    if not games or matchups != games.keys():
        raise ValueError('Contest games do not match the selected regular-season Sunday schedule.')
    first_kickoff = min(stamp(kickoff) for kickoff in games.values())
    deadline = min(cutoff, first_kickoff)
    try:
        with urlopen(Request(PROPSIMS_FD, headers={'User-Agent': 'DFSModelReference/2.0'}),
                     timeout=request_timeout(8)) as response:
            if response.geturl() != PROPSIMS_FD:
                raise ValueError('Unexpected reference page redirect.')
            page = response.read(MAX_HTML + 1)
        observed = clock()
        if len(page) > MAX_HTML:
            raise ValueError('Public page exceeds size limit.')
    except OSError as exc:
        raise ValueError('PropSims public reference is unavailable.') from exc
    if observed > cutoff or observed >= first_kickoff:
        raise ValueError('Reference observation missed the decision window.')
    rows = parse_propsims_fanduel(page, week=week, observed_at=observed.isoformat(), games=games)
    fresh = [row for row in rows if observed - timedelta(hours=24) <= stamp(row['published_at'])]
    matched, ambiguous = match_propsims_contest(audit, fresh)
    extras = {'advisory_original': dict(source=PROPSIMS_FD, observed_at=observed.isoformat(),
        sha256=sha256(page).hexdigest(), payload_b64=b64encode(page).decode('ascii'))} if include_originals else {}
    return dict(contest_id=audit['contest_id'], contest_sha256=audit['contest_sha256'],
                daily_sha256=audit['daily_sha256'], season=season, week=week, slate_date=slate.isoformat(),
                cutoff_utc=cutoff_utc, decision_deadline=deadline.isoformat(), observed_at=observed.isoformat(),
                schedule_source=schedule_url, source=PROPSIMS_FD,
                coverage=dict(eligible_games=len(games), schedule_matched_rows=len(rows),
                              fresh_rows=len(fresh), contest_matched_rows=len(matched)),
                rows=matched, ambiguous_ids=ambiguous, **extras,
                purpose='Market-informed median and 85th percentile for research only.')
