"""Timestamped game weather for NFL research. Does not adjust projections."""
from base64 import b64decode, b64encode
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
import json
import math
import re
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from execution_budget import acquired, acquire_sources, request_timeout
from nfl_daily_audit import game, team
from nfl_projection_review import stamp

ET = ZoneInfo('America/New_York')
SCOREBOARD = 'https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard'
NWS = 'https://api.weather.gov'
GAME_DAY_WEATHER = 'https://gamedayweather.app/api/board.json'
MAX_JSON = 2_000_000
# Only venues reviewed against a venue/team source, keyed by exact schedule ID.
VENUES = {
    '11938': ('Highmark Stadium', False, 'outdoor', (42.7731, -78.7922),
              'https://www.buffalobills.com/news/how-to-watch-the-bills-ribbon-cutting-ceremony-at-highmark-stadium'),
    '3752': ('Acrisure Stadium', False, 'outdoor', (40.4467, -80.0158),
             'https://www.steelers.com/schedule/2026/'),
    '3727': ('Ford Field', True, 'fixed indoor', None, 'https://www.fordfield.com/about-ford-field'),
    '3687': ('AT&T Stadium', True, 'retractable roof unconfirmed', None,
             'https://static.www.nfl.com/league/apps/league-site/media-guides/2025/DAL.pdf'),
}
# ESPN and Game Day Weather identify the same Chiefs stadium under these
# specific names. Keep the IDs and locations in the match, not just the names.
ARROWHEAD_REFERENCE = 'https://www.chiefs.com/stadium/'


def fetch_json(url):
    result = json.loads(fetch_json_bytes(url))
    if not isinstance(result, dict):
        raise ValueError('Unexpected JSON response.')
    return result


def fetch_json_bytes(url):
    request = Request(url, headers={'User-Agent': 'DFS Model 2.0 weather research',
                                    'Accept': 'application/geo+json, application/json'})
    with urlopen(request, timeout=request_timeout(6)) as response:
        if response.geturl() != url:
            raise ValueError('Unexpected source redirect.')
        body = response.read(MAX_JSON + 1)
    if len(body) > MAX_JSON:
        raise ValueError('Weather response exceeds size limit.')
    return body


def _game_day_board(raw):
    if len(raw) > MAX_JSON:
        raise ValueError('Game Day Weather board exceeds the size limit.')
    board = json.loads(raw)
    if (not isinstance(board, dict) or board.get('schemaVersion') != '1.0'
            or type(board.get('stale')) is not bool or not isinstance(board.get('games'), list)):
        raise ValueError('Unsupported Game Day Weather board.')
    return board


def capture_game_day_weather(cache_dir, acquisition_deadline):
    """Keep the original bytes and respect the provider's next-update clock."""
    from public_news_cache import cached_observation

    def capture():
        raw = acquired(acquire_sources([partial(fetch_json_bytes, GAME_DAY_WEATHER)],
                                       deadline=acquisition_deadline)[0])
        observed = datetime.now(timezone.utc)
        board = _game_day_board(raw)
        _game_day_clocks(board, observed, observed)
        next_update = board.get('nextUpdate') or {}
        return dict(payload_b64=b64encode(raw).decode('ascii'), sha256=sha256(raw).hexdigest(),
                    retrieved_at=observed.isoformat(), next_update_at=next_update.get('at'))

    saved = cached_observation(cache_dir, 'game-day-weather', 300, capture, respect_next_update=True)
    current = saved['current']
    if current is None:
        return None, None, saved['attempt']
    raw = b64decode(current['payload_b64'], validate=True)
    if sha256(raw).hexdigest() != current['sha256']:
        raise ValueError('Game Day Weather cache checksum mismatch.')
    return raw, current['retrieved_at'], saved['attempt']


def _game_day_clocks(board, observed, cutoff):
    issued, generated = stamp(board['asOf']), stamp(board['generatedAt'])
    next_at = (board.get('nextUpdate') or {}).get('at')
    if not issued <= generated <= observed <= cutoff:
        raise ValueError('Game Day Weather observation was unavailable at the decision cutoff.')
    if next_at is not None and stamp(next_at) < issued:
        raise ValueError('Game Day Weather next-update clock precedes its publication.')
    return issued, generated, stamp(next_at) if next_at else None


def game_day_weather_review(audit, raw, schedule, *, slate_date, observed_at, cutoff_utc):
    """Match authorized weather to original contest games and verified kickoff/venue."""
    from nfl_late_swap import schedule_events

    board = _game_day_board(raw)
    observed, cutoff = stamp(observed_at), stamp(cutoff_utc)
    issued, generated, next_update = _game_day_clocks(board, observed, cutoff)
    games = sorted({game(row['game']) for row in audit['players']})
    received, matches = schedule_events(schedule, games, slate_date)
    if received > cutoff or not games or '' in games:
        raise ValueError('Exact dated schedule unavailable at this weather decision.')
    verified, candidates = defaultdict(list), defaultdict(list)
    for matchup, kickoff, event in matches:
        verified[matchup].append((kickoff, event))
    for row in board['games']:
        if isinstance(row, dict):
            candidates[game(f"{row.get('away', '')}@{row.get('home', '')}")].append(row)
    outcomes = []
    for matchup in games:
        outcome = dict(game=matchup, status='held', hours=[])
        try:
            (kickoff, event), = verified[matchup]
            row, = candidates[matchup]
            if row.get('kickoffTbd') is not False or stamp(row['kickoffUtc']) != kickoff or not cutoff < kickoff:
                raise ValueError('Provider kickoff differs from the verified open game.')
            if event.get('status', {}).get('type', {}).get('state') != 'pre':
                raise ValueError('Official game is not scheduled and open.')
            venue = event['venue']
            stadium = row['stadium']
            if stadium['name'] != venue['fullName']:
                address = venue.get('address') or {}
                if ((venue.get('id'), venue['fullName'], address.get('city'), address.get('state'),
                     address.get('country')) != ('3622', 'Arrowhead Stadium', 'Kansas City', 'MO', 'USA')
                        or (stadium.get('id'), stadium['name'], stadium.get('city'), stadium.get('tz'),
                            stadium.get('country')) != ('kc', 'GEHA Field at Arrowhead Stadium', 'Kansas City',
                                                         'America/Chicago', 'United States')
                        or not matchup.endswith('@KC')):
                    raise ValueError('Provider stadium differs from the verified schedule.')
                outcome['venue_identity'] = dict(match='reviewed_alias', schedule_venue_id=venue['id'],
                                                 provider_venue_id=stadium['id'], schedule_name=venue['fullName'],
                                                 provider_name=stadium['name'], reference=ARROWHEAD_REFERENCE)
            forecast = stamp(row['asOf'])
            if forecast > generated:
                raise ValueError('Game forecast postdates its board.')
            game_next = (row.get('nextUpdate') or {}).get('at')
            due = min((clock for clock in (next_update, stamp(game_next) if game_next else None)
                       if clock is not None), default=None)
            if board['stale'] or (due is not None and due <= cutoff) or cutoff - forecast > timedelta(hours=24):
                raise ValueError('Forecast stale or due for an updated observation.')
            roof = row['roof']
            if (roof.get('type') == 'outdoor' and venue.get('indoor') is True
                    or roof.get('type') == 'fixed' and roof.get('state') == 'closed' and venue.get('indoor') is False):
                raise ValueError('Provider roof and schedule exposure disagree.')
            link = f"https://gamedayweather.app/game/{row['gameId']}"
            if row['url'] != link or not re.fullmatch(r'\d{4}-w\d{2}-[a-z]+-[a-z]+', row['gameId']):
                raise ValueError('Unverifiable provider game URL.')
            hours = []
            metrics = {'tempF': (-100, 150), 'windMph': (0, 160), 'gustMph': (0, 200), 'popPct': (0, 100)}
            for hour in row['hours']:
                at = stamp(hour['timeUtc'])
                if abs(at - kickoff) > timedelta(hours=3):
                    raise ValueError('Unexpected provider hour outside the kickoff window.')
                values = {k: numeric(hour.get(k), *limits) for k, limits in metrics.items()}
                if any(hour.get(k) is not None and values[k] is None for k in metrics):
                    raise ValueError('Invalid hourly weather measurement.')
                hours.append(dict(time_utc=at.isoformat(), **values))
            if len({hour['time_utc'] for hour in hours}) != len(hours):
                raise ValueError('Duplicate provider hourly observations.')
            outcome.update(status='verified advisory' if hours else 'matched game without hourly weather',
                           kickoff_utc=kickoff.isoformat(), venue=venue['fullName'], provider_roof=roof,
                           source_url=link, hourly_upstream=row.get('hourlySource'), forecast_asof=forecast.isoformat(),
                           hours=sorted(hours, key=lambda hour: hour['time_utc']))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            outcome['reason'] = ('Missing or ambiguous exact ordered game in provider or schedule.'
                                 if len(verified[matchup]) != 1 or len(candidates[matchup]) != 1 else str(exc))
        outcomes.append(outcome)
    return dict(contest_id=audit['contest_id'], contest_sha256=audit['contest_sha256'], daily_sha256=audit['daily_sha256'],
                slate_date=slate_date, as_of=issued.isoformat(), generated_at=generated.isoformat(),
                observed_at=observed.isoformat(), schedule_observed_at=received.isoformat(),
                original_sha256=sha256(raw).hexdigest(), verification_cutoff=cutoff.isoformat(),
                source=GAME_DAY_WEATHER, attribution='Game Day Weather (gamedayweather.app)', advisory_only=True,
                scoring_use=False, training_allowed=False, games=outcomes)


def match_schedule(payload, slate_day, matchups):
    """Use the ordered away/home pair and Eastern slate date from the contest."""
    by_game = defaultdict(list)
    for event in payload['events']:
        for competition in event['competitions']:
            sides = {row['homeAway']: team(row['team']['abbreviation']) for row in competition['competitors']}
            if len(competition['competitors']) != 2 or set(sides) != {'away', 'home'}:
                continue
            matchup = game(f"{sides['away']}@{sides['home']}")
            kickoff = stamp(competition['date'])
            if matchup in matchups and kickoff.astimezone(ET).date() == slate_day:
                by_game[matchup].append(competition)
    return {matchup: records[0] for matchup, records in by_game.items() if len(records) == 1}


def forecast_timestamp(properties, observed, deadline):
    updated = stamp(properties['updateTime'])
    generated = stamp(properties.get('generatedAt', properties['updateTime']))
    if not observed - timedelta(hours=24) <= updated <= generated <= observed <= deadline:
        raise ValueError('Forecast is stale, later than the review, or outside the decision window.')
    return updated


def numeric(value, lower, upper):
    return value if type(value) in (int, float) and math.isfinite(value) and lower <= value <= upper else None


def gust_at(grid, start):
    """Read the unique NWS gust period covering the hourly timestamp."""
    gusts = grid['windGust']
    factors = {'wmoUnit:km_h-1': 0.621371, 'wmoUnit:m_s-1': 2.236936, 'wmoUnit:mi_h-1': 1}
    factor = factors.get(gusts['uom'])
    if factor is None:
        return None
    matches = []
    for period in gusts['values']:
        start_raw, _, duration = period['validTime'].partition('/')
        length = re.fullmatch(r'PT(\d+)H', duration)
        if length is None:
            continue
        left = stamp(start_raw)
        if left <= start < left + timedelta(hours=int(length[1])):
            matches.append(numeric(period['value'], 0, 300))
    return round(matches[0] * factor, 1) if len(matches) == 1 and matches[0] is not None else None


def parse_hourly(properties, kickoff, observed, deadline, grid=None):
    """Extract the hourly bins overlapping kickoff through three hours after."""
    updated = forecast_timestamp(properties, observed, deadline)
    if grid is not None and forecast_timestamp(grid, observed, deadline) != updated:
        grid = None
    end = kickoff + timedelta(hours=3)
    periods = []
    for source in properties['periods']:
        left, right = stamp(source['startTime']), stamp(source['endTime'])
        if right <= kickoff or left >= end:
            continue
        if right-left != timedelta(hours=1):
            raise ValueError('Expected one-hour forecast bins.')
        wind = re.fullmatch(r'(\d{1,3})(?:\s*(?:to|-)\s*(\d{1,3}))? mph', source.get('windSpeed') or '')
        pop = source.get('probabilityOfPrecipitation') or {}
        periods.append((left, right, {
            'start': left.isoformat(), 'end': right.isoformat(),
            'temperature_f': numeric(source.get('temperature'), -100, 150) if source.get('temperatureUnit') == 'F' else None,
            'precipitation_probability_pct': numeric(pop.get('value'), 0, 100) if pop.get('unitCode') == 'wmoUnit:percent' else None,
            'sustained_wind_mph': numeric(int(wind[2] or wind[1]), 0, 160) if wind else None,
            'wind_direction': source.get('windDirection') or None,
            'gust_mph': gust_at(grid, left) if grid is not None else None,
            'forecast': source.get('shortForecast') or None,
        }))
    periods.sort(key=lambda p: p[0])
    if (not periods or periods[0][0] > kickoff or periods[-1][1] < end
            or any(a[1] != b[0] for a, b in zip(periods, periods[1:]))):
        raise ValueError('Incomplete or conflicting kickoff weather coverage.')
    return updated, [item[2] for item in periods]


def outdoor_forecast(coords, kickoff, deadline, clock):
    point_url = f'{NWS}/points/{coords[0]:.4f},{coords[1]:.4f}'
    point = fetch_json(point_url)['properties']
    hourly_url, grid_url = point['forecastHourly'], point['forecastGridData']
    if (re.fullmatch(NWS.replace('.', r'\.') + r'/gridpoints/[A-Z]{3}/\d+,\d+', grid_url) is None
            or hourly_url != grid_url + '/forecast/hourly'):
        raise ValueError('Unexpected NWS grid URL.')
    forecast = fetch_json(hourly_url)['properties']
    observed = clock()
    grid_used = None
    try:
        grid = fetch_json(grid_url)['properties']
        grid_observed = clock()
        if forecast_timestamp(grid, grid_observed, deadline) == forecast_timestamp(forecast, observed, deadline):
            # Invalid/missing gust data should never hide a usable hourly forecast.
            if grid['windGust']['uom'] and isinstance(grid['windGust']['values'], list):
                grid_used = grid
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        updated, hours = parse_hourly(forecast, kickoff, observed, deadline, grid_used)
    except (ValueError, KeyError, TypeError):
        updated, hours = parse_hourly(forecast, kickoff, observed, deadline)
        grid_used = None
    flags = []
    if any((h['precipitation_probability_pct'] or 0) >= 50 for h in hours):
        flags.append('Precipitation')
    if any((h['sustained_wind_mph'] or 0) >= 15 or (h['gust_mph'] or 0) >= 25 for h in hours):
        flags.append('Wind')
    missing = [field for field in ('temperature_f', 'precipitation_probability_pct', 'sustained_wind_mph', 'gust_mph')
               if any(hour[field] is None for hour in hours)]
    return dict(status='Forecast captured' if not missing else 'Forecast captured with missing measurements',
                missing_measurements=missing, point_source=point_url, forecast_source=hourly_url,
                gust_source=grid_url if grid_used is not None else None,
                gust_observed_at=grid_observed.isoformat() if grid_used is not None else None,
                forecast_updated_at=updated.isoformat(), observed_at=observed.isoformat(),
                hours=hours, review_flags=flags)


def collect_nfl_weather(audit, slate_day, *, cutoff_utc=None, clock=None, acquisition_deadline=None):
    slate_day = date.fromisoformat(slate_day)
    clock = clock or (lambda: datetime.now(timezone.utc))
    requested = stamp(cutoff_utc) if cutoff_utc else None
    matchups = sorted({game(row['game']) for row in audit['players']})
    if not matchups or not all(matchups):
        raise ValueError('Use a reconciled contest with exact matchups.')
    schedule_url = f'{SCOREBOARD}?dates={slate_day:%Y%m%d}'
    schedule = {}
    try:
        response = acquire_sources([partial(fetch_json, schedule_url)], deadline=acquisition_deadline)
        schedule = match_schedule(acquired(response[0]), slate_day, matchups)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    schedule_observed = clock()
    first = min((stamp(row['date']) for row in schedule.values()), default=None)
    deadline = min(requested, first) if requested and first else requested or first

    def review(matchup):
        row = dict(game=matchup, status='Schedule matchup unavailable or ambiguous', hours=[])
        event = schedule.get(matchup)
        if not event:
            return row
        kickoff = stamp(event['date'])
        venue = event.get('venue') or {}
        status = event.get('status', {}).get('type', {})
        row.update(kickoff=kickoff.isoformat(), venue=venue.get('fullName'),
                   event_id=event.get('id'), status='Venue exposure unverified')
        verified = VENUES.get(venue.get('id'))
        if not verified or (venue.get('fullName'), venue.get('indoor')) != verified[:2]:
            return row
        _, _, exposure, coords, venue_source = verified
        row.update(exposure=exposure, venue_source=venue_source, status=exposure.capitalize())
        if exposure != 'outdoor':
            return row
        if len(schedule) != len(matchups) or deadline is None:
            row['status'] = 'Full contest schedule required for pre-lock weather'
        elif schedule_observed >= deadline or status.get('name') != 'STATUS_SCHEDULED':
            row['status'] = 'Pre-lock forecast unavailable after cutoff or schedule change'
        else:
            try:
                row.update(outdoor_forecast(coords, kickoff, deadline, clock))
            except (OSError, ValueError, KeyError, TypeError):
                row['status'] = 'No verified hourly forecast for the decision window'
        return row

    forecasts = acquire_sources([partial(review, matchup) for matchup in matchups],
                                deadline=acquisition_deadline, workers=4)
    rows = [acquired(future) if future is not None else
            dict(game=matchup, status='Weather acquisition budget expired', hours=[])
            for matchup, future in zip(matchups, forecasts)]
    return dict(contest_id=audit['contest_id'], contest_sha256=audit['contest_sha256'],
                slate_date=slate_day.isoformat(), decision_cutoff=deadline.isoformat() if deadline else None,
                schedule_source=schedule_url, schedule_observed_at=schedule_observed.isoformat(), games=rows)
