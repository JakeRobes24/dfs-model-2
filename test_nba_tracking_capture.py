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
