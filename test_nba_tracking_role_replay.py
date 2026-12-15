import pandas as pd

from nba_tracking_role_replay import make_forecasts


def test_shot_and_rim_role_replay_excludes_target_from_forecast_and_requires_complete_window():
    calendar = [(f'2026-11-{i:02}',str(i),'NYK','BOS') for i in range(1,6)]
    fields = dict(team='NYK',minutes=35,blocks=2,defended_rim_attempts=5,shots=20,
                  field_goals=10,contested_shots=10,contested_makes=4,uncontested_makes=6)
    data = pd.DataFrame([dict(fields,date=d,game_id=g,nba_id=pid)
                         for d,g,_,_ in calendar for pid in ('1','2','3')])
    initial = make_forecasts(data,calendar)
    mask = data.date.eq('2026-11-05')
    data.loc[mask,['blocks','defended_rim_attempts','field_goals','contested_shots']] = [0,0,3,5]
    later = make_forecasts(data,calendar)
    for channel in ('blocks','field_goals'):
        assert len(initial[channel])==len(later[channel])==3
        for a,b in zip(initial[channel],later[channel]):
            assert a['actual']!=b['actual']
            assert {k:v for k,v in a.items() if k!='actual'}=={k:v for k,v in b.items() if k!='actual'}
    assert not make_forecasts(data.loc[data.game_id.ne('3')],calendar)
