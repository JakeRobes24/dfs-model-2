import pandas as pd
import pytest

from nba_shot_location_replay import bucket_shots,forecasts


def test_free_throw_excluded_and_same_basket_distance_for_home_or_away():
    rows = pd.DataFrame(dict(type_text=['Layup','Layup','Free Throw - 1 of 2','Heave Jump Shot','Shot'],
                  coordinate_x=[41.,-41.,28.,0.,999.],coordinate_y=[0.,0.,0.,0.,0.],
                  scoring_play=[True,False,True,False,False],score_value=[2,0,1,0,0]))
    result = bucket_shots(rows)
    assert result.zone.tolist()==[0,0,6,-1]
    assert result.made.tolist()==[True,False,False,False]


def test_location_forecast_uses_only_contiguous_prior_dates_and_excludes_focal_player():
    games = list(range(1,6))
    schedule = {1:games,2:games}
    rows = [dict(day=f'2026-11-0{game}',game=game,team=team,player=team,minutes=30,
                 attempts=[150,0,0,0,0,0,0],makes=[75 if team==1 else 45,0,0,0,0,0,0])
            for game in games for team in schedule]
    predictions = {r['player']:r for r in forecasts(rows,schedule)}
    assert predictions[1]['league_rate']==.3
    assert predictions[2]['league_rate']==.5
    assert predictions[1]['forecast_attempts']==150
    changed=[dict(r,makes=[150,0,0,0,0,0,0]) if r['game']==5 else r for r in rows]
    changed={r['player']:r for r in forecasts(changed,schedule)}
    assert changed[1]['location_rate']==pytest.approx(predictions[1]['location_rate'])
    assert all(r['player']!=1 for r in forecasts([r for r in rows if (r['game'],r['team'])!=(3,1)],schedule))
