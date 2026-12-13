import pytest
import pandas as pd
from test_operator_reviewed_consensus import pool_fixture, approved_minutes, NOW
from slate_research import score_slate
from nba_registered_provider import CAPABILITIES

def extended(player, provider):
    domain,family,_=CAPABILITIES[provider]
    m=approved_minutes(player)
    m.loc[0,'source']='https://'+domain+'/minutes'
    m.loc[0,'reviewed_minutes_basis']='expected_minutes'
    m.loc[0,'reviewed_source_family']=family
    m.loc[0,'reviewed_lineage_evidence']='Synthetic distinct model test fixture'
    m.loc[0,'reviewed_access_evidence']='Synthetic permitted access test fixture'
    m.loc[0,'reviewed_basis_evidence']='Synthetic expected minutes test fixture'
    return m

@pytest.mark.parametrize('provider',[p for p,(_,family,metrics) in CAPABILITIES.items() if 'minutes' in metrics and family not in {'nba-house','rotowire'}])
def test_registered_expected_minutes_pair(provider):
    pool,p,h=pool_fixture();m=extended(p,provider)
    scores,_=score_slate(pool,h,[],[],NOW,manual_minutes=m)
    row=scores.set_index('fanduel_id').loc[p.fanduel_id]
    assert row.adjusted_minutes==35
    assert row.minutes_method=='independent_source_consensus'
    assert row.adjusted_fd_points==pytest.approx(p.projected_fd_points*35/30)

@pytest.mark.parametrize('failure',['wrong_family','wrong_basis','no_lineage','no_access','no_basis','unknown_host','points_only','same_family','conditional','wrong_date','wide_gap'])
def test_extended_guard(failure):
    pool,p,h=pool_fixture();m=extended(p,'MatchWiz')
    if failure=='wrong_family':m.loc[0,'reviewed_source_family']='invented'
    elif failure=='wrong_basis':m.loc[0,'reviewed_minutes_basis']='conditional'
    elif failure=='no_lineage':m.loc[0,'reviewed_lineage_evidence']=''
    elif failure=='no_access':m.loc[0,'reviewed_access_evidence']=''
    elif failure=='no_basis':m.loc[0,'reviewed_basis_evidence']=''
    elif failure=='unknown_host':m.loc[0,'source']='https://fake.example/minutes'
    elif failure=='points_only':m.loc[0,['source','reviewed_source_family']]=['https://dailyfantasyfuel.com/minutes','daily-fantasy-fuel']
    elif failure=='same_family':m.loc[0,['source','reviewed_source_family']]=['https://nbahouse.net/minutes/2026-12-07','nba-house']
    elif failure=='conditional':m['projection_basis']='unconditional';m.loc[0,'projection_basis']='conditional'
    elif failure=='wrong_date':m.loc[0,'slate_date']='2026-12-06'
    elif failure=='wide_gap':m.loc[0,'minutes']=25
    scores,_=score_slate(pool,h,[],[],NOW,manual_minutes=m)
    row=scores.set_index('fanduel_id').loc[p.fanduel_id]
    assert row.adjusted_minutes==30
    assert row.minutes_method=='DAILY_only_unverified'
