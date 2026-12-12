from base64 import b64decode
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from urllib.error import HTTPError

import pytest

from public_sleeper import CADENCE_SECONDS, SleeperAcquirer, contest_sleeper_hints


NOW = datetime(2026, 12, 11, 3, tzinfo=timezone.utc)


def supplied_players(team='JAC'):
    return {
        '1': dict(player_id='1', full_name='Exact Name', team=team, position='WR', active=False,
                  depth_chart_order=2, injury_status='Out', injury_body_part='Knee', search_full_name='exactname'),
        '2': dict(player_id='2', full_name='Same Name', team=team),
        'bad': dict(player_id='other', full_name='Wrong Identity', team=team),
    }


def fixture_client(player_map, trending):
    def load(url, limit):
        return json.dumps(trending if '/trending/' in url else player_map).encode(), '11'

    return SleeperAcquirer(load=load, clock=lambda: NOW)


def test_public_identity_join_preserves_advisory_fields_and_rejects_conflicts():
    rows = [
        {'player_id': '1', 'count': 5}, {'player_id': '1', 'count': 5},
        {'player_id': '2', 'count': 3}, {'player_id': '2', 'count': 10},
        {'player_id': 'unknown', 'count': 3}, {'player_id': 'bad', 'count': 3},
        {'player_id': 'another', 'count': True},
    ]
    capture = fixture_client(supplied_players(), rows).acquire('NFL')
    trend = capture['sources']['trending']
    assert trend['raw_sha256'] == sha256(json.dumps(rows).encode()).hexdigest()
    assert b64decode(trend['raw_trending_b64'], validate=True) == json.dumps(rows).encode()
    assert trend['cache_age_seconds'] == 11 and trend['response_rows'] == len(rows)
    assert trend['conflicting_ids'] == ['2'] and trend['rejected_rows'] == 1 and trend['duplicate_rows'] == 2
    assert capture['unmapped_ids'] == ['bad', 'unknown']
    assert capture['sources']['map']['usable_map_rows'] == 2
    assert capture['sources']['map']['rejected_rows'] == 1
    item, = capture['items']
    assert (item['record_id'], item['count'], item['player'], item['team']) == ('1', 5, 'Exact Name', 'JAC')
    assert item['map_context']['active'] is False and item['map_context']['injury_status'] == 'Out'
    assert item['published_at'] is None and capture['published_at'] is None
    assert item['retrieved_at'] == trend['retrieved_at'] == NOW.isoformat()
    assert capture['evidence_type'] == 'roster_trend_advisory'
    assert not capture['independent_origin_verified'] and 'official' not in item and 'status' not in item


@pytest.mark.parametrize(('sport', 'raw_team', 'team', 'game'), [
    ('NBA', 'PHO', 'PHX', 'PHX@LAL'),
    ('NFL', 'JAC', 'JAX', 'JAX@NE'),
])
def test_contest_hints_use_exact_player_team_and_inherit_fanduel_game(sport, raw_team, team, game):
    capture = fixture_client(supplied_players(raw_team), [{'player_id': '1', 'count': 5}]).acquire(sport.lower())
    row = dict(player='Exact Name', team=team, game=game, contest_id='123-456')
    expected = dict(contest_id='123-456', team=team, game=game)
    assert contest_sleeper_hints(capture, [row])[0]['contest_match'] == expected
    assert contest_sleeper_hints(capture, [row, dict(row, contest_id='123-457')]) == []
    assert contest_sleeper_hints(capture, [dict(row, player='Exact Name Jr')]) == []
    assert contest_sleeper_hints(capture, [dict(row, team='PHI')]) == []
    assert contest_sleeper_hints(capture, [dict(row, game=None)]) == []
    assert 'contest_match' not in capture['items'][0]


def test_map_prevents_duplicate_requests_for_full_day_and_trending_rechecks():
    calls = []
    seconds = [0]

    def load(url, limit):
        calls.append(url)
        return json.dumps([] if '/trending/' in url else supplied_players()).encode(), None

    client = SleeperAcquirer(load=load, clock=lambda: NOW + timedelta(seconds=seconds[0]), elapsed=lambda: seconds[0])
    first = client.acquire('NFL')
    seconds[0] = CADENCE_SECONDS['trending'] - 1
    assert client.acquire('NFL') == first and len(calls) == 2
    seconds[0] = CADENCE_SECONDS['trending']
    second = client.acquire('NFL')
    assert len(calls) == 3 and second['sources']['map'] == first['sources']['map']
    assert second['sources']['trending']['retrieved_at'] != first['sources']['trending']['retrieved_at']
    seconds[0] = CADENCE_SECONDS['map']
    assert client.acquire('NFL')['sources']['map'] != first['sources']['map']
    assert len(calls) == 5 and calls[0] == calls[3] and 'lookback_hours=1&limit=25' in calls[1]
    assert client.acquire('NBA')['sources']['map']['source'].endswith('/nba')


def test_rate_limit_and_unavailable_map_do_not_turn_trends_into_news():
    calls = []

    def load(url, limit):
        calls.append(url)
        if '/trending/' not in url:
            raise HTTPError(url, 429, 'Too many requests', None, None)
        return b'[{"player_id":"1","count":7}]', None

    client = SleeperAcquirer(load=load, clock=lambda: NOW)
    capture = client.acquire('NBA')
    assert capture['sources']['map']['outcome'] == 'unavailable'
    assert capture['sources']['map']['reason'] == 'HTTP 429'
    assert capture['sources']['trending']['outcome'] == 'captured'
    assert not capture['items'] and capture['unmapped_ids'] == ['1']
    assert client.acquire('NBA') == capture and len(calls) == 2


def test_durable_daily_changes_cover_non_trending_players_and_preserve_failed_attempt(tmp_path):
    clock = [NOW]
    body = supplied_players()
    calls = []
    failed = [False]

    def load(url, limit):
        calls.append(url)
        if '/trending/' in url:
            return b'[]', None
        if failed[0]:
            raise HTTPError(url, 429, 'Rate limit', None, None)
        return json.dumps(body).encode(), None

    def restarted():
        return SleeperAcquirer(load=load, clock=lambda: clock[0], cache_dir=tmp_path).acquire('NFL')

    first = restarted()
    clock[0] += timedelta(minutes=6)
    assert restarted()['sources']['map']['retrieved_at'] == first['retrieved_at']
    assert sum('/trending/' not in call for call in calls) == 1
    clock[0] = NOW + timedelta(days=1)
    body['1']['injury_status'] = None
    del body['1']['injury_body_part']
    changed = restarted()
    row, = changed['map_changes']
    assert row['previous_observed_at'] == first['retrieved_at'] and row['published_at'] is None
    assert row['changed_map_fields']['injury_status']['current_present'] is True
    assert row['changed_map_fields']['injury_body_part']['current_present'] is False
    assert not changed['items']
    assert len(contest_sleeper_hints(changed, [dict(player='Exact Name', team='JAX', game='JAX@NE',
                                                      contest_id='123-456')])) == 1
    clock[0] += timedelta(days=1)
    failed[0] = True
    retry = restarted()['sources']['map']
    assert retry['latest_attempt']['reason'] == 'HTTP 429'
    assert retry['retrieved_at'] == changed['sources']['map']['retrieved_at']
    assert restarted()['sources']['map'] == retry
    assert sum('/trending/' not in call for call in calls) == 3


@pytest.mark.parametrize('mode', ['malformed', 'timeout', 'oversized', 'too-many-rows'])
def test_individual_endpoint_failure_preserves_other_capture(mode):
    def load(url, limit):
        if '/trending/' not in url:
            return json.dumps(supplied_players()).encode(), None
        if mode == 'timeout':
            raise TimeoutError()
        if mode == 'oversized':
            return b'x' * (limit + 1), None
        return (b'<html>' if mode == 'malformed' else json.dumps([{}] * 26).encode()), None

    capture = SleeperAcquirer(load=load, clock=lambda: NOW).acquire('NFL')
    assert capture['sources']['map']['outcome'] == 'captured'
    assert capture['sources']['trending']['outcome'] == 'unavailable' and capture['items'] == []
