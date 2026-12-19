"""Point-in-time research for a reconciled NBA pool. Network sources fail independently."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from functools import lru_cache, partial
from hashlib import sha256
from io import BytesIO
from statistics import median
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import unquote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import pandas as pd
import pdfplumber

from cross_slate_identity import nba_roster_key
from execution_budget import acquire_sources, acquired, request_timeout
from model import consensus, norm
from evidence import independent_forecasts, publication_times, unconditional_mask, validate_sources, retrieval_review
from prelock import (official_changes, official_state_history, team_opportunity_changes, REQUIRED,
                     OFFICIAL_STATUS, apply_prelock, review_prelock_evidence)
from slate_import import contest_player_keys, matchup_key, player_key, team_code
from nba_official_box import confirmed_dnp, played_minutes, validate_final_box
from nba_missing_baseline import apply_missing_baseline, dated_unconditional, official_rate_samples, usable_daily


ET = ZoneInfo('America/New_York')
INJURY_INDEX = 'https://www.nba.com/players/injury-report'
INJURY_HOST = 'https://ak-static.cms.nba.com'
NBA_WEB = 'https://www.nba.com'
RW_LINEUPS = 'https://www.rotowire.com/basketball/nba-lineups.php'
RW_MINUTES = 'https://www.rotowire.com/basketball/projected-minutes.php'
DFF = 'https://www.dailyfantasyfuel.com/nba/projections/fanduel/'
REPORT_FILENAME = re.compile(r'/referee/injury/Injury-Report_(\d{4}-\d{2}-\d{2})_(\d{1,2}_\d{2}[AP]M)\.pdf$')
GAME_ID = re.compile(r'\d{10}')
STATUS = re.compile(r'^(out|available|probable|questionable|doubtful)\b', re.I)
HISTORY_COLUMNS = ['player', 'season_mpg', 'last5_mpg', 'last10_mpg',
                   'history_games', 'history_latest', 'history_source', 'recent_starts']


def fetch(url):
    request = Request(url, headers={'User-Agent': 'DFS Model 2.0 research (+public NBA data)'})
    with urlopen(request, timeout=request_timeout(5)) as response:
        data = response.read(6 * 1024 * 1024 + 1)
    if len(data) > 6 * 1024 * 1024:
        raise ValueError('Research response exceeds size limit')
    return data


def _numerical_capture(raw, url, slate):
    """Record the actual response read for shadow comparison, including cache reuse."""
    return dict(url=url, sha256=sha256(raw).hexdigest(), slate_date=slate.isoformat(),
                retrieved_at=datetime.now(ET).isoformat())


def archive_reference_rows(raw, url, slate, records, capture_sink=None, *, published=None, basis='unknown', capture=None):
    """Preserve exact response bytes and parsed observations; never grant scoring status."""
    from base64 import b64encode
    capture = capture or _numerical_capture(raw, url, slate)
    if capture_sink is not None:
        capture_sink[capture['sha256']] = dict(capture, payload_b64=b64encode(raw).decode('ascii'))
    return [dict(row, source=url, slate_date=slate.isoformat(), numerical_capture=capture,
                 retrieved_at=capture['retrieved_at'], published_at=published.isoformat() if published is not None else None,
                 projection_basis=basis) for row in records]


def fetch_paired_provider(url):
    """One bounded retry for transient transport/server failures only.

    Never retry access denial, rate limits, malformed data or stale forecasts.
    The provider's original timestamp must still pass its normal validation.
    """
    return _retry_transient(fetch, url)


def _retry_transient(load, url):
    try:
        return load(url)
    except HTTPError as exc:
        if exc.code not in {500, 502, 503, 504}:
            raise
    except URLError as exc:
        if not isinstance(exc.reason, (TimeoutError, ConnectionError)):
            raise
    except (TimeoutError, ConnectionError):
        pass
    return load(url)


def injury_report_timestamp(url, slate, cutoff):
    if not url.startswith(INJURY_HOST + '/'):
        return None
    match = REPORT_FILENAME.search(url)
    if not match:
        return None
    stamp = datetime.strptime(' '.join(match.groups()), '%Y-%m-%d %I_%M%p').replace(tzinfo=ET)
    return stamp if slate - timedelta(days=1) <= stamp.date() <= slate and stamp <= cutoff else None


def report_links(html, slate, as_of):
    soup = BeautifulSoup(html, 'html.parser')
    reports = []
    for link in soup.find_all('a', href=True):
        url = unquote(link['href'])
        if url.startswith('/referee/'):
            url = INJURY_HOST + url
        stamp = injury_report_timestamp(url, slate, as_of)
        if stamp is not None:
            reports.append((stamp, url))
    return sorted(set(reports), reverse=True)


def injury_records(document, slate, as_of, source):
    # The PDF carries game date/team across sparsely repeated rows and continuation pages.
    game_date, game, team = None, '', ''
    records, bounds = [], None
    with pdfplumber.open(BytesIO(document)) as pdf:
        for page in pdf.pages:
            lines = page.extract_text_lines(layout=False, x_tolerance=.65)
            header = next((line for line in lines if 'Player Name' in line['text']
                           and 'Current Status' in line['text']), None)
            words = page.extract_words(x_tolerance=.65)
            if header is not None:
                starts = {word['text']: word['x0'] for word in words if abs(word['top'] - header['top']) < 2}
                if {'Matchup', 'Team', 'Player', 'Current', 'Reason'} <= starts.keys():
                    bounds = [starts[key] - 3 for key in ('Matchup', 'Team', 'Player', 'Current', 'Reason')]
            if bounds is None:
                continue
            for line in lines:
                if header is not None and line['top'] <= header['top']:
                    continue
                # Continuation pages omit the team and matchup for the first
                # injury rows. The centered title/footer can occupy the team
                # column, but neither is a new team boundary.
                if re.fullmatch(r'Page\s+\d+\s+of\s+\d+', line['text'].strip(), re.I) or line['text'].startswith('Injury Report:'):
                    continue
                columns = [''] * 6
                for word in words:
                    if abs(word['top'] - line['top']) < 2:
                        index = sum(word['x0'] >= bound for bound in bounds)
                        columns[index] = (columns[index] + ' ' + word['text']).strip()
                timing, matchup, club, name, status, _ = columns
                match_date = re.search(r'\d{2}/\d{2}/\d{4}', timing)
                if match_date:
                    game_date = datetime.strptime(match_date[0], '%m/%d/%Y').date()
                    game, team = '', ''
                if '@' in matchup:
                    game = '@'.join(team_code(code) for code in matchup.split('@'))
                    team = ''
                if club:
                    code = team_code(club.replace(' NOT YET SUBMITTED', '').replace(' NONE', ''))
                    team = code
                status = STATUS.match(status)
                if game_date != slate or not team or team not in game.split('@') or not status or ',' not in name:
                    continue
                last, first = name.split(',', 1)
                records.append(dict(player=f'{first.strip()} {last.strip()}', team=team, game=game,
                                    source=source, independent_group='nba', observed_at=as_of.isoformat(),
                                    official=True, status=status[1].lower(), starter='', role='', minutes=None))
    return records


@lru_cache(maxsize=96)
def _prior_injury_document(url, load, window):
    """Share recent historical downloads across concurrent slate refreshes."""
    return load(url), datetime.now(ET).isoformat()


def league_injuries(slate, as_of):
    reports = report_links(_retry_transient(fetch, INJURY_INDEX), slate, as_of)
    if not reports:
        raise ValueError('No dated NBA injury report found')
    def read_report(stamp, url, document, received):
        digest = sha256(document).hexdigest()
        return [dict(row, published_at=stamp.isoformat(), retrieved_at=received,
                     raw_sha256=digest, slate_date=slate.isoformat())
                for row in injury_records(document, slate, stamp, url)]

    stamp, url = reports[0]
    document = _retry_transient(fetch, url)
    rows = read_report(stamp, url, document, datetime.now(ET).isoformat())
    detail = f'{len(rows)} entries · issued {stamp:%b %d %I:%M %p ET}'
    # Preserve the transition history for the forecast window. A repeated
    # listing in the two newest reports cannot date the first announcement.
    def identity(row):
        return (player_key(row['player']), row['team'], matchup_key(row['game']))

    current = {identity(row) for row in rows}
    if not current:
        return rows, detail
    start = as_of - timedelta(hours=6)
    earlier = [report for report in reports[1:] if report[0] >= start]
    anchor = next((report for report in reports[1:] if report[0] < start), None)
    if anchor is not None:
        earlier.append(anchor)
    window = int(datetime.now(ET).timestamp()) // 300

    def read_prior(report):
        prior_stamp, prior_url = report
        try:
            document, received = _prior_injury_document(prior_url, fetch, window)
            return [row for row in read_report(prior_stamp, prior_url, document, received) if identity(row) in current]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    reports = acquire_sources([partial(read_prior, report) for report in reversed(earlier)], workers=4)
    history = [group for future in reports if future is not None and (group := acquired(future))]
    if history:
        return [row for group in history for row in group] + rows, detail + f' · compared with {len(history)} earlier reports'
    return rows, detail


def decode_nba_page(raw):
    data = BeautifulSoup(raw, 'html.parser').select_one('#__NEXT_DATA__')
    if data is None or not data.string:
        raise ValueError('NBA page has no structured data')
    return json.loads(data.string)['props']['pageProps']


def nba_page(url):
    return decode_nba_page(fetch(url))


def games_for_date(day, *, load_page=None):
    data = (load_page or nba_page)(f'{NBA_WEB}/games?date={day}')
    if data['selectedDate'] != day.isoformat():
        raise ValueError('NBA schedule returned a different date')
    return [card['cardData'] for module in data['gameCardFeed']['modules']
            for card in module.get('cards', []) if card.get('cardData', {}).get('gameId')]


def final_schedule_entries(entries):
    """Keep dated, final schedule entries with a unique game and matchup."""
    candidates = []
    for entry in entries:
        game_id = str(entry.get('gameId', ''))
        away, home = [team_code((entry.get(side) or {}).get('teamTricode', ''))
                      for side in ('awayTeam', 'homeTeam')]
        if away and home and away != home and GAME_ID.fullmatch(game_id):
            candidates.append((game_id, away, home, entry))
    ids = Counter(row[0] for row in candidates)
    matchups = Counter(matchup_key(f'{away}@{home}') for _, away, home, _ in candidates)
    return [(game_id, away, home, entry) for game_id, away, home, entry in candidates
            if entry.get('gameStatus') == 3 and ids[game_id] == matchups[matchup_key(f'{away}@{home}')] == 1]


def load_final_box(day, game_id, away, home, *, schedule=None, load_page=None):
    """Acquire one exact league web box and admit only a complete official final."""
    url = f'{NBA_WEB}/game/{away.lower()}-vs-{home.lower()}-{game_id}/box-score'
    game = _retry_transient(load_page or nba_page, url)['game']
    validate_final_box(game, day, game_id, away, home, schedule=schedule)
    return game, url


def rotation_box_details(players, inactives):
    """Capture only explicit participation and absences from a final team box."""
    identities: dict[str, set[str]] = {}
    played, absent = set(), set()
    for roster, inactive in ((players, False), (inactives, True)):
        for player in roster:
            name = f"{player.get('firstName', '')} {player.get('familyName', '')}".strip()
            if not name or not player.get('personId'):
                continue
            key = player_key(name)
            identities.setdefault(key, set()).add(str(player['personId']))
            if confirmed_dnp(player, inactive=inactive):
                absent.add(key)
            if not inactive and played_minutes((player.get('statistics') or {}).get('minutes')):
                played.add(key)
    ambiguous = {key for key, ids in identities.items() if len(ids) != 1}
    return played - ambiguous, absent - played - ambiguous


def read_box(game, url):
    away, home = (game[key] for key in ('awayTeam', 'homeTeam'))
    game_code = f"{team_code(away['teamTricode'])}@{team_code(home['teamTricode'])}"
    rows = []
    game_day = pd.to_datetime(game.get('gameTimeUTC'), utc=True, errors='coerce')
    if pd.isna(game_day) or game.get('gameStatus') != 3:
        return rows
    observed_final = datetime.now(ET).isoformat()
    from nba_matchup_context import team_box_context
    context = team_box_context(game)
    for club in (away, home):
        team = team_code(club['teamTricode'])
        players = club.get('players', [])
        played, absent = rotation_box_details(players, club.get('inactives', []))
        for player in players:
            name = f"{player.get('firstName', '')} {player.get('familyName', '')}".strip()
            stats = player.get('statistics') or {}
            minutes = played_minutes(stats.get('minutes'))
            if name and minutes:
                rows.append(dict(player=name, team=team, game=game_code, minutes=minutes,
                                 game_date=game_day.tz_convert(ET).date(),
                                 game_id=str(game.get('gameId') or ''), position=player.get('position'),
                                 effective_at=observed_final, effective_basis='verified_final_observation',
                                 retrieved_at=observed_final, published_at=None,
                                 started=str(player['starter']) == '1' if 'starter' in player else None,
                                 nba_id=str(player.get('personId') or ''), source=url,
                                 teammates_played=tuple(sorted(played)), teammates_absent=tuple(sorted(absent)),
                                 **context.get(team, {}),
                                 **{key: stats.get(key) for key in ('points', 'reboundsTotal', 'assists',
                                     'steals', 'blocks', 'turnovers', 'fieldGoalsAttempted', 'freeThrowsAttempted')}))
    return rows


def recent_boxscores(slate, games, *, game_limit=3, days_back=7, box_cache=None,
                     include_schedule_ranks=False, load_page=None):
    teams = {team for game in games for team in game.split('@')}
    previous = {team: [] for team in teams}
    regular_count = Counter()
    schedule_loaded = 0
    prior_ranks = {}
    prior_regular_ranks = {}
    schedules = {}
    uninterrupted = True

    def dates(day):
        try:
            return (games_for_date(day) if load_page is None else games_for_date(day, load_page=load_page)), True
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return [], False

    def load(item):
        day, game_id, away, home = item
        if box_cache is not None:
            cached = box_cache.get(item)
            if cached is not None:
                return cached, True
        try:
            game, url = load_final_box(day, game_id, away, home, schedule=schedules[item], load_page=load_page)
            rows = read_box(game, url)
            if box_cache is not None:
                box_cache.put(item, rows)
            return rows, False
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return [], False

    days = [slate - timedelta(days=index) for index in range(1, days_back + 1)]
    date_futures = acquire_sources([partial(dates, day) for day in days], workers=12)
    for day, response in zip(days, date_futures):
        entries, ok = acquired(response) if response is not None else ([], False)
        schedule_loaded += int(ok)
        uninterrupted = uninterrupted and ok
        for game_id, away, home, game in final_schedule_entries(entries):
            for team in {away, home} & teams:
                if len(previous[team]) < game_limit:
                    item = (day, game_id, away, home)
                    schedules[item] = game
                    previous[team].append(item)
                    if include_schedule_ranks and uninterrupted:
                        prior_ranks[game_id,team] = len(previous[team])
                        if game_id.startswith('002'):
                            regular_count[team] += 1
                            prior_regular_ranks[game_id,team] = regular_count[team]
    scheduled = sorted({game for rows in previous.values() for game in rows})
    box_futures = acquire_sources([partial(load, item) for item in scheduled], workers=12)
    responses = [acquired(future) if future is not None else ([], False) for future in box_futures]
    cached_count = sum(hit for _, hit in responses)
    status = (f'{sum(bool(rows) for rows, _ in responses)}/{len(scheduled)} final box scores · '
              f'{schedule_loaded}/{len(days)} dated schedule pages reached')
    if box_cache is not None:
        status += f' · {cached_count} recently verified final boxes reused'
    if not include_schedule_ranks:
        return [row for rows, _ in responses for row in rows], status
    annotated = []
    for (_, game_id, away, home), (rows, _) in zip(scheduled,responses):
        for row in rows:
            rank = prior_ranks.get((game_id,row['team']))
            regular_rank = (prior_regular_ranks.get((game_id, row['team']))
                            if row.get('game_id') == game_id and row.get('game') == f'{away}@{home}' else None)
            annotated.append(dict(row, prior_team_game_rank=rank, prior_team_regular_game_rank=regular_rank))
    return annotated, status


def rotowire_starter_research(slate, as_of, *, expected_sink=None):
    """Read the free lineups page without also requesting projected minutes."""
    if slate != as_of.astimezone(ET).date():
        raise ValueError('Live starters require today’s slate')
    raw = fetch(RW_LINEUPS)
    retrieved = datetime.now(ET)
    lineups = BeautifulSoup(raw, 'html.parser')
    main = lineups.select_one('main[data-gamedate]')
    if main is None or main['data-gamedate'] != slate.isoformat():
        raise ValueError('RotoWire returned a different slate')
    notes, pretip_teams = [], {}
    digest = sha256(raw).hexdigest()
    for game in main.select('.lineup.is-nba'):
        tip = game.select_one('.lineup__time')
        stamp = re.fullmatch(r'(\d{1,2}:\d{2} [AP]M) ET', tip.get_text(strip=True)) if tip else None
        if not stamp or datetime.combine(slate, datetime.strptime(stamp[1], '%I:%M %p').time(), ET) <= max(as_of, retrieved):
            continue
        teams = []
        for side in ('is-visit', 'is-home'):
            club = game.select_one(f'.lineup__team.{side} img[alt]')
            teams.append(team_code(club['alt']) if club else '')
        if not all(teams):
            continue
        matchup = '@'.join(teams)
        for team, side in zip(teams, ('is-visit', 'is-home')):
            pretip_teams[team] = matchup
            roster = game.select_one(f'.lineup__list.{side}')
            declared = roster.select_one('.lineup__status.is-confirmed') if roster else None
            expected = (declared is None and roster is not None and
                        roster.select_one('.lineup__status.is-expected') is not None)
            if declared is None and (not expected or expected_sink is None):
                continue
            starters = []
            for row in roster.find_all('li', recursive=False):
                if 'lineup__title' in row.get('class', []) or row.select_one('button'):
                    break
                player = row.select_one('.lineup__pos + a[title]')
                if player:
                    starters.append(player['title'])
            if len(set(starters)) == len(starters) == 5:
                if expected:
                    expected_sink.extend(dict(player=name, team=team, game=matchup, source=RW_LINEUPS,
                                              retrieved_at=retrieved.isoformat(), slate_date=slate.isoformat(),
                                              raw_sha256=digest) for name in starters)
                    continue
                notes.extend(dict(player=name, team=team, game=matchup, source=RW_LINEUPS,
                                  independent_group='rotowire', observed_at=retrieved.isoformat(),
                                  retrieved_at=retrieved.isoformat(), official=True,
                                  published_at=None, capture_sha256=digest, slate_date=slate.isoformat(),
                                  status='', starter='starter', role='', minutes=None) for name in starters)
    return notes, pretip_teams


def rotowire_research(slate, as_of, *, expected_sink=None):
    notes, pretip_teams = rotowire_starter_research(slate, as_of, expected_sink=expected_sink)
    try:
        raw_minutes = fetch(RW_MINUTES)
        capture = _numerical_capture(raw_minutes, RW_MINUTES, slate)
    except OSError:
        return notes, f'{len(notes)} starters reported confirmed · public minutes unavailable'
    workload, dated = parse_rotowire_minutes(raw_minutes, slate, pretip_teams)
    # The independently dated lineup page cannot date a different response.
    provenance = {'numerical_capture': capture} if dated else {'reference_capture': capture}
    notes.extend(dict(row, source=RW_MINUTES, independent_group='rotowire', observed_at=None,
                      retrieved_at=capture['retrieved_at'], published_at=None, official=False, status='', starter='',
                      slate_scope_verified=dated, **provenance) for row in workload)
    basis = 'dated, publication unverified' if dated else 'reference only, board date unverified'
    return notes, (f'{sum(bool(row["starter"]) for row in notes)} starters reported confirmed'
                   f' · {len(workload)} public minutes estimates ({basis})')


def parse_rotowire_minutes(raw, slate, games_by_team):
    """Reproduce workload from provider bytes and report if that board identifies the date."""
    minutes_page = BeautifulSoup(raw, 'html.parser')
    dated_minutes = minutes_page.select('main[data-gamedate]')
    if dated_minutes and {board['data-gamedate'] for board in dated_minutes} != {slate.isoformat()}:
        return [], False
    dated = len(dated_minutes) == 1
    if dated_minutes and not dated:
        return [], False
    board = dated_minutes[0] if dated else minutes_page
    notes = []
    for club in board.select('.proj-min-box'):
        logo = club.select_one('.lineup__team img[alt]')
        team = team_code(logo['alt']) if logo else ''
        if team not in games_by_team:
            continue
        for row in club.select('.lineups-viz__player'):
            player = row.select_one('.lineups-viz__player-name a')
            mins = row.select_one('[data-proj]')
            group = row.parent.parent.select_one('.lineups-viz__title')
            if player is None or mins is None or group is None or not re.fullmatch(r'\d{1,2}', mins['data-proj']):
                continue
            minutes = int(mins['data-proj'])
            label = group.get_text(strip=True).lower()
            if not 0 < minutes <= 48 or label not in {'starters', 'bench'}:
                continue
            notes.append(dict(player=player.get_text(strip=True), team=team, game=games_by_team[team],
                              role='Projected starter' if label == 'starters' else 'Projected bench',
                              minutes=minutes))
    return notes, dated


def dff_projections(slate, as_of):
    raw = fetch(DFF)
    capture = _numerical_capture(raw, DFF, slate)
    return parse_dff_capture(raw, slate, as_of, capture)


def parse_dff_capture(raw, slate, as_of, capture, *, allow_same_slate_history=False):
    """Reparse the original dated public FD board; do not infer a mean basis."""
    soup = BeautifulSoup(raw, 'html.parser')
    heading = soup.find('h1')
    boards = [table for table in soup.find_all('table')
              if any(th.get_text(' ', strip=True) == 'FD FP PROJECTED' for th in table.find_all('th'))]
    if len(boards) != 1 or (heading is not None and heading.get_text(' ', strip=True).casefold() != 'fanduel nba projections'):
        raise ValueError('Daily Fantasy Fuel FanDuel NBA projection board could not be verified.')
    html_text = soup.get_text(' ', strip=True)
    match = re.search(r'Updated At:\s*([A-Z][a-z]{2}, [A-Z][a-z]{2} \d+, \d{4}, \d{1,2}:\d{2} [AP]M) ET', html_text, re.I)
    if not match:
        raise ValueError('Independent projection update time unavailable')
    stamp = datetime.strptime(match[1], '%a, %b %d, %Y, %I:%M %p').replace(tzinfo=ET)
    if (stamp.date() != slate or stamp > as_of
            or not allow_same_slate_history and stamp < as_of - timedelta(hours=6)):
        raise ValueError('Independent projections are stale or for another day')
    rows = []
    for row in boards[0].select('tr.projections-listing[data-start_date][data-ppg_proj]'):
        if row['data-start_date'] != slate.isoformat():
            continue
        team, opponent = [team_code(row.get(key, '')) for key in ('data-team', 'data-opp')]
        points = row['data-ppg_proj']
        name = row.get('data-name', '')
        if not (name and team and opponent and re.fullmatch(r'\d+(?:\.\d+)?', points)):
            continue
        salary = row.get('data-salary', '')
        # The dated board does not attest whether the forecast includes DNP risk.
        # Preserve its legacy DAILY comparison while withholding a fallback vote.
        rows.append(dict(player=name, team=team, game=f'{team}@{opponent}', points=float(points),
                         source=DFF, observed_at=stamp.isoformat(), published_at=stamp.isoformat(),
                         projection_basis='unconditional', fallback_basis_attested=False,
                         **({'provider_fd_salary': int(salary)} if salary.isdecimal() and int(salary) > 0 else {}),
                         numerical_capture=capture))
    if not rows:
        raise ValueError('Public projection table unavailable')
    return rows, f'{len(rows)} public projections · updated {stamp:%I:%M %p ET}'


PROPSIMS = 'https://propsims.com/nba/dfs/'



def propsims_distribution(row, median):
    """Read labeled FanDuel quantiles, not DraftKings or conditional medians."""
    table = row.find_parent('table')
    if table is None:
        return {}
    headers = [item.get_text(' ', strip=True).casefold() for item in table.select('thead th')]
    cells = row.find_all('td', recursive=False)
    if ('fd median' not in headers or len(headers) != len(cells)
            or len(set(headers)) != len(headers)):
        return {}
    fields = dict(zip(headers, cells))
    def number(label, percent=False):
        item = fields.get(label)
        if item is None:
            return None
        text = item.get_text(strip=True)
        if percent:
            if not text.endswith('%'):
                return None
            text = text[:-1]
        try:
            value = float(text)
        except ValueError:
            return None
        limit = 100 if percent else 150
        return value if 0 <= value <= limit else None

    floor, ceiling = number('floor'), number('ceiling')
    probability, conditional = number('p(play)', True), number('if plays')
    result = {}
    if floor is not None and ceiling is not None and floor <= median <= ceiling:
        result.update(fd_p10=floor, fd_p85=ceiling)
    if probability is not None:
        result['play_probability'] = probability / 100
    if conditional is not None:
        result['conditional_fd_median'] = conditional
    return result


def propsims_research(slate, as_of):
    raw = fetch_paired_provider(PROPSIMS)
    capture = _numerical_capture(raw, PROPSIMS, slate)
    (notes, points), detail = _parse_propsims_board(raw, slate, as_of)
    for row in notes:
        row['numerical_capture'] = dict(capture, published_at=row['observed_at'],
                                        forecast_statistic='overall_median',
                                        projection_basis='unconditional')
    for row in points:
        row['numerical_capture'] = capture
    return (notes, points), detail


def _parse_propsims_board(raw, slate, as_of, *, next_day_preview=False, allow_same_slate_history=False):
    soup = BeautifulSoup(raw, 'html.parser')
    heading = soup.select_one('h1')
    clock = soup.select_one('.updstamp time[datetime]')
    if heading is None or clock is None or not heading.get_text(strip=True).endswith(
        f'{slate:%A, %B} {slate.day}'
    ):
        raise ValueError('PropSims slate date unavailable')
    # The slate heading identifies the target day; a fresh model run can
    # legitimately have been published before midnight on the preceding day.
    published = datetime.fromisoformat(clock['datetime'])
    if published.tzinfo is None or as_of.tzinfo is None:
        raise ValueError('PropSims requires timezone-aware publication and review times')
    stamp = published.astimezone(ET)
    review_day = as_of.astimezone(ET).date()
    expected_day = review_day + timedelta(days=1) if next_day_preview else review_day
    if (slate != expected_day
            or stamp.date() not in {slate, slate - timedelta(days=1)}
            or stamp > as_of or not allow_same_slate_history and stamp < as_of - timedelta(hours=6)):
        raise ValueError('PropSims projections are stale or not for the current slate')
    notes, projections = [], []
    for cell in soup.select('td[data-f="fd_p50"][data-v]'):
        row = cell.find_parent('tr')
        if row is None:
            continue
        name = row.select_one('.player a')
        matchup = row.select_one('.player .msub')
        minutes_cell = row.select_one('td[data-f="min_p50"][data-v]')
        if name is None or matchup is None or minutes_cell is None:
            continue
        scope = matchup.get_text(strip=True)
        excluded = scope.endswith(' · not on main slate')
        match = re.fullmatch(r'([A-Z]{2,3})\s*·.*?\s+(?:vs|@)\s+([A-Z]{2,3})', scope.removesuffix(' · not on main slate'))
        if not match:
            continue
        team, opponent = map(team_code, match.groups())
        try:
            points, minutes = float(cell['data-v']), float(minutes_cell['data-v'])
        except (ValueError, TypeError):
            continue
        if not name.get_text(strip=True) or not team or not opponent or team == opponent or not (0 <= points <= 150 and 0 <= minutes <= 60):
            continue
        salary_cell = row.select_one('td[data-f="fd_sal"][data-v]')
        salary = salary_cell['data-v'] if salary_cell else ''
        common = dict(player=name.get_text(strip=True), team=team, game=f'{team}@{opponent}',
                      source=PROPSIMS, observed_at=stamp.isoformat(),
                      **({'provider_slate_scope': 'outside_main'} if excluded else {}),
                      **({'provider_fd_salary': int(salary)} if salary.isdecimal() and int(salary) > 0 else {}))
        projections.append(dict(common, points=points, paired_minutes=minutes, published_at=stamp.isoformat(),
                                projection_basis='unconditional', forecast_statistic='overall_median',
                                **propsims_distribution(row, points)))
        notes.append(dict(common, independent_group='propsims', official=False, status='',
                          starter='', role='', minutes=minutes))
    if not projections:
        raise ValueError('PropSims FanDuel table unavailable')
    return (notes, projections), f'{len(projections)} minutes and FanDuel estimates · updated {stamp:%I:%M %p ET}'


ROTOGRINDERS = 'https://rotogrinders.com/projected-stats/nba'


def rotogrinders_research(slate, as_of):
    raw = fetch_paired_provider(ROTOGRINDERS)
    capture = _numerical_capture(raw, ROTOGRINDERS, slate)
    return parse_rotogrinders_capture(raw, slate, as_of, capture)


def parse_rotogrinders_capture(raw, slate, as_of, capture, *, schedule=(), allow_same_slate_history=False):
    """Reconcile public projection rows with the dated filters and original schedule."""
    soup = BeautifulSoup(raw, 'html.parser')
    label = soup.find(string=lambda value: value and value.strip() == 'FPTS Updated')
    clock = label.parent.parent.select_one('[data-role="localtime"][data-value]') if label else None
    if clock is None:
        raise ValueError('RotoGrinders update time unavailable')
    published = datetime.fromisoformat(clock['data-value'])
    if published.tzinfo is None or as_of.tzinfo is None:
        raise ValueError('RotoGrinders requires timezone-aware publication and review times')
    stamp = published.astimezone(ET)
    # Exact dated pre-tip schedule rows below identify the target slate.
    # A fresh previous-evening publication can cover that slate.
    if (slate != as_of.astimezone(ET).date()
            or stamp.date() not in {slate, slate - timedelta(days=1)}
            or stamp > as_of or not allow_same_slate_history and stamp < as_of - timedelta(hours=6)):
        raise ValueError('RotoGrinders estimates are stale or not for the current slate')
    games = {}
    aggregate_ids = set()
    for item in soup.select('[data-field="schedule"][data-value]'):
        label = item.get_text(strip=True)
        token = item['data-value']
        if (re.fullmatch(r'\d+(?:\|\d+)+', token)
                and re.fullmatch(rf'{slate.isoformat()} \d{{1,2}}:\d{{2}}[ap]m', label, re.I)):
            aggregate_ids.update(token.split('|'))
        match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}) (\d{1,2}:\d{2}[ap]m) \(([A-Z]+) @ ([A-Z]+)\)',
                             label, re.I)
        if not item['data-value'].isdigit() or not match or match[1] != slate.isoformat():
            continue
        tip = datetime.strptime(f'{match[1]} {match[2]}', '%Y-%m-%d %I:%M%p').replace(tzinfo=ET)
        if as_of < tip:
            games[item['data-value']] = tuple(map(team_code, match.groups()[2:]))
    scheduled = defaultdict(set)
    for fixture in schedule:
        away = team_code(fixture.get('awayTeam', {}).get('teamTricode', ''))
        home = team_code(fixture.get('homeTeam', {}).get('teamTricode', ''))
        clock = publication_times(pd.Series([fixture.get('gameTimeUtc')])).iloc[0]
        if (away and home and away != home and pd.notna(clock)
                and clock.tz_convert(ET).date() == slate and as_of < clock
                and fixture.get('gameStatus') in (1, '1')):
            scheduled[frozenset((away, home))].add((away, home))

    notes, projections = [], []
    weights = {'PTS': 1, 'REB': 1.2, 'AST': 1.5, 'STL': 3, 'BLK': 3, 'TO': -1}
    for table in soup.select('table'):
        columns = [heading.get_text(strip=True) for heading in table.select('thead th')]
        if not {'TEAM', 'OPP', 'MINUTES', *weights}.issubset(columns):
            continue
        for row in table.select('tbody tr[data-schedule]'):
            source_game = row['data-schedule']
            matchup = games.get(source_game)
            cells = [cell.get_text(strip=True) for cell in row.find_all('td', recursive=False)]
            name = row.select_one('a[data-role="modal"]')
            if not name or len(cells) != len(columns):
                continue
            fields = dict(zip(columns, cells))
            team, opponent = map(team_code, (fields['TEAM'], fields['OPP']))
            clubs = frozenset((team, opponent))
            if matchup is None and source_game in aggregate_ids and len(scheduled.get(clubs, ())) == 1:
                matchup, = scheduled[clubs]
            if not team or not opponent or matchup is None or clubs != set(matchup):
                continue
            try:
                minutes = float(fields['MINUTES'])
                stats = {key: float(fields[key]) for key in weights}
            except ValueError:
                continue
            if not 0 <= minutes <= 48 or not all(0 <= value <= 150 for value in stats.values()):
                continue
            common = dict(player=name.get_text(strip=True), team=team, game='@'.join(matchup),
                          source=ROTOGRINDERS, observed_at=stamp.isoformat(), fallback_basis_attested=False)
            notes.append(dict(common, independent_group='rotogrinders', official=False,
                              status='', starter='', role='', minutes=minutes,
                              numerical_capture=dict(capture, published_at=stamp.isoformat())))
            projections.append(dict(common, points=round(sum(stats[key] * weight for key, weight in weights.items()), 2),
                                    paired_minutes=minutes, published_at=stamp.isoformat(), projection_basis='unconditional',
                                    numerical_capture=capture))
    if not notes:
        raise ValueError('No verifiable public RotoGrinders estimates for upcoming games')
    return (notes, projections), f'{len(notes)} pre-tip estimates · updated {stamp:%I:%M %p ET}'


NBA_HOUSE = 'https://nbahouse.net/minutes'


def nba_house_minutes(slate, as_of):
    # Explicit date avoids the provider's default board lag around midnight.
    # Do not retrieve historical pages as fresh pre-lock evidence.
    if slate < as_of.astimezone(ET).date():
        raise ValueError('Historical NBA House minutes are not fresh pre-tip evidence')
    url = f'{NBA_HOUSE}/{slate.isoformat()}'
    raw = fetch(url)
    capture = _numerical_capture(raw, url, slate)
    notes = [dict(row, source=NBA_HOUSE, observed_at=None, independent_group='nba-house',
                  retrieved_at=capture['retrieved_at'], published_at=None, official=False, status='', starter='', role='',
                  numerical_capture=capture) for row in parse_nba_house_minutes(raw, slate, as_of)]
    return (notes, []), f'{len(notes)} pre-tip minutes estimates · observed {as_of:%I:%M %p ET}'


def parse_nba_house_minutes(raw, slate, as_of):
    """Read a dated NBA House board preserved from a permitted source capture."""
    soup = BeautifulSoup(raw, 'html.parser')
    heading = soup.select_one('.minutes-page h1')
    if heading is None or datetime.strptime(heading.get_text(strip=True), '%A %d %B %Y').date() != slate:
        raise ValueError('NBA House slate date unavailable')
    notes = []
    for card in soup.select('article.mins-card[id]'):
        away, sep, home = card['id'].partition('-at-')
        away, home = team_code(away), team_code(home)
        clock = card.select_one('header time[datetime]')
        if not sep or not away or not home or not clock:
            continue
        tip = datetime.fromisoformat(clock['datetime']).astimezone(ET)
        if tip.date() != slate or not as_of < tip:
            continue
        for side in card.select('.mins-team[data-mins-side]'):
            team = {'away': away, 'home': home}.get(side['data-mins-side'])
            if not team:
                continue
            for row in side.select('table.mins-table tbody tr'):
                player, estimate = row.select_one('.nm-t'), row.select_one('.mproj b')
                if player is None or estimate is None or not estimate.get_text(strip=True).isdigit():
                    continue
                minutes = int(estimate.get_text(strip=True))
                if 0 <= minutes <= 48:
                    notes.append(dict(player=player.get_text(strip=True), team=team, game=f'{away}@{home}',
                                      minutes=minutes))
    if not notes:
        raise ValueError('No NBA House minutes for upcoming games')
    return notes


LINEUPEXPERTS_TODAY = 'https://www.lineupexperts.com/basketball/projections?flt_pos=Utility&flt_proj_time_period=Today'


def lineupexperts_reference(slate, today, *, capture_sink=None):
    """Read public reference estimates without treating the page as a dated feed."""
    if slate != today:
        return []
    raw = fetch(LINEUPEXPERTS_TODAY)
    capture = _numerical_capture(raw, LINEUPEXPERTS_TODAY, slate)
    records = parse_lineupexperts_reference(raw, slate)
    return archive_reference_rows(raw, LINEUPEXPERTS_TODAY, slate, records, capture_sink, capture=capture)


def parse_lineupexperts_reference(raw, slate):
    """Reproduce the exact FanDuel stat conversion from preserved response bytes."""
    soup = BeautifulSoup(raw, 'html.parser')
    if not soup.title or not soup.title.get_text(strip=True).lower().endswith('for today'):
        raise ValueError('LineupExperts Today view unavailable')
    # The relative Today heading alone can describe yesterday near midnight.
    # Require the provider's own dated filter to agree with the selected slate.
    date_labels = set(re.findall(r'\bToday\s*\((\d{1,2})/(\d{1,2})\)', soup.get_text(' ', strip=True)))
    if date_labels != {(str(slate.month), str(slate.day))}:
        raise ValueError('LineupExperts Today filter date does not match the contest')
    weights = {'PTS': 1, 'RB': 1.2, 'AST': 1.5, 'STL': 3, 'BLK': 3, 'TO': -1}
    records = []
    for table in soup.select('table'):
        headers = [col.get_text(' ', strip=True) for col in table.select('thead th')]
        if not {'Player', 'Game Details', *weights}.issubset(headers):
            continue
        for row in table.select('tbody tr'):
            name = row.select_one('.projectionsPlayerCell .hideForMobile')
            club = row.select_one('.projectionsPlayerCell small')
            cells = row.find_all('td', recursive=False)
            if not name or not club or len(cells) != len(headers):
                continue
            fields = dict(zip(headers, cells))
            matchup = fields['Game Details'].select_one('li')
            team = team_code(club.get_text(strip=True).strip('()').split(' - ', 1)[0])
            match = re.match(r'^(?:vs\.?|@|at)\s*([A-Z]{2,3})\b', matchup.get_text(' ', strip=True)) if matchup else None
            opponent = team_code(match[1]) if match else ''
            if not team or not opponent or team == opponent:
                continue
            try:
                stats = {key: float(fields[key].get_text(strip=True)) for key in weights}
            except ValueError:
                continue
            if all(0 <= value <= 150 for value in stats.values()):
                records.append(dict(player=name.get_text(strip=True), team=team, game=f'{team}@{opponent}',
                                    reference_fd=round(sum(stats[key] * weight for key, weight in weights.items()), 2)))
    if not records:
        raise ValueError('LineupExperts reference table unavailable')
    return records


FANTASY_SPORTS_EDGE = 'https://fantasysportsedge.com/nba/projections'


def fantasysportsedge_reference(slate, as_of, *, capture_sink=None):
    raw = fetch(FANTASY_SPORTS_EDGE)
    capture = _numerical_capture(raw, FANTASY_SPORTS_EDGE, slate)
    soup = BeautifulSoup(raw, 'html.parser')
    match = re.search(r'Projections updated ([A-Za-z]+ \d{1,2}, \d{4}) at (\d{1,2}:\d{2} [AP]M) (E[DS]T)',
                      soup.get_text(' ', strip=True))
    if not match:
        raise ValueError('FantasySportsEdge update time unavailable')
    stamp = datetime.strptime(f'{match[1]} {match[2]}', '%B %d, %Y %I:%M %p').replace(tzinfo=ET)
    if stamp.date() != slate or stamp > as_of or stamp.tzname() != match[3]:
        raise ValueError('FantasySportsEdge is for a different slate date')
    records = []
    required = {'Player', 'Opp', 'FD Salary', 'Projection'}
    for table in soup.select('table'):
        headers = [col.get_text(' ', strip=True) for col in table.select('thead th')]
        if not required.issubset(headers):
            continue
        for row in table.select('tbody tr'):
            cells = [c.get_text(' ', strip=True) for c in row.find_all('td', recursive=False)]
            if len(cells) != len(headers):
                continue
            data = dict(zip(headers, cells))
            team, opponent = team_code(data.get('Team', '')), team_code(data['Opp'])
            try:
                salary = int(data['FD Salary'].replace('$', '').replace(',', ''))
                points = float(data['Projection'])
            except ValueError:
                continue
            if opponent and team != opponent and 0 < salary <= 60000 and 0 <= points <= 150:
                record = dict(player=data['Player'], reference_salary=salary, reference_points=points)
                if team:
                    record.update(team=team, game=f'{team}@{opponent}')
                elif 'Team' not in data:
                    # The public table may publish opponent but omit own team.
                    # Keep this explicitly reference-only; never invent the team.
                    record['reference_opponent'] = opponent
                else:
                    continue
                records.append(record)
    if not records:
        raise ValueError('FantasySportsEdge public projection table unavailable')
    return archive_reference_rows(raw, FANTASY_SPORTS_EDGE, slate, records, capture_sink, published=stamp, capture=capture), stamp


FTA_NBA_BOARD = 'https://fantasyteamadvisors.com/nba-dfs-draftkings-projections/?site=fd'
FTA_NBA_PREVIEW = (
    'https://fantasyteamadvisors.com/wp-admin/admin-ajax.php'
    '?action=fta_data&tool=fta-nba-projections&f=nba-slate-data.json'
)


def fta_nba_reference(slate, as_of, contest_games, *, capture_sink=None):
    """Read the same public preview as the NBA board and require an exact game set."""
    raw = fetch(FTA_NBA_PREVIEW)
    capture = _numerical_capture(raw, FTA_NBA_PREVIEW, slate)
    result = parse_fta_nba_capture(raw, slate, as_of, contest_games, capture)
    if capture_sink is not None:
        from base64 import b64encode
        capture_sink[capture['sha256']] = dict(capture, payload_b64=b64encode(raw).decode('ascii'))
    return result


def parse_fta_nba_capture(raw, slate, as_of, contest_games, capture):
    data = json.loads(raw)
    if data.get('date') != slate.isoformat() or data.get('preview') is not True:
        raise ValueError('Fantasy Team Advisors public preview is unavailable for this date')
    prefix = f'{slate:%b} {slate.day}, '
    generated = data['generated']
    if not generated.startswith(prefix) or not generated.endswith(' ET'):
        raise ValueError('Fantasy Team Advisors update time unavailable')
    clock = datetime.strptime(generated[len(prefix):-3], '%I:%M %p').time()
    stamp = datetime.combine(slate, clock, ET)
    if not as_of - timedelta(hours=6) <= stamp <= as_of:
        raise ValueError('Fantasy Team Advisors estimates are stale')
    columns = data['cols']
    required = {'n', 'team', 'opp', 'sal', 'proj', 'min', 'own', 'p85'}
    if not required.issubset(columns) or len(set(columns)) != len(columns):
        raise ValueError('Fantasy Team Advisors preview format changed')
    candidates = []
    expected = {matchup_key(game) for game in contest_games}
    for board in data['slates']:
        if board.get('site') != 'FanDuel' or board.get('games') != len(expected):
            continue
        rows = [dict(zip(columns, row)) for row in board['rows'] if len(row) == len(columns)]
        games = {matchup_key(f"{team_code(row['team'])}@{team_code(row['opp'])}") for row in rows}
        if games == expected:
            candidates.append((board, rows))
    if len(candidates) != 1:
        raise ValueError('No unique FanDuel slate matched the contest game set')
    board, rows = candidates[0]
    records = []
    for row in rows:
        def bounded(key, limit):
            value = row[key]
            return value if type(value) in (int, float) and 0 <= value <= limit else None

        team, opponent = team_code(row['team']), team_code(row['opp'])
        records.append(dict(player=row['n'], team=team, game=f'{team}@{opponent}',
                            reference_salary=bounded('sal', 60000), reference_points=bounded('proj', 150),
                            reference_minutes=bounded('min', 60),
                            reference_ownership=bounded('own', 100) if board.get('hasOwn') is True else None,
                            reference_ceiling=bounded('p85', 200),
                            provider='Fantasy Team Advisors', platform='FanDuel',
                            ceiling_percentile=85, published_at=stamp.isoformat(),
                            slate_date=slate.isoformat(), numerical_capture=capture))
    return records, stamp, board['label'], board.get('total', len(records))


def match_opponent_reference(pool, records):
    """Reference-only matching when a board omits the player's own team.

    Require a unique contest name, exact salary and opponent on the contest
    game. Never transfer these records to the numerical consensus pipeline.
    """
    matches = []
    for record in records:
        key = player_key(record['player'])
        opponent = record['reference_opponent']
        ids = []
        for row in pool.itertuples():
            teams = row.game.split('@')
            if (len(teams) == 2 and len(set(teams)) == 2 and row.team in teams
                    and opponent in teams and opponent != row.team
                    and row.salary == record.get('reference_salary')
                    and key in contest_player_keys(row.fanduel_name, row.fanduel_id, team=row.team, game=row.game)):
                ids.append(row.fanduel_id)
        if len(ids) == 1:
            matches.append(dict(record, fanduel_id=ids[0]))
    return matches


def compare_reference(pool, records):
    exact = [row for row in records if 'reference_opponent' not in row]
    opponent_only = [row for row in records if 'reference_opponent' in row]
    matches = pd.DataFrame(match_public(pool, exact) + match_opponent_reference(pool, opponent_only))
    if matches.empty:
        return matches
    columns = ['fanduel_id', 'fanduel_name', 'salary', 'eligible', 'projected_fd_points',
               'adjusted_fd_points', 'adjusted_minutes']
    compared = pool[columns].merge(matches.drop_duplicates('fanduel_id', keep=False),
                                   on='fanduel_id', validate='one_to_one')
    quoted_salary = pd.to_numeric(compared.get('reference_salary', pd.Series(index=compared.index, dtype=float)),
                                  errors='coerce')
    valid_salary = (~compared.reference_salary.notna() | compared.salary.eq(quoted_salary)
                    if 'reference_salary' in compared else pd.Series(True, index=compared.index))
    compared = compared.loc[valid_salary & compared.eligible].copy()
    projection = pd.to_numeric(compared.get('reference_points', pd.Series(index=compared.index, dtype=float)),
                               errors='coerce')
    compared['points_gap'] = (projection - compared.adjusted_fd_points).round(2)
    compared['research_check'] = ''
    missing = ~compared.projected_fd_points.gt(0) & projection.gt(0)
    compared.loc[missing, 'research_check'] = 'Missing DAILY projection'
    compared.loc[~missing & compared.points_gap.abs().ge(5), 'research_check'] = 'Review points gap'
    compared.loc[~missing & compared.points_gap.abs().le(3) & compared.adjusted_fd_points.gt(0)
                 & projection.gt(0), 'research_check'] = 'Supports model estimate'
    if 'reference_minutes' in compared:
        compared['minutes_gap'] = (compared.reference_minutes - compared.adjusted_minutes).round(2)
        minute_gap = compared.minutes_gap.abs().ge(4)
        compared.loc[minute_gap, 'research_check'] = compared.loc[minute_gap, 'research_check'].apply(
            lambda label: f'{label} · Review minutes gap' if label else 'Review minutes gap')
    return compared




def reference_review_queue(scored, boards, as_of):
    """Rank research gaps, never treat overlapping reference boards as consensus.

    Each row is one provider/player match. Unknown publication time is explicit.
    Old dated boards are excluded from the actionable queue. Scores are untouched.
    """
    from research_source_registry import NBA_REFERENCE_BOARDS, NBA_MINUTES_REFERENCE_BOARDS, NBA_RETRIEVAL_MINUTES_BOARDS

    columns = ['fanduel_id', 'Player', 'Salary', 'Provider', 'Published UTC',
               'DAILY FD', 'Model FD', 'Reference FD', 'FD gap',
               'Model minutes', 'Reference minutes', 'Minutes gap', 'Review']
    cutoff = pd.Timestamp(as_of)
    if pd.isna(cutoff) or cutoff.tzinfo is None:
        raise ValueError('Reference review requires a timezone-aware cutoff')
    if not scored.fanduel_id.is_unique:
        raise ValueError('Reference review requires unique contest IDs')
    rows = []
    for name in NBA_REFERENCE_BOARDS:
        if name not in boards:
            continue
        records, stamp = boards[name][:2]
        published = None if stamp is None else pd.Timestamp(stamp)
        if published is None:
            if name not in ('LineupExperts', *NBA_RETRIEVAL_MINUTES_BOARDS):
                continue
        elif (pd.isna(published) or published.tzinfo is None
              or not cutoff - pd.Timedelta(hours=6) <= published <= cutoff):
            continue
        if name == 'LineupExperts':
            matched = pd.DataFrame(match_public(scored, records))
            if matched.empty:
                continue
            compared = scored.loc[scored.eligible].merge(
                matched.drop_duplicates('fanduel_id', keep=False)[['fanduel_id', 'reference_fd']],
                on='fanduel_id', validate='one_to_one').rename(columns={'reference_fd':'reference_points'})
        elif name in NBA_MINUTES_REFERENCE_BOARDS:
            if name in NBA_RETRIEVAL_MINUTES_BOARDS:
                # Retrieval timestamps are not publication timestamps.
                def recent(record):
                    try:
                        stamp = pd.Timestamp(record.get('retrieved_at'))
                        return (pd.notna(stamp) and stamp.tzinfo is not None
                                and cutoff - pd.Timedelta(hours=6) <= stamp <= cutoff
                                and record.get('slate_date') == cutoff.tz_convert(ET).date().isoformat())
                    except (ValueError, TypeError):
                        return False
                records = [record for record in records if recent(record)]
            compared = compare_keelstats(scored, records)
            if compared.empty:
                continue
            model_columns = ['salary', 'projected_fd_points', 'adjusted_fd_points']
            missing = [column for column in model_columns if column not in compared]
            compared = compared.merge(scored[['fanduel_id', *missing]],
                                      on='fanduel_id', validate='one_to_one')
        else:
            compared = compare_reference(scored, records)
        for row in compared.itertuples():
            def numeric(value, upper):
                value = pd.to_numeric(value, errors='coerce')
                return float(value) if pd.notna(value) and 0 <= value <= upper else None
            points = numeric(getattr(row, 'reference_points', None), 150)
            minutes = numeric(getattr(row, 'reference_minutes', None), 48)
            daily = numeric(row.projected_fd_points, 150)
            model = numeric(row.adjusted_fd_points, 150)
            model_minutes = numeric(row.adjusted_minutes, 48)
            gap = None if points is None or model is None else round(points-model, 2)
            minute_gap = None if minutes is None or model_minutes is None else round(minutes-model_minutes, 2)
            reasons = []
            if points is not None and points > 0 and (daily is None or daily <= 0):
                reasons.append('Missing DAILY points')
            if points is not None and points > 0 and (model is None or model <= 0):
                reasons.append('Missing usable model points')
            if gap is not None and abs(gap) >= 5:
                reasons.append('Points discrepancy')
            if minutes is not None and minutes > 0 and model_minutes is None:
                reasons.append('Missing model minutes')
            if minute_gap is not None and abs(minute_gap) >= 4:
                reasons.append('Minutes discrepancy')
            if not reasons:
                continue
            rows.append([row.fanduel_id, row.fanduel_name, row.salary, name,
                         'Unverified' if published is None else published.tz_convert('UTC').isoformat(),
                         daily, model, points, gap, model_minutes, minutes, minute_gap, '; '.join(reasons)])
    result = pd.DataFrame(rows, columns=columns)
    if result.empty:
        return result
    result['_missing'] = result.Review.str.contains('Missing')
    result['_gap'] = result[['FD gap', 'Minutes gap']].apply(pd.to_numeric, errors='coerce').abs().max(axis=1)
    return result.sort_values(['_missing', '_gap', 'fanduel_id', 'Provider'],
                              ascending=[False, False, True, True]).drop(columns=['_missing','_gap']).reset_index(drop=True)



KEELSTATS = 'https://keelstats.com/nba/usage'


def keelstats_reference(slate, as_of, *, capture_sink=None):
    """Dated minutes reference only; returning-player impact is not modeled."""
    raw = fetch(KEELSTATS)
    capture = _numerical_capture(raw, KEELSTATS, slate)
    soup = BeautifulSoup(raw, 'html.parser')
    page = soup.get_text(' ', strip=True)
    if slate != as_of.astimezone(ET).date() or f'{slate:%A, %B} {slate.day}' not in page:
        raise ValueError('KeelStats slate date unavailable')
    stamp_match = re.search(r'Updated ([A-Z][a-z]{2} \d{1,2}, \d{4}, \d{1,2}:\d{2} [AP]M) (E[DS]T)', page)
    if not stamp_match:
        raise ValueError('KeelStats update timestamp unavailable')
    stamp = datetime.strptime(stamp_match[1], '%b %d, %Y, %I:%M %p').replace(tzinfo=ET)
    if stamp.tzname() != stamp_match[2] or not as_of - timedelta(hours=6) <= stamp <= as_of:
        raise ValueError('KeelStats timestamp is stale or invalid')
    records = []
    for table in soup.select('table'):
        caption = table.find('caption')
        heading = table.find_previous('h3')
        game_heading = table.find_previous('h2')
        if not game_heading:
            continue
        match = re.fullmatch(r'(.+?) at (.+?)(?:\s*\d{1,2}:\d{2}\s*[AP]M)?', game_heading.get_text(' ', strip=True))
        if not match:
            continue
        away, home = map(team_code, match.groups())
        team = team_code(caption.get_text(' ', strip=True).split(':',1)[0]) if caption else ''
        if not team and heading:
            team = team_code(heading.get_text(' ', strip=True))
        if not away or not home or away == home or team not in (away, home):
            continue
        headers = [cell.get_text(' ', strip=True) for cell in table.select('thead th')]
        if not {'Player','L10','Tonight','USG%','GS'} <= set(headers) or len(set(headers)) != len(headers):
            continue
        for row in table.select('tbody tr'):
            cells = [cell.get_text(' ', strip=True) for cell in row.find_all(['td','th'], recursive=False)]
            if len(cells) != len(headers):
                continue
            fields = dict(zip(headers,cells))
            try:
                minutes = float(fields['Tonight'])
            except ValueError:
                continue
            if not fields['Player'] or not 0 <= minutes <= 48:
                continue
            records.append(dict(player=fields['Player'], team=team, game=f'{away}@{home}',
                                reference_minutes=minutes, reference_l10=fields['L10'],
                                reference_usage=fields['USG%'], reference_starts=fields['GS']))
    if not records:
        raise ValueError('KeelStats minutes table unavailable')
    return archive_reference_rows(raw, KEELSTATS, slate, records, capture_sink, published=stamp, capture=capture), stamp


def compare_keelstats(scored, records):
    """Keep historical context and projected minutes separate from scoring inputs."""
    matches = pd.DataFrame(match_public(scored, records))
    if matches.empty:
        return matches
    compared = scored.loc[scored.eligible, ['fanduel_id','fanduel_name','adjusted_minutes']].merge(
        matches.drop_duplicates('fanduel_id',keep=False), on='fanduel_id', validate='one_to_one')
    compared['minutes_gap'] = (compared.reference_minutes - compared.adjusted_minutes).round(2)
    if 'reference_points' in compared:
        compared = compared.merge(scored[['fanduel_id', 'adjusted_fd_points']],
                                  on='fanduel_id', validate='one_to_one')
        model_minutes = compared.adjusted_minutes.where(compared.adjusted_minutes.between(10, 48))
        source_minutes = compared.reference_minutes.where(compared.reference_minutes.between(10, 48))
        model_points = compared.adjusted_fd_points.where(compared.adjusted_fd_points.gt(0))
        source_points = compared.reference_points.where(compared.reference_points.gt(0))
        model_rate = model_points / model_minutes
        source_rate = source_points / source_minutes
        # Split the interaction evenly so the two effects sum to the points gap.
        compared['model_fd_per_min'] = model_rate.round(3)
        compared['reference_fd_per_min'] = source_rate.round(3)
        compared['minutes_effect_fd'] = ((source_minutes-model_minutes)*(model_rate+source_rate)/2).round(2)
        compared['rate_effect_fd'] = ((source_rate-model_rate)*(model_minutes+source_minutes)/2).round(2)
    return compared.sort_values('minutes_gap',key=lambda col:col.abs(),ascending=False)


def edgehalla_slate_reference(slate, contest_games, *, capture_sink=None):
    """Capture conditional minutes for the upcoming games on this contest."""
    from nba_edgehalla_reference import URL, conditional_fd_points, edgehalla_reference

    scope = {matchup_key(game) for game in contest_games}
    schedule = [game for game in games_for_date(slate) if matchup_key(
        f"{game['awayTeam']['teamTricode']}@{game['homeTeam']['teamTricode']}"
    ) in scope]
    raw = fetch(URL)
    observed_at = datetime.now(ET)
    if observed_at.date() != slate:
        raise ValueError('Edgehalla reference observation date does not match the contest')
    forecasts = edgehalla_reference(raw, slate, observed_at, schedule)
    records = [dict(player=row['player'], team=row['team'], game=row['game'],
                  reference_minutes=row['minutes'], reference_points=conditional_fd_points(row),
                  retrieved_at=row['observed_at'],
                  slate_date=slate.isoformat(), conditional_on_playing=True,
                  reference_pts=row['points'],
                  **{'reference_'+k: row[k] for k in ('rebounds','assists','steals','blocks','turnovers','three_pointers_made')
                if k in row})
             for row in forecasts]
    return archive_reference_rows(raw, URL, slate, records, capture_sink, basis='conditional_on_playing'), None


def drop_coverage_slate_reference(slate, contest_games, *, capture_sink=None):
    from nba_drop_coverage_reference import URL, drop_coverage_reference

    scope = {matchup_key(game) for game in contest_games}
    schedule = [game for game in games_for_date(slate) if matchup_key(
        f"{game['awayTeam']['teamTricode']}@{game['homeTeam']['teamTricode']}"
    ) in scope]
    raw = fetch(URL)
    capture = _numerical_capture(raw, URL, slate)
    records = drop_coverage_reference(raw, slate, capture['retrieved_at'], schedule)
    return archive_reference_rows(raw, URL, slate, records, capture_sink, capture=capture), None


def get_reference_research(slate, as_of, contest_games, *, capture_sink=None, include_lineupexperts=True,
                           permitted_providers=None, deadline=None):
    """Refresh public reference boards independently, without accepting scoring inputs."""
    from matchwiz_reference import matchwiz_reference
    from research_source_registry import NBA_REFERENCE_BOARDS

    if slate != as_of.astimezone(ET).date():
        return {}, {name: 'Historical slate: current reference not checked' for name in
                    NBA_REFERENCE_BOARDS}
    kwargs = {'capture_sink': capture_sink} if capture_sink is not None else {}
    jobs = (
        ('LineupExperts', lambda: (lineupexperts_reference(slate, slate, **kwargs), None)),
        ('FantasySportsEdge', lambda: fantasysportsedge_reference(slate, as_of, **kwargs)),
        ('Fantasy Team Advisors', lambda: fta_nba_reference(slate, as_of, contest_games, **({'capture_sink':capture_sink} if capture_sink is not None else {}))),
        ('MatchWiz', lambda: (matchwiz_reference(slate, as_of, **kwargs), None)),
        ('KeelStats', lambda: keelstats_reference(slate, as_of, **kwargs)),
        ('Edgehalla', lambda: edgehalla_slate_reference(slate, contest_games, **kwargs)),
    )
    boards, status = {}, {}
    if not include_lineupexperts:
        jobs=tuple(job for job in jobs if job[0]!='LineupExperts')
        status['LineupExperts']='Unavailable: automated collection not permitted by current public website terms; permitted reviewed import only'
    if permitted_providers is not None:
        permitted = set(permitted_providers)
        if not permitted <= set(NBA_REFERENCE_BOARDS):
            raise ValueError('Unknown permitted reference provider')
        if 'Drop Coverage' in permitted:
            jobs += (('Drop Coverage', lambda: drop_coverage_slate_reference(slate, contest_games, **kwargs)),)
        for name, _ in jobs:
            if name not in permitted:
                status[name] = 'Unavailable: automated board collection not authorized for this run; permitted reference import only'
        jobs = tuple(job for job in jobs if job[0] in permitted)
    if not jobs:
        return boards, status
    futures = acquire_sources([job for _, job in jobs], deadline=deadline)
    for (name, _), future in zip(jobs, futures):
        try:
            result = acquired(future)
            if not result[0]:
                status[name] = 'Reference checked: no public rows'
                continue
            boards[name] = result
            status[name] = f'Reference checked: {len(result[0])} returned rows; not scoring evidence'
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            status[name] = 'Reference ' + public_source_failure(exc)
    return boards, status


def public_source_failure(error):
    """Safe diagnostic category; never expose raw exceptions or credentials."""
    if isinstance(error, HTTPError):
        if error.code in (401, 403):
            return 'Unavailable: access denied'
        if error.code == 429:
            return 'Unavailable: rate limited'
        if 500 <= error.code <= 599:
            return 'Unavailable: provider server error'
        return 'Unavailable: HTTP error'
    if isinstance(error, (TimeoutError, ConnectionError, URLError, OSError)):
        return 'Unavailable: transport error'
    if isinstance(error, ValueError):
        reason = str(error).lower()
        if any(word in reason for word in ('stale', 'different slate', 'current slate', 'date does not match')):
            return 'Unavailable: freshness or slate date mismatch'
        if any(word in reason for word in ('timestamp', 'update time', 'publication', 'timezone-aware', 'slate date unavailable')):
            return 'Unavailable: timestamp or date evidence missing'
        if any(word in reason for word in ('no verifiable', 'table unavailable', 'no public')):
            return 'Unavailable: no verifiable public rows'
    return 'Unavailable: data or source format could not be validated'


def get_public_research(slate, as_of, *, include_house=True, deadline=None):
    """Return evidence plus report-level status. Never infer an injury from an absent row."""
    jobs = [('NBA injury report', lambda: league_injuries(slate, as_of), []),
            ('RotoWire starters and minutes', lambda: rotowire_research(slate, as_of), []),
            ('Daily Fantasy Fuel', lambda: dff_projections(slate, as_of), []),
            ('PropSims', lambda: propsims_research(slate, as_of), ([], [])),
            ('RotoGrinders', lambda: rotogrinders_research(slate, as_of), ([], [])),
            ('NBA House projected minutes', lambda: nba_house_minutes(slate, as_of), ([], []))]
    if not include_house:
        jobs = jobs[:-1]
    results, status = [], []
    futures = acquire_sources([job for _, job, _ in jobs], deadline=deadline)
    for (label, _, empty), future in zip(jobs, futures):
        try:
            data, detail = acquired(future)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            data, detail = empty, public_source_failure(error)
        results.append(data)
        status.append((label, detail))
    injuries, starters, projections, *additional = results
    for minutes, points in additional:
        starters.extend(minutes)
        projections.extend(points)
    if not include_house:
        status.append(('NBA House projected minutes', 'Unavailable: automatic access not established; manual authorized review required'))
    acquired = datetime.now(ET).isoformat()
    projections = [dict(row, retrieved_at=row.get('retrieved_at') or acquired) for row in projections]
    return injuries + starters, projections, status


def match_public(pool, records, *, slate=None, include_scope_holds=False):
    """Require a unique roster match and consistent date/ID metadata when supplied."""
    identities = {}
    for row in pool.itertuples():
        for name in contest_player_keys(row.fanduel_name, row.fanduel_id, team=row.team, game=row.game):
            key = nba_roster_key(name, row.team, row.game)
            if key is not None:
                identities.setdefault(key, []).append((row.fanduel_id, getattr(row, 'salary', None)))
    day = slate.isoformat() if slate is not None else None
    matched = []
    for row in records:
        if day is not None and any(row.get(field) is not None and str(row[field]) != day
                                   for field in ('slate_date', 'game_date')):
            continue
        key = nba_roster_key(player_key(row.get('player', '')), row.get('team'), row.get('game'))
        ids = identities.get(key, [])
        supplied = row.get('fanduel_id')
        if len(ids) != 1 or (supplied is not None and (not isinstance(supplied, str) or supplied != ids[0][0])):
            continue
        pid, contest_salary = ids[0]
        provider_salary = row.get('provider_fd_salary')
        hold = ('provider_salary_mismatch' if provider_salary is not None
                and contest_salary is not None and provider_salary != contest_salary else
                'provider_scope_unverified' if row.get('provider_slate_scope') == 'outside_main'
                and (provider_salary is None or contest_salary is None) else None)
        if not hold or include_scope_holds:
            matched.append(dict(row, fanduel_id=pid, **({'provider_scope_hold': hold} if hold else {})))
    return matched



def public_coverage(pool, notes, projections):
    """Measure actual contest matches, separately from accepted scoring evidence."""
    eligible = set(pool.loc[pool.eligible.eq(True), 'fanduel_id'])
    rows = []
    for kind, records, providers in (
        ('Points', projections, (DFF, PROPSIMS, ROTOGRINDERS)),
        ('Minutes', [row for row in notes if row.get('minutes') is not None],
         (RW_MINUTES, NBA_HOUSE, PROPSIMS, ROTOGRINDERS)),
    ):
        extra=sorted({r.get('source') for r in records if r.get('registered_review_family') and r.get('source')} - set(providers))
        for source in (*providers,*extra):
            raw = [row for row in records if row.get('source') == source]
            matched = match_public(pool, raw, include_scope_holds=True)
            scope_held = {row['fanduel_id'] for row in matched if row.get('provider_scope_hold')}
            ids = {row['fanduel_id'] for row in matched}
            covered = ids & eligible
            rows.append({
                'Evidence': kind, 'Provider': source, 'Returned rows': len(raw),
                'Matched rows': len(matched), 'Unmatched rows': len(raw) - len(matched),
                'Eligible players matched': len(covered), 'Eligible players': len(eligible),
                'Eligible players missing': len(eligible) - len(covered),
                'Source scope holds': len(scope_held),
            })
    return pd.DataFrame(rows)


def historical_context(pool, verified, rotations, slate, *, current_role_only=False):
    archive = verified.copy()
    if not archive.empty:
        archive['day'] = pd.to_datetime(archive.slate_date, errors='coerce').dt.date
        archive['minutes'] = pd.to_numeric(archive.get('official_minutes', archive.actual_minutes), errors='coerce')
        archive['minutes'] = archive.minutes.where(archive.minutes.notna(), pd.to_numeric(archive.actual_minutes, errors='coerce'))
        archive['suffix'] = archive.fanduel_id.str.extract(r'^\d+-(\d+)$')[0]
        archive['name_key'] = archive.name.map(player_key)
    identities = [contest_player_keys(row.fanduel_name, row.fanduel_id, team=row.team,
                                      game=getattr(row, 'game', None)) for row in pool.itertuples()]
    name_counts = Counter(name for keys in identities for name in keys)
    records = []
    for player, keys in zip(pool.itertuples(), identities):
        if any(name_counts[key] > 1 for key in keys):
            continue
        logs = [row for row in rotations if player_key(row['player']) in keys and row['team'] == player.team
                and slate - timedelta(days=21) <= row['game_date'] < slate and row['nba_id']]
        if len({row['nba_id'] for row in logs}) > 1:
            logs = []
        samples = {row['game_date']: row['minutes'] for row in logs}
        sources = ['NBA official box scores'] if logs else []
        if not archive.empty:
            same_suffix = archive[archive.suffix.eq(player.fanduel_id.rsplit('-', 1)[-1]) & archive.day.lt(slate)]
            # Reuse matching evidence only. Any conflicting archived name vetoes the suffix.
            if len(same_suffix) and same_suffix.name_key.isin(keys).all():
                # Older personal records can lack a team. Keep them available
                # to historical views and require explicit team binding for scoring.
                past_team = (same_suffix.team.map(team_code) if 'team' in same_suffix
                             else pd.Series('', index=same_suffix.index, dtype=str))
                team_ok = past_team.eq(player.team)
                if not current_role_only:
                    team_ok |= past_team.isna() | past_team.eq('')
                verified_minutes = same_suffix.loc[team_ok & same_suffix.minutes.between(1, 60)]
                for day, values in verified_minutes.groupby('day').minutes:
                    if day >= slate - timedelta(days=21) and values.nunique() == 1 and day not in samples:
                        samples[day] = values.iloc[0]
                        if 'Verified private history' not in sources:
                            sources.append('Verified private history')
        if samples:
            dates = sorted(samples)
            mean = sum(samples[day] for day in dates[-3:]) / min(3, len(dates))
            records.append(dict(player=player.fanduel_name, season_mpg=None, last5_mpg=None, last10_mpg=None,
                                history_games=len(samples), history_latest=dates[-1].isoformat(),
                                history_source=' + '.join(sources), recent_starts=sum(row['started'] is True for row in logs)
                                if any(row['started'] is not None for row in logs) else None, recent_mpg=mean,
                                fallback_rate_history_json=official_rate_samples(logs)))
    return pd.DataFrame(records, columns=HISTORY_COLUMNS + ['recent_mpg', 'fallback_rate_history_json'])


POINT_SOURCE_GROUPS = {
    DFF: 'daily-fantasy-fuel', PROPSIMS: 'propsims', ROTOGRINDERS: 'rotogrinders',
    LINEUPEXPERTS_TODAY: 'lineupexperts',
}


def points_consensus(projections, evidence, as_of, *, fallback=False):
    """Weight verified point estimates by recency and count each source family once."""
    from nba_snapshot_windows import point_time

    frame = pd.DataFrame(projections)
    if not frame.empty and not fallback:
        frame['time'] = publication_times(pd.Series([point_time(row, cutoff=as_of) for row in projections],
                                                    index=frame.index))
        # The bound capture may keep retrieval separately from the parsed row.
        captures = frame.get('numerical_capture')
        if captures is not None:
            capture_times = captures.map(lambda item: item.get('retrieved_at') if isinstance(item, dict) else None)
            direct = frame.get('retrieved_at', pd.Series(None, index=frame.index, dtype=object))
            frame['retrieved_at'] = direct.where(direct.notna() & direct.ne(''), capture_times)
    columns = ['points', 'observed_at', 'source', 'source_count', 'spread', 'detail', 'inputs_json', 'propsims_distribution_json']
    if 'forecast_statistic' in frame:
        from nba_numerical_agreement import PUBLISHED_FD_PROJECTION

        documented = frame.forecast_statistic.astype('string').str.strip().str.casefold()
        frame = frame.loc[~documented.eq(PUBLISHED_FD_PROJECTION).fillna(False)]
    if fallback:
        frame = dated_unconditional(frame, as_of)
        if 'fallback_basis_attested' in frame:
            frame = frame.loc[~frame.fallback_basis_attested.eq(False)]
        if 'forecast_statistic' in frame:
            statistic = frame.forecast_statistic.astype('string').str.strip().str.casefold().str.replace(' ', '_')
            # Keep legacy verified rows and explicit means. An overall median
            # or percentile can support review without becoming a baseline.
            frame = frame.loc[statistic.isna() | statistic.isin({
                'mean', 'average', 'expected_value', 'expected_points', 'expected_fd_points',
            })]
    if frame.empty:
        return pd.DataFrame(columns=columns)
    frame['family'] = frame.source.map(POINT_SOURCE_GROUPS)
    if not fallback and 'registered_review_family' in frame:
        from nba_registered_provider import family_for_provider_url
        additional = frame.registered_review_family.eq(frame.source.map(family_for_provider_url)) & frame.get('reviewed_capture',pd.Series(None,index=frame.index)).map(lambda x:isinstance(x,dict))
        frame.loc[additional,'family'] = frame.loc[additional,'registered_review_family']
    if fallback:
        frame['time'] = publication_times(frame.published_at)
    frame['points'] = pd.to_numeric(frame.points, errors='coerce')
    # Minutes are paired only when supplied alongside the same provider's points.
    frame['paired_minutes'] = pd.to_numeric(frame.get('paired_minutes', pd.Series(index=frame.index, dtype=float)), errors='coerce')
    frame['paired_minutes'] = frame.paired_minutes.where(frame.paired_minutes.gt(0) & frame.paired_minutes.le(60))
    age = (pd.Timestamp(as_of) - frame.time).dt.total_seconds() / 3600
    retrieval_ok = retrieval_review(frame, frame.time, as_of).eq('')
    frame = frame.loc[frame.family.notna() & age.between(0, 6) & frame.points.between(0, 150)
                      & unconditional_mask(frame) & retrieval_ok].copy()
    news = pd.DataFrame(evidence)
    if not news.empty:
        news['observed_at'] = publication_times(news.observed_at)
        affecting = official_changes(news.loc[news.observed_at.le(as_of)])
        newest = affecting.groupby('fanduel_id').observed_at.max()
        if not newest.empty and not frame.empty:
            cutoff = frame.fanduel_id.map(newest)
            frame = frame.loc[cutoff.isna() | frame.time.ge(cutoff)].copy()
    keys = ['fanduel_id', 'family']
    frame = frame.loc[frame.time.eq(frame.groupby(keys).time.transform('max'))]
    # Identical replays are one vote. Conflicting latest evidence cannot revive an older row.
    values = ['points', 'paired_minutes']
    frame = frame.drop_duplicates(keys + values)
    duplicates = frame.duplicated(keys, keep=False)
    conflicts = set(frame.loc[duplicates, 'fanduel_id']) if fallback else set()
    frame = frame.loc[~duplicates]
    frame, overlapping = independent_forecasts(frame, 'fanduel_id', 'points', 'paired_minutes')
    conflicts.update(overlapping)
    frame = frame.loc[~frame.fanduel_id.isin(overlapping)]
    # Relative recency weights are mathematically equivalent to absolute age weights.
    # Anchoring to each player's latest accepted estimate avoids clock-only score drift.
    relative_age = (frame.groupby('fanduel_id').time.transform('max') - frame.time).dt.total_seconds() / 3600
    frame['weight'] = 2 ** (-relative_age / 3)
    rows = {}
    for player, group in frame.groupby('fanduel_id'):
        distribution = []
        for item in group.loc[group.source.eq(PROPSIMS)].to_dict('records'):
            optional = {}
            for field, upper in (('fd_p10', 150), ('fd_p85', 150), ('play_probability', 1),
                                 ('conditional_fd_median', 150)):
                value = pd.to_numeric(item.get(field), errors='coerce')
                if pd.notna(value) and 0 <= value <= upper:
                    optional[field] = float(value)
            if not (optional.get('fd_p10', float('inf')) <= item['points']
                    <= optional.get('fd_p85', -1)):
                optional.pop('fd_p10', None)
                optional.pop('fd_p85', None)
            if optional:
                distribution.append(dict(source=PROPSIMS, observed_at=item['time'].isoformat(),
                                         fd_median=float(item['points']), **optional))
        rows[player] = dict(propsims_distribution_json=json.dumps(distribution), points=(group.points * group.weight).sum() / group.weight.sum(),
                            observed_at=group.time.max().isoformat(), source=', '.join(group.source),
                            source_count=len(group), spread=group.points.max() - group.points.min(),
                            detail=' · '.join(f'{row.family} {row.points:.2f}' for row in group.itertuples()),
                            inputs_json=group.reindex(columns=['source', 'family', 'points', 'time', 'weight', 'paired_minutes',
                                                          'retrieved_at', 'projection_basis', 'forecast_statistic', 'timing_basis', 'published_at', 'snapshot_window'])
                                .rename(columns={'time': 'observed_at'})
                                .to_json(orient='records', date_format='iso', double_precision=15))
    result = pd.DataFrame.from_dict(rows, orient='index', columns=columns)
    if fallback:
        result = result.reindex(result.index.union(sorted(conflicts)))
        result['conflicted'] = result.index.isin(conflicts)
    return result


def score_slate(pool, history, evidence, projections, as_of, *, manual_minutes=None, manual_history=None,
                numerical_policy='strict', agreement_points=None, agreement_minutes=None,
                agreement_review=None, agreement_schedule=None):
    """Preserve DAILY and route reviewed consensus exceptions through the optional lane."""
    from slate_execution import POLICY
    if numerical_policy not in {'strict', 'agreement'}:
        raise ValueError('Unknown NBA numerical projection policy')
    if agreement_review is not None and numerical_policy != 'agreement':
        raise ValueError('Reviewed NBA captures require the optional numerical agreement policy')
    if numerical_policy == 'agreement' and not {'team', 'game'} <= set(pool):
        raise ValueError('Experimental NBA agreement requires exact team and game identities')
    weights = POLICY['NBA']
    pool = pool.copy()
    history = history.copy()
    if manual_history is not None:
        manual_history = manual_history.drop(columns='fallback_rate_history_json', errors='ignore')
        rate_samples = history.set_index('player')['fallback_rate_history_json'] if 'fallback_rate_history_json' in history else None
        if rate_samples is not None and rate_samples.index.is_unique:
            manual_history = manual_history.assign(fallback_rate_history_json=manual_history.player.map(rate_samples))
        existing = {norm(name) for name in manual_history.player}
        history = pd.concat([history.loc[~history.player.map(norm).isin(existing)], manual_history], ignore_index=True)
    # Retrieval timestamps document acquisition. They cannot certify a numerical publication.
    notes = []
    for item in evidence:
        row = dict(item)
        if pd.notna(row.get('minutes')) and ('published_at' in row or 'numerical_capture' in row):
            from nba_snapshot_windows import metric_time

            row['observed_at'] = metric_time(row, 'minutes', 'minutes', cutoff=as_of)
            capture = row.get('numerical_capture')
            if isinstance(capture, dict) and not row.get('retrieved_at'):
                row['retrieved_at'] = capture.get('retrieved_at')
        # Legacy notes without a basis retain their earlier contract; explicit
        # conditional or unknown bases must survive to the numerical review.
        row['explicit_numeric_basis'] = 'projection_basis' in row
        row.setdefault('projection_basis', 'unconditional')
        notes.append(row)
    evidence_frame = pd.DataFrame(notes).reindex(columns=sorted(REQUIRED | {
        'retrieved_at', 'published_at', 'projection_basis', 'conditional_on_playing', 'explicit_numeric_basis',
        'registered_review', 'projection_lineages', 'numerical_capture', 'raw_sha256', 'capture_sha256'}))
    reviewed = review_prelock_evidence(pool, evidence_frame, as_of)
    fresh = reviewed.loc[reviewed.review.eq('Reviewed')].copy()
    state_history = official_state_history(reviewed, as_of)
    changes = official_changes(state_history)
    cutoff = changes.groupby('fanduel_id').observed_at.max()
    if 'team' in pool:
        teams = pool.set_index('fanduel_id').team
        transitions = team_opportunity_changes(pool, changes)
        team_cutoff = transitions.groupby(transitions.fanduel_id.map(teams)).observed_at.max()
        # Reindex preserves the UTC dtype even when no team has changed.
        by_player_team = team_cutoff.reindex(teams).set_axis(teams.index)
        cutoff = pd.concat([cutoff, by_player_team], axis=1).max(axis=1).dropna()
    if 'team' in pool and not cutoff.empty:
        for frame in (reviewed, fresh):
            boundary = frame.fanduel_id.map(cutoff)
            old = ~frame.official & boundary.notna() & frame.observed_at.lt(boundary)
            frame.loc[old, 'review'] = 'Predates official player or team change'
        fresh = fresh.loc[fresh.review.eq('Reviewed')]
        from nba_snapshot_windows import point_time
        projections = [row for row in projections if row.get('fanduel_id') not in cutoff or
                       publication_times(pd.Series([point_time(row)])).iloc[0]
                       >= cutoff[row['fanduel_id']]]
    manual_workload = []
    if manual_minutes is not None:
        if pd.Timestamp(as_of).tzinfo is None:
            raise ValueError('Manual minutes require a timezone-aware as-of time')
        manual_minutes = validate_sources(manual_minutes)
        names = pool.fanduel_name.map(norm)
        by_name = pool.set_index(names).loc[~names.duplicated(False).to_numpy(), 'fanduel_id']
        usable = (manual_minutes.valid_minutes & manual_minutes.key.isin(by_name.index)
                  & manual_minutes.source.astype('string').fillna('').str.strip().ne('')
                  & manual_minutes.observed_at.between(pd.Timestamp(as_of) - pd.Timedelta(hours=6), as_of)
                  & retrieval_review(manual_minutes, manual_minutes.observed_at, as_of).eq(''))
        if not cutoff.empty:
            gate = manual_minutes.key.map(by_name).map(cutoff)
            usable &= gate.isna() | manual_minutes.observed_at.ge(gate)
        manual_minutes = manual_minutes.loc[usable].copy()
        # Explicit operator-reviewed expected minutes are a separate, existing-
        # baseline-only route. The recorded review time is NOT a provider
        # publication time. Reject the entire reviewed group on missing identity,
        # unknown role-change boundary, duplicate family or wider disagreement.
        if 'timing_basis' in manual_minutes:
            ordinary = manual_minutes.timing_basis.fillna('').eq('')
            reviewed_manual = manual_minutes.loc[manual_minutes.timing_basis.eq('operator_review_cutoff')].copy()
            required = {'fanduel_id', 'team', 'game', 'slate_date', 'review_status_cutoff', 'review_evidence_sha256', 'review_reason'}
            accepted = []
            status_rows = state_history.loc[state_history.review.eq('Reviewed') & state_history.status.str.casefold().isin(
                {'available','probable','questionable','doubtful','out','inactive','suspended'})]
            latest_status = {pid: set(group.loc[group.observed_at.eq(group.observed_at.max()),'status'].str.casefold())
                             for pid,group in status_rows.groupby('fanduel_id')}
            if required <= set(reviewed_manual):
                ids = pool.set_index('fanduel_id')
                for pid, group in reviewed_manual.groupby('fanduel_id'):
                    if pid not in ids.index:
                        continue
                    row = ids.loc[pid]
                    from nba_registered_provider import CAPABILITIES, family_for_provider_url
                    workload_families = {family for _, family, metrics in CAPABILITIES.values() if 'minutes' in metrics}
                    families = group.source.map(family_for_provider_url)
                    legacy = group.source.isin({RW_MINUTES, NBA_HOUSE})
                    # Preserve established reviewed imports. New registered providers
                    # require explicit evidence of expected workload and lineage.
                    extended = (families.isin(workload_families)
                                & group.get('reviewed_minutes_basis', pd.Series('', index=group.index)).eq('expected_minutes')
                                & group.get('reviewed_source_family', pd.Series('', index=group.index)).eq(families)
                                & group.get('reviewed_lineage_evidence', pd.Series('', index=group.index)).fillna('').str.strip().ne('')
                                & group.get('reviewed_access_evidence', pd.Series('', index=group.index)).fillna('').str.strip().ne('')
                                & group.get('reviewed_basis_evidence', pd.Series('', index=group.index)).fillna('').str.strip().ne(''))
                    boundary = publication_times(group.review_status_cutoff)
                    role_boundary = cutoff.get(pid, pd.NaT)
                    distinct, lineage_conflicts = independent_forecasts(group, 'fanduel_id', 'minutes')
                    if (not group.key.eq(norm(row.fanduel_name)).all()
                            or not group.team.eq(row.team).all()
                            or not group.game.map(matchup_key).eq(matchup_key(row.game)).all()
                            or not group.slate_date.eq(pd.Timestamp(as_of).tz_convert(ET).date().isoformat()).all()
                            or not (legacy | extended).all()
                            or families.isna().any()
                            or families.nunique() < 2
                            or families.duplicated().any()
                            or len(distinct) < 2 or lineage_conflicts
                            or group.minutes.max() - group.minutes.min() > 4
                            or boundary.isna().any()
                            or not boundary.between(pd.Timestamp(as_of)-pd.Timedelta(hours=6), group.observed_at).all()
                            or (pd.notna(role_boundary) and boundary.lt(role_boundary).any())
                            or not group.review_evidence_sha256.astype(str).str.fullmatch(r'[a-f0-9]{64}').all()
                            or not group.review_reason.fillna('').str.strip().ne('').all()
                            or not (pd.notna(row.projected_fd_points) and row.projected_fd_points > 0
                                    and pd.notna(row.projected_minutes) and row.projected_minutes > 0)
                            or (str(row.injury_flag).upper() in {'O','OUT'})
                            or (latest_status.get(pid, set()) not in (set(), {'available'}, {'probable'}))
                            or (str(row.injury_flag).upper() in {'Q','D','GTD'} and latest_status.get(pid) != {'available'})):
                        continue
                    manual_minutes.loc[distinct.index, 'independent_group'] = families.loc[distinct.index].to_numpy()
                    accepted.extend(distinct.index)
            manual_minutes = manual_minutes.loc[ordinary | manual_minutes.index.isin(accepted)]
            # Review-only timing may not certify an independent fallback forecast.
            fallback_minutes = manual_minutes.loc[manual_minutes.timing_basis.fillna('').eq('')]
        else:
            fallback_minutes = manual_minutes
        manual_workload = fallback_minutes.assign(fanduel_id=fallback_minutes.key.map(by_name)).to_dict('records')
    result = consensus(pool, manual_minutes, history)
    if 'recent_mpg' not in result:
        result['recent_mpg'] = None
    independent = points_consensus(projections, state_history.to_dict('records'), as_of)
    for target, field in {
        'independent_fd_points': 'points', 'independent_projection_at': 'observed_at',
        'independent_projection_source': 'source', 'projection_source_spread': 'spread',
        'projection_source_count': 'source_count', 'projection_source_estimates': 'detail',
        'projection_sources_json': 'inputs_json',
        'propsims_distribution_json': 'propsims_distribution_json',
    }.items():
        result[target] = result.fanduel_id.map(independent[field])
    result['projection_source_count'] = result.projection_source_count.fillna(0).astype(int)
    for field in ('projection_sources_json', 'propsims_distribution_json'):
        result[field] = result[field].astype('string').fillna('[]')
    result['fd_disagreement'] = result.independent_fd_points - result.projected_fd_points
    baseline, historical = result.projected_minutes, pd.to_numeric(result.recent_mpg, errors='coerce')
    minute_gap = historical - baseline
    counts = pd.to_numeric(result.get('history_games', pd.Series(0, index=result.index)), errors='coerce')
    official = fresh.loc[fresh.official & fresh.status.str.casefold().isin(OFFICIAL_STATUS)]
    newest_status = official.loc[official.observed_at.eq(official.groupby('fanduel_id').observed_at.transform('max'))]
    official_out = set(newest_status.loc[newest_status.status.str.casefold().isin(
        {'out', 'inactive', 'suspended', 'doubtful', 'questionable'}), 'fanduel_id'])
    candidates = fresh.loc[fresh.source.isin({RW_MINUTES, PROPSIMS, ROTOGRINDERS, NBA_HOUSE})
                           & fresh.minutes.notna() & fresh.independent_group.ne('')].copy()
    latest_news = cutoff
    if not latest_news.empty and not candidates.empty:
        cutoff = candidates.fanduel_id.map(latest_news)
        candidates = candidates.loc[cutoff.isna() | candidates.observed_at.ge(cutoff)]
    groups = ['fanduel_id', 'independent_group']
    candidates = candidates.loc[candidates.observed_at.eq(candidates.groupby(groups).observed_at.transform('max'))]
    # Conflicting latest estimates from the same provider are not corroboration.
    conflicts = candidates.groupby(groups).minutes.transform('nunique').gt(1)
    conflicted_ids = set(candidates.loc[conflicts, 'fanduel_id'])
    candidates = candidates.loc[~conflicts].drop_duplicates(groups)
    candidates, overlapping = independent_forecasts(candidates, 'fanduel_id', 'minutes')
    conflicted_ids.update(overlapping)
    candidates = candidates.loc[~candidates.fanduel_id.isin(overlapping)]
    by_id = candidates.groupby('fanduel_id').minutes.apply(list).to_dict()
    result['independent_minutes'] = result.fanduel_id.map(
        # Use the same order-independent center regardless of provider return order.
        {key: float(median(values)) for key, values in by_id.items() if max(values) - min(values) <= 3}
    )
    minutes_agree = ((result.independent_minutes - historical).abs().le(3)
                     & (result.independent_minutes - baseline).abs().between(2, 6))
    points_agree = (result.fd_disagreement.abs().between(2, 8)
                    & (minute_gap * result.fd_disagreement).gt(0))
    source_conflict = result.projection_source_spread.ge(5) | result.fanduel_id.isin(conflicted_ids) | result.fanduel_id.isin(
        key for key, values in by_id.items() if max(values) - min(values) > 3
    )
    corroborated = (~source_conflict & ~result.fanduel_id.isin(official_out) & result.eligible & result.minutes_method.eq('DAILY_only_unverified')
                    & counts.ge(3) & minute_gap.abs().between(2, 6) & result.fppm.gt(0)
                    & (minutes_agree | points_agree))
    result.loc[corroborated, 'adjusted_minutes'] = baseline + (minute_gap / 3).clip(-2, 2)
    result.loc[corroborated, 'adjusted_fd_points'] = result.fppm * result.adjusted_minutes
    result.loc[corroborated, 'minutes_method'] = 'provisional_corroborated_rotation'
    result.loc[corroborated, 'projection_warning'] = 'Provisional adjustment based on recent rotations and independent estimates'
    stale_state = state_history.loc[state_history.review.eq('Stale')]
    result, _ = apply_prelock(result, pd.concat([fresh, stale_state], ignore_index=True), as_of)
    audit = reviewed
    uncertain = result.prelock_status.isin(['questionable', 'doubtful']) | (result.injury_flag.isin(['Q', 'D', 'GTD']) & ~result.prelock_status.eq('available'))
    # Verified minutes adjustments and official scratches have priority.
    use_blend = (result.eligible & ~uncertain & ~source_conflict
                 & result.minutes_method.eq('DAILY_only_unverified')
                 & result.projection_source_count.ge(weights['minimum_independent_point_families'])
                 & result.projected_fd_points.gt(0)
                 & result.fd_disagreement.abs().lt(weights['point_consensus_max_disagreement']))
    blend = (weights['daily_point_weight'] * result.projected_fd_points
             + weights['independent_point_weight'] * result.independent_fd_points)
    result['blended_fd_points'] = blend.where(use_blend)
    result.loc[use_blend, 'adjusted_fd_points'] = result.loc[use_blend, 'blended_fd_points']
    result['blend_status'] = 'Blend not verified'
    # Assign in reverse priority so every exclusion has a useful reason.
    for mask, label in [
        (use_blend, '60/40 blend applied'),
        (result.fd_disagreement.abs().ge(5), 'Independent vs DAILY disagreement'),
        (result.projection_source_count.lt(2), 'Fewer than two fresh point sources'),
        (~result.minutes_method.eq('DAILY_only_unverified'), 'Minutes/status adjustment takes priority'),
        (source_conflict, 'Independent sources disagree'),
        (uncertain, 'Availability uncertain'),
        (~result.projected_fd_points.gt(0), 'Missing DAILY baseline'),
        (~result.eligible, 'Ineligible'),
    ]:
        result.loc[mask, 'blend_status'] = label
    result['projection_method'] = 'DAILY with applicable minutes and status checks'
    result.loc[use_blend, 'projection_method'] = '60% DAILY / 40% independent blend'
    verified_points = (points_consensus(projections, state_history.to_dict('records'), as_of, fallback=True)
                       if not usable_daily(result).all() else pd.DataFrame())
    workload_notes = fresh.loc[~fresh.official & fresh.explicit_numeric_basis.eq(True) & fresh.minutes.notna()]
    result = apply_missing_baseline(result, verified_points, [*workload_notes.to_dict('records'), *manual_workload],
                                    as_of, latest_news)
    disputes = (source_conflict | result.fd_disagreement.abs().ge(5) | minute_gap.abs().gt(5)
                | (result.independent_minutes - baseline).abs().gt(5))
    result['research_attention'] = ''
    result.loc[result.prelock_starter.eq(''), 'research_attention'] += 'Starter unconfirmed. '
    result.loc[uncertain, 'research_attention'] += 'Availability uncertain. '
    result.loc[disputes, 'research_attention'] += 'Review source disagreement. '
    role_changed = result.prelock_starter.eq('starter') & result.prelock_role.eq('Projected bench')
    result.loc[role_changed, 'research_attention'] += 'Role change: confirmed starter against bench estimate. '
    result.loc[~result.adjusted_fd_points.gt(0) & result.eligible, 'research_attention'] += 'Missing usable points. '
    if numerical_policy == 'agreement':
        from nba_numerical_agreement import apply_numerical_agreement

        slate_time = pd.Timestamp(as_of).tz_convert(ET)
        slate = slate_time.date()
        # A newly confirmed role can change teammates' opportunity too. The
        # experiment demands post-confirmation publication on that team.
        role_changes = changes.state.map(lambda states: bool(states.intersection({'starter', 'bench'}))).astype(bool)
        starter_news = changes.loc[role_changes]
        starter_cutoff = starter_news.groupby(starter_news.fanduel_id.map(teams)).observed_at.max()
        starter_team_cutoffs = starter_cutoff.reindex(teams).set_axis(teams.index)
        experimental_cutoff = pd.concat([latest_news, starter_team_cutoffs], axis=1).max(axis=1).dropna()
        reviewed_inputs = None
        if agreement_review is not None:
            from nba_reviewed_agreement import prepare_reviewed_agreement

            reviewed_inputs = prepare_reviewed_agreement(
                agreement_review, pool, slate, slate_time, agreement_schedule or [])
        result = apply_numerical_agreement(
            result, match_public(pool, evidence if agreement_minutes is None else agreement_minutes, slate=slate),
            match_public(pool, projections if agreement_points is None else agreement_points, slate=slate),
            slate_time, experimental_cutoff, max_point_gap=weights['point_consensus_max_disagreement'],
            families={'points': POINT_SOURCE_GROUPS, 'minutes': {
                RW_MINUTES: 'rotowire', PROPSIMS: 'propsims', ROTOGRINDERS: 'rotogrinders', NBA_HOUSE: 'nba-house',
            }}, reviewed_inputs=reviewed_inputs,
            admission_policy=(agreement_review or {}).get('admission_policy'))
    return result, audit
