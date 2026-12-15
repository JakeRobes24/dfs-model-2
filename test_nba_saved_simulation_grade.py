from datetime import date
import json
import pandas as pd
import pytest
from slate_execution import new_execution,record
from nba_simulation_evidence import simulation_evidence,TRAINING_FIELDS
from nba_saved_simulation_grade import grade_saved_simulation
from test_nba_simulation_evidence import fixture

DAY=date(2026,12,1)
STAMP='2026-12-01T17:00:00Z'

def inputs():
    receipt,draws=fixture()
    pool=pd.DataFrame({'fanduel_id':draws.fanduel_ids,'adjusted_minutes':25.,'adjusted_fd_points':30.})
    actual=pool[['fanduel_id']].assign(outcome='Played',nba_source='verified NBA box',
            nba_fd_points=30.,nba_actual_minutes=25.,actual_comparison='Matches')
    files=simulation_evidence(receipt,draws,pd.DataFrame([{k:'original' for k in TRAINING_FIELDS}]))
    run=new_execution('NBA',DAY,'100',b'contest',b'daily',names=['contest.csv','daily.csv'],
                      observed_at=STAMP,model_version='a'*40)
    run=record(run,'simulation','partial',observed_at=STAMP,evidence=files,detail='Original simulation')
    return run,pool,actual

def grade(run,pool,actual):
    return grade_saved_simulation(run,pool,actual,slate=DAY,contest='100')

def test_complete_saved_draw_grade_keeps_actual_ties():
    run,pool,actual=inputs()
    result=grade(run,pool,actual)
    assert result['summary']['complete_played_candidates']==2
    assert result['summary']['non_tied_complete_pairs']==0
    assert result['pairs'][0]['actual_gap']==0
    assert result['pairs'][0]['brier'] is None
    assert result['summary']['best_candidate_actual']==270

def test_nonparticipant_and_conflict_never_imputed():
    run,pool,actual=inputs()
    actual.loc[0,'outcome']='Did not play'
    actual.loc[0,'nba_fd_points']=0
    result=grade(run,pool,actual)
    assert result['summary']['complete_played_candidates']==1
    assert result['lineups'][0]['actual'] is None
    assert not result['pairs']
    assert 'best_candidate_actual' not in result['summary']
    actual.loc[9,'actual_comparison']='Differs'
    assert grade(run,pool,actual)['summary']['complete_played_candidates']==0

def test_changed_reviewed_forecasts_and_draw_bytes_rejected():
    run,pool,actual=inputs()
    changed=pool.copy()
    changed.loc[0,'adjusted_fd_points']=31
    with pytest.raises(ValueError,match='projections differ'):
        grade(run,changed,actual)
    run[1]['nba_simulation_draws.npz']+=b'changed'
    with pytest.raises(ValueError,match='fingerprints'):
        grade(run,pool,actual)

def test_scope_and_duplicate_outcomes_fail_closed():
    run,pool,actual=inputs()
    with pytest.raises(ValueError,match='date'):
        grade_saved_simulation(run,pool,actual,slate=DAY,contest='101')
    with pytest.raises(ValueError,match='unique official'):
        grade(run,pool,pd.concat([actual,actual.iloc[:1]]))

def test_report_is_serializable_without_nonfinite_values():
    run,pool,actual=inputs()
    json.dumps(grade(run,pool,actual),allow_nan=False)
