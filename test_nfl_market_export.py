from copy import deepcopy
import pytest
from nfl_market_export import import_player_markets
from test_nfl_player_market_review import fixture,DAY,CUTOFF

OBS='2026-12-01T22:45:00Z'

def inputs():
    a,_,_=fixture()
    a['players'][0]['offensive_components']={'receiving_yards':65}
    e=dict(sport_key='americanfootball_nfl',away_team='Buffalo Bills',home_team='Kansas City Chiefs',
           commence_time='2026-12-02T01:00:00Z',
           bookmakers=[dict(key='A',markets=[dict(key='player_reception_yds',last_update='2026-12-01T22:30:00Z',
           outcomes=[dict(description='Receiver',name=side,point=59.5,price=1.9) for side in ('Over','Under')])])])
    return a,e

def review(a,events):
    return import_player_markets(a,events,slate_date=DAY,cutoff_utc=CUTOFF,observed_at=OBS)

def test_market_export_matches_daily_component():
    a,e=inputs()
    result=review(a,[e])
    assert result['coverage']['players_with_quotes']==1
    row=result['players'][0]['summaries'][0]
    assert row['daily_component']==65 and row['daily_minus_line']==5.5
    assert row['median_fair_over_conditional']==.5

def test_mismatched_daily_salary_withholds_component():
    a,e=inputs()
    a['players'][0]['issues']=['daily_salary_mismatch']
    assert review(a,[e])['players'][0]['summaries'][0]['daily_component'] is None

def test_duplicate_event_not_counted():
    a,e=inputs()
    assert review(a,[e,deepcopy(e)])['coverage']['players_with_quotes']==0

def test_duplicate_name_and_missing_pair_not_counted():
    a,e=inputs()
    a['players'][1]['player']='Receiver'
    assert review(a,[e])['coverage']['players_with_quotes']==0
    a,e=inputs()
    e['bookmakers'][0]['markets'][0]['outcomes'].pop()
    assert review(a,[e])['coverage']['players_with_quotes']==0

def test_conflicting_current_lines_quarantined():
    a,e=inputs()
    m=e['bookmakers'][0]['markets'][0]
    alternate=deepcopy(m)
    for r in alternate['outcomes']:
        r['point']=60.5
    e['bookmakers'][0]['markets'].append(alternate)
    assert review(a,[e])['coverage']['players_with_quotes']==0

@pytest.mark.parametrize('field,value',[('sport_key','basketball_nba'),
    ('commence_time','2026-12-01T22:00:00Z'),('home_team','New York Jets')])
def test_wrong_event_rejected(field,value):
    a,e=inputs()
    e[field]=value
    assert review(a,[e])['coverage']['players_with_quotes']==0

def test_export_requires_pregame_observation():
    a,e=inputs()
    with pytest.raises(ValueError,match='after decision cutoff'):
        import_player_markets(a,[e],slate_date=DAY,cutoff_utc=CUTOFF,
                              observed_at='2026-12-01T23:30:00Z')
