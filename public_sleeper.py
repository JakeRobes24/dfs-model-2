"""Sleeper's public player-map and roster-add trends for operator review."""
from base64 import b64encode
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from threading import Lock
from time import monotonic
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from model import norm
from nfl_daily_audit import game as nfl_game, team as nfl_team
from slate_import import game_code as nba_game, team_code as nba_team


API = 'https://api.sleeper.app/v1/players'
ATTRIBUTION = 'Sleeper API · Free noncommercial player-map and roster-add data'
SPORTS = {'NBA': 'nba', 'NFL': 'nfl'}
LOOKBACK_HOURS = 1
TREND_LIMIT = 25
CADENCE_SECONDS = {'map': 24 * 60 * 60, 'trending': 5 * 60}
MAX_BYTES = {'map': 24 * 1024 * 1024, 'trending': 64 * 1024}
PLAYER_ID = re.compile(r'[A-Za-z0-9_-]{1,40}')
MAP_FIELDS = ('active', 'depth_chart_order', 'injury_status', 'injury_body_part', 'search_full_name')


class _ExactEndpoint(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _load(url, limit):
    request = Request(url, headers={'Accept': 'application/json', 'User-Agent': 'DFS Model 2.0 noncommercial research'})
    with build_opener(_ExactEndpoint()).open(request, timeout=8) as response:
        if response.headers.get_content_type() != 'application/json':
            raise ValueError('Sleeper returned an unsupported response type.')
        return response.read(limit + 1), response.headers.get('Age')


def _aware_utc(value):
    if value.utcoffset() is None:
        raise ValueError('Sleeper acquisition requires a timezone-aware clock.')
    return value.astimezone(timezone.utc)


def _player_map(data):
    if not isinstance(data, dict) or not data:
        raise ValueError('Sleeper returned an empty or malformed player map.')
    players = {}
    for pid, row in data.items():
        if (not PLAYER_ID.fullmatch(pid) or not isinstance(row, dict) or row.get('player_id') != pid
                or not isinstance(row.get('full_name'), str) or not norm(row['full_name'])):
            continue
        players[pid] = dict(player=row['full_name'], team=row.get('team'), position=row.get('position'),
                            map_context={field: row.get(field) for field in MAP_FIELDS})
    if not players:
        raise ValueError('Sleeper player map has no verified provider identities.')
    return players, dict(response_rows=len(data), usable_map_rows=len(players),
                         rejected_rows=len(data) - len(players))


def _trending(data):
    if not isinstance(data, list) or len(data) > TREND_LIMIT:
        raise ValueError('Sleeper did not return a bounded trending result.')
    counts, conflicts = {}, set()
    rejected = 0
    for row in data:
        pid = row.get('player_id') if isinstance(row, dict) else None
        count = row.get('count') if isinstance(row, dict) else None
        if not isinstance(pid, str) or not PLAYER_ID.fullmatch(pid) or type(count) is not int or count < 0:
            rejected += 1
            continue
        if counts.setdefault(pid, count) != count:
            conflicts.add(pid)
    return {pid: count for pid, count in counts.items() if pid not in conflicts}, dict(
        response_rows=len(data), duplicate_rows=len(data) - rejected - len(counts),
        rejected_rows=rejected, conflicting_ids=sorted(conflicts))


class SleeperAcquirer:
    """Share bounded lookup windows within one process, including failures."""

    def __init__(self, *, load=_load, clock=None, elapsed=monotonic):
        self._load = load
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._elapsed = elapsed
        self._cache = {}
        self._lock = Lock()

    def _capture(self, sport, endpoint):
        parts = f'{API}/{SPORTS[sport]}'
        url = parts if endpoint == 'map' else f'{parts}/trending/add?lookback_hours={LOOKBACK_HOURS}&limit={TREND_LIMIT}'
        cache_key = sport, endpoint
        with self._lock:
            cached = self._cache.get(cache_key)
            if cached is not None and self._elapsed() < cached[0]:
                return cached[1]
            requested = _aware_utc(self._clock())
            receipt = dict(source=url, requested_at=requested.isoformat(), published_at=None,
                           retrieved_at=None, raw_sha256=None)
            rows = {}
            try:
                raw, cache_age = self._load(url, MAX_BYTES[endpoint])
                retrieved = _aware_utc(self._clock())
                if len(raw) > MAX_BYTES[endpoint]:
                    raise ValueError('Sleeper response exceeds its byte limit.')
                receipt.update(
                    retrieved_at=retrieved.isoformat(), raw_sha256=sha256(raw).hexdigest(),
                    response_bytes=len(raw),
                    cache_age_seconds=int(cache_age) if re.fullmatch(r'\d{1,9}', str(cache_age)) else None,
                )
                if retrieved < requested:
                    raise ValueError('Sleeper acquisition clock moved backward.')
                data = json.loads(raw)
                rows, summary = (_player_map if endpoint == 'map' else _trending)(data)
                receipt.update(summary, outcome='captured')
                if endpoint == 'trending':
                    receipt['raw_trending_b64'] = b64encode(raw).decode('ascii')
            except HTTPError as exc:
                receipt.update(outcome='unavailable', reason=f'HTTP {exc.code}')
            except (OSError, ValueError) as exc:
                reason = str(exc) if type(exc) is ValueError else type(exc).__name__
                receipt.update(outcome='unavailable', reason=reason)
            result = rows, receipt
            self._cache[cache_key] = (self._elapsed() + CADENCE_SECONDS[endpoint], result)
            return result

    def acquire(self, sport):
        key = sport.upper()
        if key not in SPORTS:
            raise ValueError('Sleeper review supports NBA and NFL only.')
        players, map_receipt = self._capture(key, 'map')
        counts, trend_receipt = self._capture(key, 'trending')
        items = []
        for pid, count in counts.items():
            if pid in players:
                identity = players[pid]
                items.append(dict(
                    **identity, record_id=pid, count=count, published_at=None,
                    retrieved_at=trend_receipt['retrieved_at'],
                    headline=f"{identity['player']} · {count} roster adds in Sleeper's one-hour window",
                ))
        return dict(
            version=1, source='https://docs.sleeper.com/', source_family='sleeper', sport=key,
            attribution=ATTRIBUTION, evidence_type='roster_trend_advisory',
            independent_origin_verified=False, published_at=None,
            retrieved_at=trend_receipt['retrieved_at'] or map_receipt['retrieved_at'],
            sources={'map': map_receipt, 'trending': trend_receipt},
            lookback_hours=LOOKBACK_HOURS, limit=TREND_LIMIT,
            unmapped_ids=sorted(set(counts) - set(players)), items=items,
        )


_public = SleeperAcquirer()


def acquire_sleeper(sport):
    """Read keyless advisory data without admitting map labels into scoring."""
    return _public.acquire(sport)


def contest_sleeper_hints(capture, rows):
    """Display exact name/team leads with matchup inherited from FanDuel."""
    team_code, game_code = (nba_team, nba_game) if capture['sport'] == 'NBA' else (nfl_team, nfl_game)
    identities = defaultdict(list)
    for row in rows:
        name, team, game = norm(row.get('player') or ''), team_code(row.get('team')), game_code(row.get('game'))
        contest_id = row.get('contest_id')
        if isinstance(contest_id, str) and contest_id and name and team and team in game.split('@'):
            identities[name, team].append(dict(contest_id=contest_id, team=team, game=game))
    hints = []
    for item in capture['items']:
        matches = identities[norm(item['player']), team_code(item.get('team'))]
        if len(matches) == 1:
            hints.append(dict(item, contest_match=matches[0]))
    return hints
