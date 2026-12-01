from datetime import date, timedelta
import json

import pandas as pd
import pytest

from nba_participation_capture import (
    POLICY, attach_participation_inputs, compare_participation,
)
from slate_replay_capture import build_replay_rows, capture_pool


def inputs():
    day = date(2026,12,2)
    pool = pd.DataFrame([dict(fanduel_id='123-1',fanduel_name='Example Player',team='BOS',
                              game='BOS@LAL',eligible=True,prelock_status='',prelock_starter=False,
                              adjusted_minutes=30.,adjusted_fd_points=32.,projected_minutes=30.,
                              projected_fd_points=31.)])
    rotations = []
    for rank in range(1,7):
        dnp = rank==1
        player_names = ([f'Other {i}' for i in range(1,9)] if dnp else
                        ['Example Player',*[f'Other {i}' for i in range(1,8)]])
        for i,name in enumerate(player_names,1):
            rotations.append(dict(team='BOS',game='BOS@LAL',game_date=day-timedelta(days=rank),
                source=f'https://www.nba.com/game/bos-vs-lal-00226000{rank:02}/box-score',
                prior_team_game_rank=rank,player=name,minutes=30.,
                nba_id=str(i if not dnp else 10+i),points=20,reboundsTotal=5,
                assists=2,steals=1,blocks=0,turnovers=1,
                teammates_absent=('exampleplayer',) if dnp else ()))
    schedule = [dict(gameTimeUtc='2026-12-03T00:00:00Z',gameStatus=1,
                     awayTeam={'teamTricode':'BOS'},homeTeam={'teamTricode':'LAL'})]
    finals = pd.DataFrame([dict(fanduel_id='123-1',outcome='Did not play',
                                nba_actual_minutes=None,nba_fd_points=None,nba_source='official',
                                recorded_fd_points=0)])
    return day,pool,rotations,schedule,finals


def test_full_pool_capture_and_dnp_grade_are_matched_and_preserved():
    day,pool,rotations,schedule,finals = inputs()
    reviewed = attach_participation_inputs(pool,rotations,day)
    archived = capture_pool(reviewed,pd.DataFrame(),schedule,day,'2026-12-02T22:00:00Z',('a'*64,'b'*64))
    assert archived.shadow_participation_probability.iloc[0] == pytest.approx(.75)
    assert archived.adjusted_fd_points.iloc[0] == 32.
    result = build_replay_rows(archived,finals,day)
    grade = compare_participation(result).set_index('Policy')
    assert grade.loc[POLICY,'Explicit DNP pairs'] == 1
    assert grade.loc[POLICY,'Shadow MAE'] == pytest.approx(23.25)
    assert grade.loc[POLICY,'Reviewed MAE'] == 32.
    assert grade.loc[POLICY+' — played only','Paired players'] == 0
    assert compare_participation(result.assign(shadow_participation_fd=0.)).iloc[0]['Paired players'] == 0


def test_schedule_gap_and_absence_without_explicit_dnp_stay_unresolved():
    day,pool,rotations,_,_ = inputs()
    for changed in ([r for r in rotations if r['prior_team_game_rank']!=4],
                    [dict(r,teammates_absent=()) for r in rotations]):
        assert json.loads(attach_participation_inputs(pool,changed,day).shadow_participation_history.iloc[0]) == []
