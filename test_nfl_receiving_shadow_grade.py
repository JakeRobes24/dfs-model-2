import hashlib,json
import pytest
from nfl_receiving_shadow_grade import grade_receiving,aggregate_grades
from test_nfl_receiving_shadow_capture import archive,CONTEST,DAILY,IDENTITY,POLICY
from nfl_receiving_shadow_capture import build_receiving_shadow

def receipt(archive):
    r=build_receiving_shadow(archive,CONTEST,DAILY,IDENTITY,POLICY,contest_id='137125',season=2026,week=12,captured_at='2026-11-29T17:50:00Z')
    r['hashes']['history']={'player_2026':'a'*64}
    return r

def actual():
    return dict(id='137125-1',gsis_id='00-0031234',team='DAL',game='DAL@NYG',identity_verified=True,final=True,source='official box score',observed_at='2026-11-29T22:00:00Z',participation='played',offense_snaps=50,targets=6,receptions=4,receiving_yards=60,receiving_tds=1)

def grade(r,actuals,evidence=None):
    return grade_receiving(json.dumps(r).encode(),CONTEST,DAILY,actuals,evidence=evidence)

def test_exact_receipt_common_support(archive):
    g=grade(receipt(archive),[actual()])
    assert g['scope']=='recovered' and g['certified'] is False
    assert g['contest_players']==2 and g['frozen_supported']==1
    assert g['metrics']['daily']['subtotal_mae']==pytest.approx(3.6)
    assert g['metrics']['shared_targets']['mae']==0
    assert g['outcome_coverage']=={'paired':1}
    assert aggregate_grades([g])[0]['review_status']=='exploratory_only'

def test_missing_and_nonparticipation_not_imputed(archive):
    r=receipt(archive)
    assert grade(r,[])['outcome_coverage']=={'unreported':1}
    g=grade(r,[dict(actual(),participation='did_not_play',offense_snaps=0)])
    assert g['outcome_coverage']=={'verified_dnp':1}
    assert not g['metrics']
    assert grade(r,[dict(actual(),receiving_tds=None)])['outcome_coverage']=={'missing_or_invalid_components':1}

def test_hash_and_identity_and_arithmetic_fail_closed(archive):
    r=receipt(archive)
    with pytest.raises(ValueError,match='hash mismatch'):
        grade_receiving(json.dumps(r).encode(),CONTEST,DAILY+'\n',[actual()])
    with pytest.raises(ValueError,match='identity'):
        grade(r,[dict(actual(),gsis_id='00-0035555')])
    r['projections'][0]['forecasts']['coherent']['receiving_fd']+=1
    with pytest.raises(ValueError,match='arithmetic'):
        grade(r,[actual()])

def test_receipt_evidence_must_precede_kickoff(archive):
    r=receipt(archive)
    e=dict(receipt_sha256=hashlib.sha256(json.dumps(r).encode()).hexdigest(),observed_at='2026-11-29T17:55:00Z',source='archive',record_id='r1',provenance_verified=True)
    assert grade(r,[actual()],e)['scope']=='predeclaration'
    with pytest.raises(ValueError,match='late'):
        grade(r,[actual()],dict(e,observed_at='2026-11-29T18:01:00Z'))

def test_aggregation_no_duplicate_week_or_automatic_promotion(archive):
    g=grade(receipt(archive),[actual()])
    with pytest.raises(ValueError,match='one capture'):
        aggregate_grades([g,g])
    result=aggregate_grades([dict(g,scope='timed')])[0]
    assert result['review_status']=='insufficient_prospective_evidence'


def test_incoherent_component_forecast_is_retained_and_flagged(archive):
    r=receipt(archive)
    v=r['projections'][0]['forecasts']['history_direct']
    v['receptions']=7
    v['receiving_fd']=.5*v['receptions']+.1*v['receiving_yards']+6*v['receiving_tds']
    g=grade(r,[actual()])
    assert g['incoherent_forecasts']['history_direct']==1
    assert g['metrics']['history_direct']['n']==1


def test_full_score_sensitivity_is_optional_and_preserves_receiving_grade(archive):
    from nfl_boxscore_reconciliation import FIELDS

    r = receipt(archive)
    box = dict.fromkeys(FIELDS, 0)
    box.update(receptions=4, rec_yards=60, rec_td=1, rush_yards=101)
    full = dict(box_stats=box, box_source='Official final scoring box', operator_points=27.1,
                operator_source='Verified FanDuel final', operator_verified=True)
    baseline = grade(r, [actual()])
    reported = grade(r, [dict(actual(), full_scoring=full)])
    assert reported['metrics'] == baseline['metrics']
    pair = reported['pairs'][0]
    assert pair['actual']['full_fd'] == 27.1
    assert reported['full_fd_sensitivity']['outcome_coverage'] == {'operator_observed': 1}
    effect = reported['full_fd_sensitivity']['metrics']['td_calibrated']
    delta = (pair['forecasts']['td_calibrated']['receiving_fd']
             - pair['forecasts']['daily']['receiving_fd'])
    assert effect['baseline_mae'] == pytest.approx(abs(pair['daily_fd'] - 27.1))
    assert effect['adjusted_mae'] == pytest.approx(abs(pair['daily_fd'] + delta - 27.1))
    assert effect['games'] == 1
    assert effect['leave_one_game_out'] == {}
    for conflict in (dict(full, operator_points=44.), dict(full, box_stats=dict(box, receptions=5))):
        graded = grade(r, [dict(actual(), full_scoring=conflict)])
        assert graded['metrics'] == baseline['metrics']
        assert graded['full_fd_sensitivity']['outcome_coverage'] == {'conflict': 1}
        assert graded['full_fd_sensitivity']['metrics']['td_calibrated']['n'] == 0
    operator_only = {k:v for k,v in full.items() if k.startswith('operator_')}
    assert grade(r, [dict(actual(), full_scoring=operator_only)])['pairs'][0]['actual']['full_fd'] == 27.1
    assert grade(r, [dict(actual(), full_scoring=dict(
        operator_only, operator_verified=False))])['pairs'][0]['actual']['full_fd'] is None
