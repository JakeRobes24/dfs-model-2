import pytest
from nfl_pass_rush_coverage import salary_only_candidate,coverage_report

def player(issues=('daily_salary_mismatch',)):
    return dict(player_id='1-1',positions=['RB'],status='unknown',issues=list(issues),daily_row=2,
        salary=6000,daily_salary=6200,projection_fd=8.,offensive_components={'rushing_attempts':10.,'rushing_yards':40.,'rushing_td':.2})

def test_salary_only_not_identity_or_missing_components():
    p=player()
    assert salary_only_candidate(p)
    assert not salary_only_candidate(player(('daily_salary_mismatch','missing_identity')))
    assert not salary_only_candidate(player(()))
    assert not salary_only_candidate(dict(p,offensive_components={}))
    assert not salary_only_candidate(dict(p,status='out'))

def test_full_pool_and_hash_gate(monkeypatch):
    p=player()
    a=dict(contest_sha256='a',daily_sha256='b',players=[p])
    monkeypatch.setattr('nfl_pass_rush_coverage.audit_nfl_daily',lambda *a,**k:globals_a)
    globals_a=a
    r=dict(contest_id='1',single_game=False,hashes={'contest':'a','daily':'b'},
           coverage={'contest_players':1,'predicted':0},player_status={'1-1':'unverified_daily'})
    o=coverage_report(b'',b'',r)
    assert o['salary_only_candidate_ids']==['1-1']
    assert o['daily_issue_groups']=={'daily_salary_mismatch':1}
    with pytest.raises(ValueError):coverage_report(b'',b'',dict(r,player_status={}))
    with pytest.raises(ValueError):coverage_report(b'',b'',dict(r,hashes={'contest':'wrong','daily':'b'}))
