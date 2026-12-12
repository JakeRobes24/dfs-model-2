from datetime import date,timedelta
import pandas as pd
import pytest
from nba_window_shadow import attach_window_inputs
from nba_adaptive_window_capture import FROZEN_FIELDS,POLICIES,compare_frozen_adaptive_minutes
from slate_replay_capture import capture_pool,build_replay_rows
from nba_shadow_multislate import compare_across_slates

def fixture(day=date(2026,12,1),shift=True,injury=''):
    cap=f'{day}T20:00:00Z'
    tip=f'{day+timedelta(days=1)}T00:00:00Z'
    pool=pd.DataFrame([dict(fanduel_id='137300-1',fanduel_name='Player A',team='BOS',game='BOS@NYK',eligible=True,injury_flag=injury,prelock_status='',prelock_starter='starter',projected_minutes=25,projected_fd_points=25,adjusted_minutes=30,adjusted_fd_points=36)])
    logs=[dict(nba_id='101',player='Player A',team='BOS',game='BOS@NYK',source='https://www.nba.com/game/bos-vs-nyk/box-score',game_date=day-timedelta(days=8-i),minutes=36 if shift and i>=6 else 24,points=20,reboundsTotal=5,assists=4,steals=1,blocks=0,turnovers=2,fieldGoalsAttempted=15,freeThrowsAttempted=4) for i in range(8)]
    frame=attach_window_inputs(pool,logs,day)
    schedule=[dict(awayTeam={'teamTricode':'BOS'},homeTeam={'teamTricode':'NYK'},gameTimeUtc=tip)]
    captured=capture_pool(frame,pd.DataFrame(),schedule,day,cap,('a'*64,'b'*64))
    results=pd.DataFrame([dict(fanduel_id='137300-1',outcome='Played',nba_actual_minutes=34,nba_fd_points=40,nba_source='NBA box',recorded_fd_points=40)])
    return captured,build_replay_rows(captured,results,day)

def test_capture_and_replay_keeps_live_scores_and_exact_shadow():
    p,r=fixture()
    assert p.adjusted_fd_points.iloc[0]==36
    assert p.shadow_adaptive_shift.iloc[0]==1
    assert p.shadow_adaptive_control_minutes.iloc[0]==pytest.approx(29.6)
    assert p.shadow_adaptive_minutes.iloc[0]==pytest.approx(30.4)
    assert p.shadow_adaptive_minutes_fd.iloc[0]==pytest.approx(36.48)
    assert set(FROZEN_FIELDS)<=set(r)
    report=compare_frozen_adaptive_minutes(r)
    assert report['Paired players'].tolist()==[1,1]
    assert report['Shifted paired players'].tolist()==[1,1]
    assert report['Shadow MAE'].tolist()==pytest.approx([4.48,3.52])

def test_unchanged_rotation_is_identical_to_control():
    p,r=fixture(shift=False)
    assert p.shadow_adaptive_shift.iloc[0]==0
    assert p.shadow_adaptive_control_fd.iloc[0]==p.shadow_adaptive_minutes_fd.iloc[0]

def test_tamper_and_uncertain_availability_fail_closed():
    _,r=fixture()
    for bad in [r.assign(shadow_adaptive_minutes_fd=99),r.assign(shadow_adaptive_captured_at='2026-12-01T20:01:00Z'),r.assign(replay_daily_sha256='bad')]:
        assert compare_frozen_adaptive_minutes(bad)['Paired players'].tolist()==[0,0]
    p,r=fixture(injury='Q')
    assert p[list(POLICIES.values())].isna().all().all()
    assert compare_frozen_adaptive_minutes(r)['Paired players'].tolist()==[0,0]

def test_declaration_day_and_multislate_gate():
    p,_=fixture(date(2026,11,29))
    assert not set(FROZEN_FIELDS)&set(p)
    _,r=fixture(date(2026,11,30))
    _,summary=compare_across_slates(r)
    assert summary.loc[summary.Policy.isin(POLICIES),'Period'].tolist()==['Exploratory']*2
    _,r=fixture()
    _,summary=compare_across_slates(r)
    rows=summary.loc[summary.Policy.isin(POLICIES)]
    assert rows.Period.eq('Prospective').all()
    assert rows['Review status'].eq('Insufficient prospective evidence').all()
