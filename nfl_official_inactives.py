"""Review one matchup's explicit official pregame inactive list."""
import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from cross_slate_identity import nfl_contest_name_keys
from execution_budget import request_timeout
from nfl_contest_import import import_nfl_contest
from nfl_daily_audit import TEAMS, game, norm, raw_bytes, team
from nfl_projection_review import stamp
from nfl_roster_evidence import reconcile_roster


_ET = ZoneInfo('America/New_York')
_MAX_HTML = 2 * 1024 * 1024
_ARTICLE_URL = re.compile(r'https://www\.(?:nfl|patriots|packers)\.com/news/[a-z0-9]+(?:-[a-z0-9]+)*')
_PLAYER_URL = re.compile(r'/players/[a-z0-9]+(?:-[a-z0-9]+)*/?')
_TEAM_POSITION = re.compile(r'(?:QB|RB|FB|WR|TE|OL|C|G|T|OT|OG|DL|DT|DE|NT|LB|ILB|OLB|CB|DB|S|FS|SS|K|P|LS)\s+')
_ROUNDUP_TITLE = re.compile(r"NFL Week \d{1,2} inactives: Players ruled out for .+ games", re.I)
_SATURDAY_TITLE = re.compile(r'Week \d{1,2} Saturday inactives: ([A-Za-z0-9]+-[A-Za-z0-9]+); ([A-Za-z0-9]+-[A-Za-z0-9]+)', re.I)
_EMERGENCY_QB = ' (emergency third QB)'
_PACKERS_POSITION = re.compile(r'\d{1,2}\s+(?:[CGT](?:/[CGT])|[A-Z]{1,3})\s+')


def _article_url(url):
    if not isinstance(url, str) or not _ARTICLE_URL.fullmatch(url):
        raise ValueError('Use an exact canonical official NFL inactive article URL')
    return url


def is_league_article(source_url, away, home):
    """Allow the verified team source only in its own club's matchups."""
    league = _article_url(source_url).startswith('https://www.nfl.com/')
    article_club = {'www.patriots.com': 'NE', 'www.packers.com': 'GB'}.get(source_url.split('/')[2])
    if not league and article_club not in (away, home):
        raise ValueError('Official team article must match its own contest club')
    return league


def inactive_identity_token(item, *, league):
    profile = item.get('nfl_profile_url')
    if league:
        if (not isinstance(profile, str) or not profile.startswith('https://www.nfl.com')
                or not _PLAYER_URL.fullmatch(profile.removeprefix('https://www.nfl.com'))
                or profile.endswith('/')):
            raise ValueError('Official inactive row is missing a unique NFL player profile')
        return profile.rsplit('/', 1)[-1]
    name = item.get('player')
    club = item.get('team')
    if (profile is not None or club not in TEAMS or not isinstance(name, str)
            or len(name.split()) < 2 or not norm(name)):
        raise ValueError('Official team inactive row lacks an exact player and team')
    return f'{club}:{norm(name)}'


class _CanonicalRequestOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_official_inactives(url):
    """Fetch a specifically requested official article and observe its completed response."""
    request = Request(_article_url(url), headers={'Accept': 'text/html'})
    with build_opener(_CanonicalRequestOnly()).open(request, timeout=request_timeout(6)) as response:
        raw = response.read(_MAX_HTML + 1)
        retrieved_at = datetime.now(timezone.utc).isoformat()
        if len(raw) > _MAX_HTML:
            raise ValueError('NFL inactive article exceeds 2 MiB')
    return raw, retrieved_at


def _article_metadata(soup, source_url, away, home, *, league):
    canonicals = soup.select('link[rel="canonical"][href]')
    if [link['href'] for link in canonicals] != [source_url]:
        raise ValueError('Article bytes do not match the exact canonical official URL')
    articles = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or '')
        except ValueError:
            continue
        if isinstance(data, dict) and data.get('@type') == 'NewsArticle' and data.get('url') == source_url:
            articles.append(data)
    if len(articles) != 1:
        raise ValueError('Expected one timestamped official news article')
    article = articles[0]
    headline = article.get('headline') or ''
    if league:
        matchup = re.escape(f'{TEAMS[away]} at {TEAMS[home]}')
        matched = re.search(rf'\binactives\s*:\s*{matchup}\b', headline, re.I)
        if not matched and _ROUNDUP_TITLE.fullmatch(headline):
            return article, 'league_roundup'
        saturday = _SATURDAY_TITLE.fullmatch(headline)
        if saturday:
            matchups = [name.casefold() for name in saturday.groups()]
            expected = '-'.join(TEAMS[club].split()[-1].casefold() for club in (away, home))
            teams = {club for matchup in matchups for club in matchup.split('-')}
            mascots = {club.split()[-1].casefold() for club in TEAMS.values()}
            if len(teams) == 4 and teams <= mascots and expected in matchups:
                return article, 'league_saturday_doubleheader'
    elif source_url.startswith('https://www.packers.com/'):
        clubs = (TEAMS[away].split()[-1], TEAMS[home].split()[-1])
        matched = re.search(rf'\b(?:{clubs[0]}-{clubs[1]}|{clubs[1]}-{clubs[0]}) inactives\b', headline, re.I)
        if matched:
            return article, 'team_packers'
    else:
        matchup = re.escape(f"{TEAMS[away].split()[-1]} at {TEAMS[home].split()[-1]}")
        matched = re.fullmatch(rf'Week \d{{1,2}} Inactives:\s*{matchup}', headline.strip(), re.I)
    if not matched:
        raise ValueError('Article is not an explicit inactive list for the exact scheduled matchup')
    return article, 'legacy'


def _listed_players(soup, away, home):
    headings = {norm(label): club for club in (away, home)
                for label in (TEAMS[club], TEAMS[club].split()[-1])}
    listed = []
    seen_teams, seen_links = set(), set()
    for heading in soup.select('.story-part-rich-text-editor-wrapper h3'):
        club = headings.get(norm(heading.get_text(' ', strip=True)))
        if club is None:
            continue
        listing = heading.find_next_sibling()
        if club in seen_teams or listing is None or listing.name != 'ul':
            raise ValueError('Inactive team list is missing or ambiguous')
        seen_teams.add(club)
        for item in listing.find_all('li', recursive=False):
            links = item.select('a[href]')
            if len(links) != 1 or not _PLAYER_URL.fullmatch(links[0]['href']):
                raise ValueError('Official inactive row is missing a unique NFL player profile')
            profile = links[0]['href'].rstrip('/')
            name = links[0].get_text(' ', strip=True)
            if profile in seen_links or not norm(name):
                raise ValueError('Official inactive row has an ambiguous player identity')
            seen_links.add(profile)
            listed.append(dict(player=name, team=club, nfl_profile_url=f'https://www.nfl.com{profile}'))
    if seen_teams != {away, home} or not listed:
        raise ValueError('Expected explicit NFL inactive lists for both game teams')
    return listed


def _roundup_list(soup, away, home):
    """The league roundup uses separate, two-team blocks and may omit player links."""
    headings = {norm(TEAMS[club].split()[-1]): club for club in (away, home)}
    blocks = [block for block in soup.select('.story-part-rich-text-editor-wrapper')
              if {norm(h.get_text(' ', strip=True)) for h in block.find_all('h3', recursive=False)} == headings.keys()]
    if len(blocks) != 1:
        raise ValueError('Expected one official roundup block for the exact matchup')
    parts = blocks[0].find_all(recursive=False)
    if [part.name for part in parts] != ['h3', 'ul', 'h3', 'ul']:
        raise ValueError('Unexpected or incomplete official roundup matchup block')
    listed = []
    for header, listing in zip(parts[::2], parts[1::2], strict=True):
        club = headings[norm(header.get_text(' ', strip=True))]
        for item in listing.find_all('li', recursive=False):
            line = item.get_text(' ', strip=True)
            position = _TEAM_POSITION.match(line)
            if not position:
                raise ValueError('Roundup inactive row lacks an explicit position')
            listed.append(dict(player=line[position.end():].strip(), team=club, nfl_profile_url=None))
    return listed


def _packers_list(soup, away, home, slate):
    articles = soup.select('main article.nfl-c-article')
    if len(articles) != 1:
        raise ValueError('Expected one official Packers article body')
    article, = articles
    date_label = f'{slate:%b} {slate.day}, {slate.year}'
    if not any(re.fullmatch(rf'{re.escape(date_label)} at \d{{1,2}}:\d{{2}} [AP]M', cell.get_text(' ', strip=True))
               for cell in article.select('span')):
        raise ValueError('Official Packers article date does not match the slate')
    parts = [tag.find('p', recursive=False) for tag in article.select('.nfl-c-body-part--text')]
    roles = {TEAMS[club]: club for club in (away, home)}
    matches = defaultdict(list)
    for index, paragraph in enumerate(parts[:-1]):
        if paragraph and paragraph.find('strong', recursive=False) and paragraph.get_text(' ', strip=True) in roles:
            matches[roles[paragraph.get_text(' ', strip=True)]].append(parts[index+1])
    if matches.keys() != {away, home} or any(len(rows) != 1 or rows[0] is None for rows in matches.values()):
        raise ValueError('Expected explicit Packers article inactive lists for both teams')
    listed = []
    for club, (paragraph,) in matches.items():
        lines = []
        current = []
        for child in paragraph.children:
            if getattr(child, 'name', None) == 'br':
                lines.append(' '.join(' '.join(current).split()))
                current = []
            else:
                current.append(child.get_text(' ', strip=True) if getattr(child, 'name', None) else str(child))
        lines.append(' '.join(' '.join(current).split()))
        for line in filter(None, lines):
            position = _PACKERS_POSITION.match(line)
            if not position:
                raise ValueError('Official Packers inactive row lacks jersey and position')
            listed.append(dict(player=line[position.end():].strip(), team=club, nfl_profile_url=None))
    return listed


def _team_listed_players(soup, away, home, slate):
    """Read the verified Patriots two-club inactive template."""
    articles = soup.select('main article.nfl-c-article')
    if len(articles) != 1:
        raise ValueError('Expected one official team article body')
    article = articles[0]
    description = article.select_one('.nfl-c-article__description')
    summary = description.get_text(' ', strip=True) if description is not None else ''
    date_label = f'{slate:%B} {slate.day}, {slate.year}'
    if date_label not in summary or any(TEAMS[team] not in summary for team in (away, home)):
        raise ValueError('Official team inactive article description does not match the slate date and clubs')
    headings = {f'{TEAMS[team].upper()} INACTIVES': team for team in (away, home)}
    blocks = [block.find_all(recursive=False) for block in article.select('.nfl-c-body-part--text')]
    listed, seen_teams, seen_names = [], set(), set()
    for index, parts in enumerate(blocks):
        heading = parts[0] if len(parts) == 1 and parts[0].name == 'h3' else None
        club = headings.get(heading.get_text(' ', strip=True).upper()) if heading is not None else None
        if club is None:
            continue
        next_parts = blocks[index+1] if index+1 < len(blocks) else []
        if club in seen_teams or len(next_parts) != 1 or next_parts[0].name != 'p':
            raise ValueError('Official team inactive list is missing or ambiguous')
        seen_teams.add(club)
        paragraph = next_parts[0]
        if any(child.name != 'br' for child in paragraph.find_all()):
            raise ValueError('Unexpected official team inactive list markup')
        lines = paragraph.get_text('\n', strip=True).splitlines()
        if not lines:
            raise ValueError('Official team inactive list is empty')
        for line in lines:
            position = _TEAM_POSITION.match(line)
            if position is None:
                raise ValueError('Official team inactive row lacks an explicit position')
            row = dict(player=line[position.end():].strip(), team=club, nfl_profile_url=None)
            identity = inactive_identity_token(row, league=False)
            if identity in seen_names:
                raise ValueError('Duplicate official team inactive player')
            seen_names.add(identity)
            listed.append(row)
    if seen_teams != {away, home}:
        raise ValueError('Expected explicit official inactive lists for both game teams')
    return listed


def review_official_inactives(report, raw, *, source_url, slate_date, game_key,
                              kickoff_utc, retrieved_at, cutoff_utc):
    """Bind official listed players to exact contest IDs, without inferring activity.

    `report` comes from the actual contest importer/DAILY audit. `kickoff_utc`
    is the independently verified schedule. Saved bytes need their original
    verified retrieval time. Post-cutoff bytes yield an archive review only.
    """
    source_url = _article_url(source_url)
    if not isinstance(raw, bytes) or not raw or len(raw) > _MAX_HTML:
        raise ValueError('Expected nonempty NFL inactive HTML below 2 MiB')
    kickoff, retrieved, cutoff = map(stamp, (kickoff_utc, retrieved_at, cutoff_utc))
    target = game(game_key)
    slate = date.fromisoformat(slate_date)
    if not target or kickoff.astimezone(_ET).date() != slate:
        raise ValueError('Verified kickoff must match the requested slate date and game')
    away, home = target.split('@')
    league = is_league_article(source_url, away, home)
    pool = [p for p in report['players'] if game(p['game']) == target]
    if {team(p['team']) for p in pool} != {away, home} or any(
            p['contest_id'] != report['contest_id'] for p in pool):
        raise ValueError('Official article game must match both clubs in the exact contest')
    soup = BeautifulSoup(raw, 'html.parser')
    article, layout = _article_metadata(soup, source_url, away, home, league=league)
    if layout == 'league_saturday_doubleheader' and slate.weekday() != 5:
        raise ValueError('Saturday inactive article must match a Saturday slate')
    published, modified = map(stamp, (article.get('datePublished'), article.get('dateModified')))
    if not published <= modified <= retrieved:
        raise ValueError('NFL article publication, edition and retrieval chronology is invalid')
    if not kickoff - timedelta(hours=24) <= published < kickoff:
        raise ValueError('NFL article was not published in the 24 hours before this kickoff')
    reasons = []
    if published > cutoff:
        reasons.append('published_after_cutoff')
    if modified > cutoff:
        reasons.append('article_edition_after_cutoff')
    if retrieved > cutoff:
        reasons.append('retrieved_after_cutoff')
    if max(retrieved, cutoff) >= kickoff:
        reasons.append('kickoff_reached')

    by_identity = defaultdict(list)
    for player in pool:
        if player.get('positions') != ['DEF']:
            for name in nfl_contest_name_keys(player):
                by_identity[team(player['team']), name].append(player)
    report_sha256 = sha256(raw).hexdigest()
    if layout in {'league_roundup', 'league_saturday_doubleheader'}:
        rows = _roundup_list(soup, away, home)
        if layout == 'league_saturday_doubleheader':
            for row in rows:
                row['player'] = row['player'].removesuffix(_EMERGENCY_QB)
    elif layout == 'team_packers':
        rows = _packers_list(soup, away, home, slate)
    else:
        rows = _listed_players(soup, away, home) if league else _team_listed_players(soup, away, home, slate)
    profile_identity = league and layout == 'legacy'
    tokens = [inactive_identity_token(row, league=profile_identity) for row in rows]
    if not tokens or len(tokens) != len(set(tokens)):
        raise ValueError('Official inactive list is empty or has a duplicate player identity')
    evidence = []
    for row, token in zip(rows, tokens, strict=True):
        matches = by_identity[row['team'], norm(row['player'])]
        row['identity'] = 'matched' if len(matches) == 1 else 'ambiguous' if matches else 'missing_contest_identity'
        row['player_id'] = matches[0]['player_id'] if len(matches) == 1 else None
        if row['player_id'] is None or reasons:
            continue
        player = matches[0]
        evidence.append(dict(player_id=player['player_id'], team=player['team'], game=player['game'],
                             status='inactive', official=True, source=source_url,
                             record_id=f'{report_sha256}:{token}',
                             published_at=published.isoformat(), retrieved_at=retrieved.isoformat(),
                             observed_at=retrieved.isoformat(), article_modified_at=modified.isoformat(),
                             source_group='nfl_official_inactives', raw_sha256=report_sha256,
                             nfl_profile_url=row['nfl_profile_url'],
                             **({} if profile_identity else {'listed_player': row['player']})))
    roster = reconcile_roster([
        dict(player_id=p['player_id'], team=p['team'], game=p['game'], contest_status=p['status'])
        for p in pool
    ], evidence, cutoff_utc=cutoff.isoformat())
    return dict(contest_id=report['contest_id'], contest_sha256=report['contest_sha256'],
                slate_date=slate_date, game=target, kickoff_utc=kickoff.isoformat(), cutoff_utc=cutoff.isoformat(),
                source=source_url, source_group='nfl_official_inactives', raw_sha256=report_sha256,
                published_at=published.isoformat(), article_modified_at=modified.isoformat(),
                retrieved_at=retrieved.isoformat(), listed_inactives=rows, archive_only_reasons=reasons,
                game_day_roster_evidence=evidence, roster_review=roster, active_coverage_certified=False,
                **({'article_layout': layout} if layout != 'legacy' else {}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('contest', type=Path)
    parser.add_argument('--contest-id', required=True)
    parser.add_argument('--single-game', action='store_true')
    parser.add_argument('--url', required=True)
    parser.add_argument('--slate-date', required=True)
    parser.add_argument('--game', required=True)
    parser.add_argument('--kickoff-utc', required=True)
    parser.add_argument('--cutoff-utc', required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--html', type=Path, help='Original official article HTML and its verified retrieval time')
    mode.add_argument('--fetch-to', type=Path, help='Explicitly fetch the official article and retain raw HTML')
    parser.add_argument('--retrieved-at', help='Verified original retrieval timestamp of --html')
    args = parser.parse_args()
    if bool(args.html) != bool(args.retrieved_at):
        parser.error('--html and --retrieved-at must be supplied together')
    contest_raw = raw_bytes(args.contest.read_bytes())
    report = dict(contest_id=args.contest_id, contest_sha256=sha256(contest_raw).hexdigest(),
                  players=import_nfl_contest(contest_raw, expected_contest_id=args.contest_id,
                                             single_game=args.single_game))
    if args.html:
        html, retrieved = args.html.read_bytes(), args.retrieved_at
    else:
        html, retrieved = fetch_official_inactives(args.url)
        with args.fetch_to.open('xb') as destination:
            destination.write(html)
    print(json.dumps(review_official_inactives(report, html, source_url=args.url,
                     slate_date=args.slate_date, game_key=args.game, kickoff_utc=args.kickoff_utc,
                     retrieved_at=retrieved, cutoff_utc=args.cutoff_utc), indent=2))


if __name__ == '__main__':
    main()
