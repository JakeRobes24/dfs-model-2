"""Controlled Game Day Weather boards and hashed schedule snapshots."""
from base64 import b64encode
from hashlib import sha256
import json

import pytest

from nfl_late_swap import ESPN_SCHEDULE
from nfl_weather import game_day_weather_review

SLATE = '2026-12-21'
KICKOFF = '2026-12-22T01:15:00Z'
OBSERVED = '2026-12-21T19:05:00Z'
CUTOFF = '2026-12-21T19:06:00Z'


@pytest.fixture
def inputs():
    venue = dict(id='3622', fullName='Arrowhead Stadium',
                 address=dict(city='Kansas City', state='MO', country='USA'), indoor=False)
    schedule = dict(date=KICKOFF, status={'type': {'state': 'pre'}}, venue=venue,
                    competitors=[dict(homeAway=side, team={'abbreviation': abbreviation})
                                 for side, abbreviation in [('away', 'NE'), ('home', 'KC')]])
    key = '2026-w15-ne-kc'
    weather = dict(away='NE', home='KC', gameId=key, kickoffTbd=False, kickoffUtc=KICKOFF,
                   asOf='2026-12-21T19:00:00Z', url='https://gamedayweather.app/game/' + key,
                   stadium=dict(id='kc', name='GEHA Field at Arrowhead Stadium', city='Kansas City',
                                tz='America/Chicago', country='United States'),
                   roof=dict(type='outdoor', state='open'), hourlySource='nws',
                   hours=[dict(timeUtc=KICKOFF, tempF=54, windMph=10, gustMph=15, popPct=4)])
    board = dict(schemaVersion='1.0', stale=False, asOf=weather['asOf'],
                 generatedAt='2026-12-21T19:01:00Z', games=[weather])
    return board, schedule


def review(board, schedule):
    original = json.dumps({'events': [dict(date=schedule['date'], competitions=[schedule])]}).encode()
    capture = dict(source=ESPN_SCHEDULE.format(date=SLATE.replace('-', '')), observed_at=OBSERVED,
                   sha256=sha256(original).hexdigest(), payload_b64=b64encode(original).decode())
    audit = dict(contest_id='138288', contest_sha256='a' * 64, daily_sha256='b' * 64, players=[{'game':'NE@KC'}])
    return game_day_weather_review(audit,json.dumps(board).encode(),capture,slate_date=SLATE,
                                   observed_at=OBSERVED,cutoff_utc=CUTOFF)


def test_fresh_arrowhead_alias_is_an_advisory(inputs):
    result = review(*inputs)
    row, = result['games']
    assert row['status'] == 'verified advisory'
    assert row['venue_identity']['schedule_venue_id'] == '3622'
    assert row['venue_identity']['provider_venue_id'] == 'kc'
    assert row['hours'][0]['windMph'] == 10
    assert result['advisory_only'] and not result['scoring_use'] and not result['training_allowed']


@pytest.mark.parametrize(('case', 'reason'), [
    ('stale', 'Forecast stale'),
    ('overdue', 'Forecast stale'),
    ('stadium', 'Provider stadium differs'),
    ('city', 'Provider stadium differs'),
    ('schedule_city', 'Provider stadium differs'),
    ('schedule_id', 'Provider stadium differs'),
    ('game', 'Missing or ambiguous exact ordered game'),
    ('kickoff', 'Provider kickoff differs'),
    ('roof', 'Provider roof and schedule exposure disagree'),
    ('future', 'Game forecast postdates its board'),
])
def test_alias_keeps_independent_weather_holds(inputs, case, reason):
    board, schedule = inputs
    row, = board['games']
    if case == 'stale':
        board['stale'] = True
    elif case == 'overdue':
        board['nextUpdate'] = {'at': CUTOFF}
    elif case == 'stadium':
        row['stadium']['id'] = 'buf'
    elif case == 'city':
        row['stadium']['city'] = 'Kansas City, KS'
    elif case == 'schedule_city':
        schedule['venue']['address']['city'] = 'St. Louis'
    elif case == 'schedule_id':
        schedule['venue']['id'] = '11938'
    elif case == 'game':
        row['away'] = 'BUF'
    elif case == 'kickoff':
        row['kickoffUtc'] = '2026-12-22T01:30:00Z'
    elif case == 'roof':
        row['roof'] = dict(type='fixed', state='closed')
    else:
        row['asOf'] = '2026-12-21T19:07:00Z'
    result, = review(board,schedule)['games']
    assert result['status'] == 'held' and not result['hours']
    assert reason in result['reason']
    if case in {'stale','overdue','roof','future'}:
        assert result['venue_identity']['match'] == 'reviewed_alias'
