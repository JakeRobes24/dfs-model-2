"""Bounded RotoWire RSS evidence for NBA and NFL operator review."""
from base64 import b64encode
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import re
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from execution_budget import request_timeout
from model import norm


FEEDS = {sport: f'https://www.rotowire.com/rss/news.php?sport={sport}' for sport in ('NBA', 'NFL')}
ARTICLE_PATH = {'NBA': 'basketball', 'NFL': 'football'}
MAX_BYTES = 128 * 1024


def _publication(value):
    # The live RotoWire feed includes both AM/PM and a US zone abbreviation.
    meridiem = re.fullmatch(r'(.+ \d{1,2}:\d{2}:\d{2} [AP]M) (PST|PDT)', value)
    if not meridiem:
        return parsedate_to_datetime(value)
    local = datetime.strptime(meridiem[1], '%a, %d %b %Y %I:%M:%S %p')
    return local.replace(tzinfo=timezone(timedelta(hours={'PST': -8, 'PDT': -7}[meridiem[2]])))


def _load(source):
    with urlopen(Request(source, headers={'User-Agent': 'DFS Model 2.0 RSS reader'}), timeout=request_timeout(5)) as response:
        return response.read(MAX_BYTES + 1), response.headers.get('Age')


def _item(item, sport, received):
    source_date = item.findtext('pubDate', '').strip()
    try:
        published = _publication(source_date)
        link = urlsplit(item.findtext('link', '').strip())
    except (ValueError, OverflowError):
        return None
    guid = item.findtext('guid', '').strip()
    headline = item.findtext('title', '').strip()
    player, separator, summary = headline.partition(': ')
    if (published.tzinfo is None or published > received or not re.fullmatch(rf'{sport.lower()}\d+', guid)
            or link.scheme != 'https' or link.netloc != 'www.rotowire.com'
            or not re.fullmatch(rf'/+{ARTICLE_PATH[sport]}/player/[a-z0-9-]+', link.path)
            or not separator or not player or not summary or len(headline) > 350):
        return None
    return dict(record_id=guid, player=player, headline=headline, url=link.geturl(),
                source_date=source_date, published_at=published.astimezone(timezone.utc).isoformat(),
                publication_to_retrieval_seconds=(received - published).total_seconds(),
                freshness='recent' if received - published <= timedelta(hours=6) else 'older than six hours')


def acquire_player_news(sport, *, load=_load, clock=None):
    """Keep publication, receipt and cache clocks distinct. The feed is partial and advisory."""
    source = FEEDS[sport]
    raw, cache_age = load(source)
    received = (clock or (lambda: datetime.now(timezone.utc)))()
    if received.tzinfo is None:
        raise ValueError('Player news requires a timezone-aware retrieval time.')
    retrieved_at = received.astimezone(timezone.utc).isoformat()
    if len(raw) > MAX_BYTES:
        raise ValueError('Player news feed exceeds size limit.')
    document = raw.decode('utf-8-sig')
    if '\x00' in document or '<!DOCTYPE' in document or '<!ENTITY' in document:
        raise ValueError('Unsupported player news feed document.')
    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError as exc:
        raise ValueError('Invalid player news feed document.') from exc
    channel = root.find('channel')
    if (root.tag != 'rss' or channel is None
            or channel.findtext('title', '') != f'RotoWire.com Latest {sport} News'):
        raise ValueError('Player news feed did not identify the expected sport.')
    seen = {}
    conflicted = set()
    entries = channel.findall('item')
    rejected = 0
    for item in entries:
        row = _item(item, sport, received)
        if row is None:
            rejected += 1
            continue
        guid = row['record_id']
        if seen.setdefault(guid, row) != row:
            conflicted.add(guid)
    items = sorted((row for guid, row in seen.items() if guid not in conflicted),
                   key=lambda row: row['published_at'], reverse=True)
    return dict(version=1, source=source, source_family='rotowire', sport=sport,
                evidence_type='secondary_advisory_news', independent_origin_verified=False,
                retrieved_at=retrieved_at, cache_age_seconds=int(cache_age) if re.fullmatch(
                    r'\d{1,9}', str(cache_age)) else None, raw_sha256=sha256(raw).hexdigest(),
                raw_rss_b64=b64encode(raw).decode('ascii'),
                feed_entries=len(entries), rejected_entries=rejected, conflicting_guids=sorted(conflicted),
                items=items)


def contest_name_hints(capture, names):
    """Filter for review only. A headline lacks sufficient team/game scope to bind a contest ID."""
    counts = {}
    for name in names:
        key = norm(name)
        counts[key] = counts.get(key, 0) + 1
    return [row for row in capture['items'] if counts.get(norm(row['player'])) == 1]
