from nba_adaptive_rate_shadow import build_rows, forecast, evaluate
import pytest

def sample():
    return [dict(game_date=f'2026-11-{i:02}',nba_id='123',team='ABC',game='ABC@XYZ',source='https://www.nba.com/game/abc-xyz/box-score',minutes=20 if i<5 else 32,points=10,reboundsTotal=4,assists=3,steals=1,blocks=0,turnovers=2) for i in range(1,9)]

def test_target_outcome_not_used():
    a=sample();rows,_=build_rows(a);r=rows[0];p=forecast(r,'adaptive_minutes',4,.5)
    a[6]['minutes']=10;a[6]['points']=90
    r2=build_rows(a)[0][0]
    assert forecast(r2,'adaptive_minutes',4,.5)==p
    assert r2['actual_fd']!=r['actual_fd']
    assert max(r['history_dates'])<r['date']

def test_duplicate_and_missing_window_rejected():
    a=sample();a.append(dict(a[2]));rows,excluded=build_rows(a);assert not rows
    assert excluded['incomplete_or_duplicate_window']>0
    a=sample();a[2]['assists']=None;assert not build_rows(a)[0]

def test_adaptation_isolated():
    r=build_rows(sample())[0][0]
    m,rate=forecast(r,'adaptive_minutes',4,.5)
    assert rate==r['r6'];assert m>r['m6']
    assert forecast(r,'adaptive_rate',4,.5)[0]==r['m6']

def test_insufficient_training_abstains():
    with pytest.raises(ValueError,match='Insufficient'):evaluate(build_rows(sample())[0])
