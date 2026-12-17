"""Sleeper's public player-map and roster-add trends for operator review."""
from base64 import b64encode
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from threading import Lock
from time import monotonic
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from execution_budget import request_timeout
from model import norm
from nfl_daily_audit import game as nfl_game, team as nfl_team
from public_news_cache import cached_observation, configured_cache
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
    with build_opener(_ExactEndpoint()).open(request, timeout=request_timeout(8)) as response:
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
                            map_context={field: row[field] for field in MAP_FIELDS if field in row})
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

    def __init__(self, *, load=_load, clock=None, elapsed=monotonic, cache_dir=None):
        self._load = load
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._elapsed = elapsed
        self._cache = {}
        self._lock = Lock()
        self._cache_dir = cache_dir

    def _payload(self, url, endpoint):
        requested = _aware_utc(self._clock())
        raw, cache_age = self._load(url, MAX_BYTES[endpoint])
        retrieved = _aware_utc(self._clock())
        if len(raw) > MAX_BYTES[endpoint]:
            raise ValueError('Sleeper response exceeds its byte limit.')
        if retrieved < requested:
            raise ValueError('Sleeper acquisition clock moved backward.')
        rows, summary = (_player_map if endpoint == 'map' else _trending)(json.loads(raw))
        original = b64encode(raw).decode('ascii')
        receipt = dict(source=url, requested_at=requested.isoformat(), published_at=None,
                       retrieved_at=retrieved.isoformat(), raw_sha256=sha256(raw).hexdigest(),
                       response_bytes=len(raw), outcome='captured', **summary)
        receipt['cache_age_seconds'] = int(cache_age) if re.fullmatch(r'\d{1,9}', str(cache_age)) else None
        if endpoint == 'trending':
            receipt['raw_trending_b64'] = original
        return dict(rows=rows, receipt=receipt, retrieved_at=receipt['retrieved_at'], original=original)

    def _capture(self, sport, endpoint):
        parts = f'{API}/{SPORTS[sport]}'
        url = parts if endpoint == 'map' else f'{parts}/trending/add?lookback_hours={LOOKBACK_HOURS}&limit={TREND_LIMIT}'
        cache_key = sport, endpoint
        directory = self._cache_dir() if callable(self._cache_dir) else self._cache_dir
        if directory is not None:
            state = cached_observation(directory, f'sleeper-{sport.lower()}-{endpoint}',
                                       CADENCE_SECONDS[endpoint], lambda: self._payload(url, endpoint), clock=self._clock)
            current = state['current']
            if current is None:
                return {}, dict(source=url, published_at=None, retrieved_at=None, raw_sha256=None,
                                requested_at=state['attempt']['attempted_at'],
                                outcome='unavailable', reason=state['attempt'].get('reason', 'Capture interrupted'),
                                previous_success=None, latest_attempt=state['attempt']), None
            return current['rows'], dict(current['receipt'], latest_attempt=state['attempt']), state['previous']
        with self._lock:
            cached = self._cache.get(cache_key)
            if cached is not None and self._elapsed() < cached[0]:
                return cached[1]
            requested = _aware_utc(self._clock())
            receipt = dict(source=url, requested_at=requested.isoformat(), published_at=None,
                           retrieved_at=None, raw_sha256=None)
            rows = {}
            try:
                saved = self._payload(url, endpoint)
                rows, receipt = saved['rows'], saved['receipt']
            except HTTPError as exc:
                receipt.update(outcome='unavailable', reason=f'HTTP {exc.code}')
            except (OSError, ValueError) as exc:
                reason = str(exc) if type(exc) is ValueError else type(exc).__name__
                receipt.update(outcome='unavailable', reason=reason)
            result = rows, receipt, None
            self._cache[cache_key] = (self._elapsed() + CADENCE_SECONDS[endpoint], result)
            return result

    def acquire(self, sport):
        key = sport.upper()
        if key not in SPORTS:
            raise ValueError('Sleeper review supports NBA and NFL only.')
        players, map_receipt, previous_map = self._capture(key, 'map')
        counts, trend_receipt, previous_trend = self._capture(key, 'trending')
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
            map_changes=_map_changes(players, map_receipt, previous_map),
            trend_changes=_trend_changes(counts, trend_receipt, previous_trend),
        )


def _change_receipt(current, previous):
    return dict(previous_observed_at=previous['retrieved_at'], retrieved_at=current['retrieved_at'],
                published_at=None, previous_raw_sha256=previous['raw_sha256'], raw_sha256=current['raw_sha256'])


def _map_changes(players, receipt, previous):
    if previous is None or receipt['raw_sha256'] == previous['receipt']['raw_sha256']:
        return []
    changes = []
    for pid in sorted(players.keys() & previous['rows'].keys()):
        prior, current = previous['rows'][pid], players[pid]
        if norm(prior['player']) != norm(current['player']):
            continue
        before, after = prior['map_context'], current['map_context']
        fields = {field: dict(previous=before.get(field), current=after.get(field),
                              previous_present=field in before, current_present=field in after)
                  for field in MAP_FIELDS if before.get(field) != after.get(field) or (field in before) != (field in after)}
        if prior['team'] != current['team']:
            fields['team'] = dict(previous=prior['team'], current=current['team'])
        if fields:
            changes.append(dict(**current, record_id=pid, changed_map_fields=fields,
                                headline=f"{current['player']} · Sleeper map changed ({', '.join(fields)})",
                                **_change_receipt(receipt, previous['receipt'])))
    return changes


def _trend_changes(counts, receipt, previous):
    if previous is None or receipt['raw_sha256'] == previous['receipt']['raw_sha256']:
        return []
    return [dict(record_id=pid, previous=previous['rows'].get(pid), current=counts.get(pid),
                 **_change_receipt(receipt, previous['receipt']))
            for pid in sorted(previous['rows'].keys() | counts.keys()) if counts.get(pid) != previous['rows'].get(pid)]


_public = SleeperAcquirer(cache_dir=configured_cache)


def acquire_sleeper(sport):
    """Read keyless advisory data without admitting map labels into scoring."""
    return _public.acquire(sport)


def contest_sleeper_hints(capture, rows, *, as_of=None):
    """Display exact name/team leads with matchup inherited from FanDuel."""
    team_code, game_code = (nba_team, nba_game) if capture['sport'] == 'NBA' else (nfl_team, nfl_game)
    identities = defaultdict(list)
    for row in rows:
        name, team, game = norm(row.get('player') or ''), team_code(row.get('team')), game_code(row.get('game'))
        contest_id = row.get('contest_id')
        if isinstance(contest_id, str) and contest_id and name and team and team in game.split('@'):
            identities[name, team].append(dict(contest_id=contest_id, team=team, game=game))
    hints = []
    for item in [*capture.get('map_changes', ()), *capture['items']]:
        if as_of is not None:
            change = 'changed_map_fields' in item
            source = capture.get('sources', {}).get('map' if change else 'trending', {})
            observed = item.get('retrieved_at') or source.get('retrieved_at') or capture.get('retrieved_at')
            if not isinstance(observed, str):
                continue
            seen = datetime.fromisoformat(observed)
            window = timedelta(days=1) if change else timedelta(minutes=15)
            if seen.utcoffset() is None or not as_of - window <= seen <= as_of:
                continue
        matches = identities[norm(item['player']), team_code(item.get('team'))]
        if len(matches) == 1:
            hints.append(dict(item, contest_match=matches[0]))
    return hints
