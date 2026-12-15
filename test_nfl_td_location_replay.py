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


def test_held_out_tail_counts_multiple_tds_without_refitting():
    from nfl_td_location_replay import evaluate
    base=dict(channel='carries',position='RB',counts=[2,4,6],events=[0,0,1],
              peer_n=[50,80,100],peer_td=[20,10,5],week=7)
    train=[dict(base,year=2025,id=str(i),actual=i%2) for i in range(50)]
    test=[dict(base,year=2026,id=str(i),actual=2 if i==0 else 0) for i in range(50)]
    result=evaluate(train+test)['carries']
    assert result['holdout']['overall_rate']['multi_td_events']==1
    no_tail=evaluate(train+[dict(r,actual=0) for r in test])['carries']
    assert no_tail['weights']==result['weights']
    assert no_tail['holdout']['overall_rate']['multi_td_events']==0
    assert no_tail['holdout']['overall_rate']['multi_td_mean_probability']==result['holdout']['overall_rate']['multi_td_mean_probability']
