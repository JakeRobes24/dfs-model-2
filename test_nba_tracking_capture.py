from datetime import date

import pytest

from nba_tracking_capture import merge_daily_passing


def test_one_date_and_exact_team_count_required_for_potential_assists():
    day=date(2026,11,30)
    players=[dict(nba_id='1',team_id=10,assists=4),
             dict(nba_id='2',team_id=10,assists=1),
             dict(nba_id='3',team_id=10,assists=3)]
    params=dict(DateFrom='11/30/2026',DateTo='11/30/2026',PtMeasureType='Passing',PerMode='Totals')
    data=dict(parameters=params,resultSets=[dict(headers=['PLAYER_ID','TEAM_ID','GP','AST','POTENTIAL_AST'],
                rowSet=[[1,10,1,4,9],[2,12,1,1,6],[3,10,1,2,9]])])
    merge_daily_passing(players,data,day)
    assert [r.get('potential') for r in players]==[9,None,None]
    with pytest.raises(ValueError,match='exact one-date'):
        merge_daily_passing(players,dict(data,parameters=dict(params,DateTo='12/01/2026')),day)


def final_box():
    def team(code, team_id):
        stats = dict(minutes='PT48M00.00S',assists=4,reboundsTotal=5,blocks=1,steals=1,
                     fieldGoalsMade=6,fieldGoalsAttempted=10,points=16)
        return dict(teamTricode=code,teamId=team_id,score=80,
                    players=[dict(personId=team_id*10+i,firstName='First',familyName=str(i),
                                  statistics=dict(stats))
                             for i in range(5)])
    return dict(gameId='0022600001',gameStatus=3,awayTeam=team('BOS',10),homeTeam=team('LAL',20))


def test_public_counts_enable_hustle_when_tracking_is_down(tmp_path, monkeypatch):
    from nba_tracking_capture import fetch_game

    game = ('2026-11-30','0022600001','BOS','LAL')
    attempts = []

    def fetch(url):
        attempts.append(url)
        if 'cdn.nba.com' in url:
            return b'{}',{'game':final_box()}
        if 'hustle' in url:
            return b'{}',{'resultSets':[{'headers':['GAME_ID','TEAM_ID','PLAYER_ID','DEFLECTIONS',
                                                    'CONTESTED_SHOTS_2PT'],
                                         'rowSet':[[game[1],10,100,3,6]]}]}
        raise TimeoutError('tracking unavailable')

    monkeypatch.setattr('nba_tracking_capture.fetch_json',fetch)
    _, receipt, rows = fetch_game(game,tmp_path)
    assert receipt['counting_source'] == 'liveData'
    assert receipt['tracking']['status'] == 'unavailable'
    assert len(rows)==10 and rows[0]['minutes']==48 and rows[0]['deflections']==3
    assert not any('traditional' in url for url in attempts)


def test_counting_box_rejects_wrong_game_and_conflicting_final_points():
    from nba_tracking_capture import counting_rows
    game = ('2026-11-30','0022600001','BOS','LAL')
    data = final_box()
    with pytest.raises(ValueError,match='game does not match'):
        counting_rows(game,dict(data,gameId='0022600002'))
    data['awayTeam']['score'] = 79
    with pytest.raises(ValueError,match='point total'):
        counting_rows(game,data)
