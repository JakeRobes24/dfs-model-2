import pytest
from nfl_roster_evidence import reconcile_roster

CUTOFF = '2026-11-29T18:00:00Z'
P = {'player_id':'137125-1','team':'ATL','game':'ATL@MIN','contest_status':'','roster_status':'DEV'}
E = {'player_id':'137125-1','team':'ATL','game':'ATL@MIN','status':'active','official':True,
     'source':'Official game-day report','record_id':'a','published_at':'2026-11-29T16:30:00Z','observed_at':'2026-11-29T16:40:00Z'}

def result(events, player=P):
    return reconcile_roster([player], events, cutoff_utc=CUTOFF)

def decision(events, player=P):
    return result(events, player)['rows'][0]['decision']

def test_stale_dev_does_not_block_explicit_active():
    assert decision([E]) == 'confirmed_active'

def test_missing_is_not_active_or_inactive():
    assert decision([]) == 'unresolved_requires_game_day_evidence'

def test_late_observation_does_not_certify():
    assert decision([dict(E, observed_at='2026-11-29T19:00:00Z')]) == 'unresolved_requires_game_day_evidence'

def test_wrong_team_or_game_rejected():
    assert result([dict(E, team='MIN')])['rejected'][0]['reason'] == 'identity_mismatch'

def test_contest_out_conflict_needs_review():
    assert decision([E], dict(P, contest_status='O')) == 'contest_out_conflict_review'

def test_equal_time_conflict_needs_review():
    assert decision([E, dict(E, status='inactive', record_id='b')]) == 'conflicting_official_status_review'

def test_newer_inactive_supersedes_active():
    assert decision([E, dict(E, status='inactive', record_id='b', published_at='2026-11-29T17:00:00Z', observed_at='2026-11-29T17:05:00Z')]) == 'confirmed_inactive'

def test_elevation_alone_is_not_game_day_status():
    assert decision([dict(E, status='elevated')]) == 'unresolved_requires_game_day_evidence'

def test_missing_source_or_naive_time_rejected():
    assert len(result([dict(E, source=''), dict(E, observed_at='2026-11-29T17:00:00')])['rejected']) == 2

def test_duplicate_pool_rejected():
    with pytest.raises(ValueError):
        reconcile_roster([P,P], [E], cutoff_utc=CUTOFF)


def test_recent_observation_does_not_rehabilitate_prior_matchup_report():
    stale = dict(E, published_at='2026-11-22T16:30:00Z')
    audit = result([stale])
    assert audit['rejected'][0]['reason'] == 'stale_game_day_status'
    assert audit['rows'][0]['decision'] == 'unresolved_requires_game_day_evidence'
