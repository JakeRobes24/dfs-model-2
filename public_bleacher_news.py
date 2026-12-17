"""Public Bleacher Report front-page RSS for advisory player-news review."""
from collections import Counter
from base64 import b64encode
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import re
from unicodedata import combining, normalize
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

from execution_budget import request_timeout
from public_news_cache import cached_observation, configured_cache


BLEACHER_REPORT_FEED = 'https://feeds.bleacherreport.com/articles'
MAX_BYTES = 2 * 1024 * 1024
SPORTS = ('NBA', 'NFL')
ARTICLE = re.compile(r'https://(?:www\.)?bleacherreport\.com/(?:articles|liveblogs)/(\d{6,12})-[a-z0-9-]+')
NEWS_KEYWORDS = re.compile(
    r'\b(?:injur\w*|inactiv\w*|questionable|doubtful|scratched|ruled (?:in|out)|'
    r'game[- ]time decision|minutes restriction|will miss|will play|playing in|available|'
    r'cleared|return(?:s|ing)?|start(?:s|ing)?|limited)\b', re.IGNORECASE)
REVIEW_ALIASES = {'victor wembanyama': ('wemby',), 'dylan harper': ('harper',)}


class _DirectFeed(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _load(source):
    request = Request(source, headers={
        'User-Agent': 'DFS Model 2.0 RSS reader',
        'Accept': 'application/rss+xml,application/xml,text/xml;q=0.9',
    })
    with build_opener(_DirectFeed()).open(request, timeout=request_timeout(5)) as response:
        if response.headers.get_content_type() not in {'text/xml', 'application/xml', 'application/rss+xml'}:
            raise ValueError('Bleacher Report response was not XML.')
        return response.read(MAX_BYTES + 1), response.headers.get('Age')


def _item(item, sports, received):
    headline = item.findtext('title', '').strip()
    summary = item.findtext('description', '').strip()
    url = item.findtext('link', '').strip()
    guid = item.findtext('guid', '').strip()
    article = ARTICLE.fullmatch(url)
    if article is None or guid != url or not 0 < len(headline) <= 350 or len(summary) > 4096:
        return None
    source_date = item.findtext('pubDate', '').strip()
    try:
        published = parsedate_to_datetime(source_date)
    except (ValueError, OverflowError):
        return None
    if published.tzinfo is None or published > received:
        return None
    return dict(record_id=article[1], url=url, sports=sports, headline=headline, summary=summary,
                source_date=source_date, published_at=published.astimezone(timezone.utc).isoformat(),
                publication_to_retrieval_seconds=(received - published).total_seconds(),
                injury_keyword=bool(NEWS_KEYWORDS.search(headline) or NEWS_KEYWORDS.search(summary)))


def _acquire(load, clock):
    """Acquire one publisher capture for both sports. Keep articles advisory."""
    raw, cache_age = load(BLEACHER_REPORT_FEED)
    received = (clock or (lambda: datetime.now(timezone.utc)))()
    if received.tzinfo is None:
        raise ValueError('Bleacher Report review requires a timezone-aware retrieval time.')
    if len(raw) > MAX_BYTES:
        raise ValueError('Bleacher Report feed exceeds size limit.')
    document = raw.decode('utf-8-sig')
    if '\x00' in document or '<!DOCTYPE' in document or '<!ENTITY' in document:
        raise ValueError('Unsupported Bleacher Report feed document.')
    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError as exc:
        raise ValueError('Invalid Bleacher Report feed document.') from exc
    channel = root.find('channel')
    if (root.tag != 'rss' or root.get('version') != '2.0' or channel is None
            or channel.findtext('title', '').strip() != 'Bleacher Report - Front Page'
            or channel.findtext('link', '').strip().rstrip('/') != 'https://bleacherreport.com'):
        raise ValueError('Feed did not identify the Bleacher Report front page.')
    entries = channel.findall('item')
    seen, conflicts, coverage = {}, set(), Counter()
    rejected = 0
    for item in entries:
        categories = {category.text for category in item.findall('category')}
        sports = [sport for sport in SPORTS if sport in categories]
        if not sports:
            continue
        coverage.update(sports)
        row = _item(item, sports, received)
        if row is None:
            rejected += 1
            continue
        if seen.setdefault(row['record_id'], row) != row:
            conflicts.add(row['record_id'])
    items = sorted((row for key, row in seen.items() if key not in conflicts),
                   key=lambda row: row['published_at'], reverse=True)
    build_clock = channel.findtext('lastBuildDate')
    try:
        built = parsedate_to_datetime(build_clock)
        lag = (received - built).total_seconds() if built.utcoffset() is not None and built <= received else None
    except (ValueError, TypeError, OverflowError):
        lag = None
    return dict(version=1, source=BLEACHER_REPORT_FEED, source_family='bleacher-report',
                evidence_type='secondary_advisory_news', independent_origin_verified=False,
                retrieved_at=received.astimezone(timezone.utc).isoformat(),
                feed_build_date=build_clock, build_to_retrieval_seconds=lag,
                cache_age_seconds=int(cache_age) if re.fullmatch(r'\d{1,9}', str(cache_age)) else None,
                raw_sha256=sha256(raw).hexdigest(), raw_rss_b64=b64encode(raw).decode('ascii'), feed_entries=len(entries),
                sport_entries={sport: coverage[sport] for sport in SPORTS}, rejected_entries=rejected,
                conflicting_guids=sorted(conflicts), items=items)


def acquire_bleacher_news(*, load=_load, clock=None, cache_dir=None):
    directory = cache_dir if cache_dir is not None else configured_cache()
    if directory is None:
        return _acquire(load, clock)
    state = cached_observation(directory, 'bleacher-report', 600, lambda: _acquire(load, clock), clock=clock)
    current, previous = state['current'], state['previous']
    if current is None:
        raise ValueError(state['attempt'].get('reason', 'Bleacher Report capture interrupted.'))
    updates = []
    if previous is not None and previous['raw_sha256'] != current['raw_sha256']:
        prior = {row['record_id']: row for row in previous['items']}
        for row in current['items']:
            before = prior.get(row['record_id'])
            if before and (before['headline'], before['summary']) != (row['headline'], row['summary']):
                updates.append(dict(record_id=row['record_id'], previous_headline=before['headline'],
                                    headline=row['headline'], previous_observed_at=previous['retrieved_at'],
                                    retrieved_at=current['retrieved_at'], previous_raw_sha256=previous['raw_sha256'],
                                    raw_sha256=current['raw_sha256'], published_at=row['published_at']))
    return dict(current, latest_attempt=state['attempt'], revised_articles=updates)


def _words(text):
    folded = normalize('NFKD', text.casefold()).replace("'", '').replace('’', '')
    plain = ''.join(char for char in folded if not combining(char))
    return ' '.join(re.findall(r'[^\W_]+', plain))


def _surname(key):
    words = key.split()
    return words[-2] if len(words) > 1 and words[-1] in {'jr', 'sr', 'ii', 'iii', 'iv'} else words[-1]


def bleacher_contest_hints(capture, sport, names, *, as_of=None):
    """Return timely name and reviewed alias leads for official follow-up."""
    received = datetime.fromisoformat(capture['retrieved_at'])
    cutoff = received if as_of is None else as_of
    if cutoff.tzinfo is None or received > cutoff:
        return []
    keyed = [(_words(name), name) for name in names if isinstance(name, str)]
    counts = Counter(key for key, _ in keyed)
    unique = [(f' {key} ', name) for key, name in keyed if counts[key] == 1 and ' ' in key]
    last_names = Counter(_surname(key) for key, _ in keyed if key)
    if sport == 'NBA':
        unique.extend((f' {alias} ', name) for key, name in keyed if counts[key] == 1
                      for alias in REVIEW_ALIASES.get(key, ())
                      if last_names[alias] <= int(_surname(key) == alias))
    leads = []
    for row in capture['items']:
        if sport not in row['sports'] or not row['injury_keyword']:
            continue
        published = datetime.fromisoformat(row['published_at'])
        if not cutoff - timedelta(hours=6) <= published <= received:
            continue
        texts = (f" {_words(row['headline'])} ", f" {_words(row['summary'])} ")
        players = list(dict.fromkeys(name for key, name in unique if any(key in text for text in texts)))
        if players:
            leads.append(dict(row, players=players))
    return leads
