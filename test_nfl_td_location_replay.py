import pytest

from nfl_td_location_replay import forecast, join


def test_reconciles_weekly_tds_and_excludes_kneels_from_field_position():
    key=('game','CAR','00-1')
    stats={key:dict(year=2026,week=5,position='QB',carries=4,targets=0,attempts=20)}
    exact={key:dict(carries=4,kneels=1,loc_carries_inside5=1,loc_carries_outside20=2,
                    td_carries_inside5=1)}
    td={(*key,'carries'):1}
    result, excluded = join(exact,stats,td)
    assert not excluded and result[0]['volume']==[1,0,2] and result[0]['events']==[1,0,0]
    assert not join(exact,stats,{(*key,'carries'):0})[0]


def test_field_position_forecast_preserves_total_volume_when_rates_equal():
    row=dict(counts=[0,6,10],events=[0,3,5],peer_n=[30,40,50],peer_td=[15,20,25])
    for mix in (0,4,10,20,40):
        assert forecast(row,20,field_position=True,mix_weight=mix)==pytest.approx(2)
