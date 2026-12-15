import pytest
from nfl_snap_pressure_research import crosswalk, calendar, workload_review, pressure_review, workload_pairs


def test_crosswalk_rejects_ambiguous_both_directions():
    raw=b'gsis_id,pfr_id\n00-1,A\n00-2,B\n00-3,B\n00-4,C\n00-4,D\n'
    assert crosswalk(raw)=={'A':'00-1'}


def test_calendar_completed_only_and_byes():
    raw=b'game_id,season,week,game_type,home_team,away_team,home_score,away_score\ng1,2025,1,REG,KC,BUF,20,10\ng2,2025,3,REG,KC,BUF,NA,NA\n'
    games,teams=calendar(raw)
    assert set(games)=={'g1'}
    assert teams[2025,'KC']=={1:('g1','BUF')}


def test_workload_stable_snap_forecasts():
    rows=[dict(year=y,week=5,game=str(i),id=str(i),position='RB',metric=m,
          actual_n=10,actual_yards=40,actual_snaps=50,s4=50,s2=50,prior_n=40,prior_yards=160)
          for y in (2025,2026) for m in ('rushing','receiving') for i in range(110)]
    result=workload_review(rows)
    assert all(x['fit']==0 and x['evaluation']['volume_adjusted']==0 for x in result.values())


def test_workload_excludes_missing_game_not_zero():
    row=dict(year=2025,week=5,game='g5',team='KC',id='p',position='RB',snaps=40)
    sched={(2025,'KC'):{w:(f'g{w}','BUF') for w in range(1,6)}}
    pairs,skip=workload_pairs({('g5','KC','p'):row},sched)
    assert not pairs and skip['missing_or_zero_prior_snap']==1


def test_pressure_partial_team_not_complete():
    stats={('g','KC','a'):dict(position='QB',attempts=10,sacks_suffered=1),
           ('g','KC','b'):dict(position='QB',attempts=2,sacks_suffered=0)}
    row=dict(year=2025,week=1,opp='BUF',pressures=2,den=11,reported=.2)
    result,pairs=pressure_review({('g','KC','a'):row},stats,{(2025,'KC'):{1:('g','BUF')},(2025,'BUF'):{1:('g','KC')}})
    assert result['complete_qb_team_games']==0 and not pairs
