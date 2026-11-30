import pandas as pd
import pytest
from capture_candidate_audit import validate_nba_capture_candidates
from lock_receipt_audit import SLOTS


def inputs():
    slots = SLOTS['NBA']
    pool = pd.DataFrame(dict(fanduel_id=[f'137337-{i+1}' for i in range(9)],
                             salary=[6000]*9, adjusted_fd_points=[20.123]*9,
                             eligible=[True]*9, roster_eligibility=list(slots),
                             team=['ATL']*3+['BOS']*3+['NYK']*3))
    entries = pool[['fanduel_id','salary']].assign(lineup=1,slot=list(slots),adjusted_fd_points=20.12)
    return pool, entries


def test_capture_valid_rounded_rows():
    p,e = inputs()
    r = validate_nba_capture_candidates(p,e)
    assert r['lineups'][0]['salary'] == '54000'
    assert not r['certified']


def test_capture_offsetting_stale_projections_rejected():
    p,e = inputs()
    e.loc[0,'adjusted_fd_points'] += 1
    e.loc[1,'adjusted_fd_points'] -= 1
    with pytest.raises(ValueError,match='projection'):
        validate_nba_capture_candidates(p,e)


def test_capture_wrong_salary_rejected():
    p,e = inputs()
    e.loc[0,'salary'] += 1
    with pytest.raises(ValueError,match='salary'):
        validate_nba_capture_candidates(p,e)


def test_capture_ineligible_rejected():
    p,e = inputs()
    p.loc[0,'eligible'] = False
    with pytest.raises(ValueError,match='ineligible'):
        validate_nba_capture_candidates(p,e)


def test_capture_missing_slot_rejected():
    p,e = inputs()
    with pytest.raises(ValueError,match='slots'):
        validate_nba_capture_candidates(p,e.iloc[:-1])


def test_capture_missing_selected_forecast_rejected():
    p,e = inputs()
    p.loc[0,'adjusted_fd_points'] = float('nan')
    with pytest.raises(ValueError,match='Nonfinite'):
        validate_nba_capture_candidates(p,e)
