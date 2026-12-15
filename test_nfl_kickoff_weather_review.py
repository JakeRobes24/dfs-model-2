import pytest
from nfl_kickoff_weather_review import review_kickoff_weather


def fixture():
    audit = dict(contest_id='1', contest_sha256='a', daily_sha256='b',
                 players=[{'game': 'NO@CIN'}, {'game': 'SEA@SF'}])
    row = dict(game='NO@CIN', kickoff='2026-11-29T18:00:00Z',
               forecast_asof='2026-11-28T23:00:00Z', observed_at='2026-11-29T05:00:00Z',
               scope='kickoff', exposure='provider_reported_outdoor',
               source='Example', source_family='NWS', source_url='https://example.com',
               venue='Paycor Stadium', sustained_wind_mph=10, gust_mph=28,
               precipitation_probability_pct=90, temperature_f=52)
    packet = {k: audit[k] for k in ('contest_id', 'contest_sha256', 'daily_sha256')}
    packet.update(slate_date='2026-11-29', rows=[row])
    return audit, packet


def run(audit, packet):
    return review_kickoff_weather(audit, packet, slate_date='2026-11-29',
                                 cutoff_utc='2026-11-29T17:00:00Z')


def test_full_game_coverage_and_flags():
    a, p = fixture()
    result = run(a, p)
    assert result['games'][0]['flags'] == ['precipitation review', 'wind review']
    assert result['games'][1]['reference_count'] == 0
    assert not result['certified']


@pytest.mark.parametrize('field,value', [('scope','game_maximum'), ('exposure','roof_unknown'),
    ('gust_mph',float('nan')), ('precipitation_probability_pct',101),
    ('observed_at','2026-11-29T18:30:00Z'), ('forecast_asof','2026-11-27T23:00:00Z'),
    ('game','CIN@NO'), ('kickoff','2026-11-30T18:00:00Z')])
def test_reject_invalid_row(field, value):
    a, p = fixture()
    p['rows'][0][field] = value
    result = run(a, p)
    assert result['games'][0]['reference_count'] == 0
    assert result['rejected']


def test_family_conflict_and_reobservation():
    a, p = fixture()
    p['rows'].append(dict(p['rows'][0], source='Another label'))
    assert run(a, p)['games'][0]['reference_count'] == 1
    p['rows'][1]['gust_mph'] = 35
    assert run(a, p)['games'][0]['reference_count'] == 0


def test_wrong_scope():
    a, p = fixture()
    p['daily_sha256'] = 'wrong'
    with pytest.raises(ValueError):
        run(a, p)
