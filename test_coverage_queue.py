import pandas as pd
import pytest
from coverage_queue import coverage_queue, coverage_summary

def pool():
    return pd.DataFrame([dict(fanduel_id=str(i),fanduel_name=f'P{i}',team='A',game='A@B',salary=s,eligible=e,adjusted_fd_points=p,projection_source_count=c,blend_status='unchanged') for i,(s,e,p,c) in enumerate([(3500,True,10,0),(6000,True,20,2),(5000,True,None,1),(3500,False,0,0),(4000,True,12,None),(3500,True,15,1.5)])])

def test_complete_pool_and_gap_counts():
    q=coverage_queue(pool()); s=coverage_summary(q)
    assert s['contest_rows']==6 and s['eligible_rows']==5
    assert s['eligible_missing_usable_forecast']==1 and s['eligible_independent_gap_or_unknown']==4
    assert s['eligible_under_5000_independent_gap_or_unknown']==3
    assert s['eligible_two_or_more_families']==1

def test_does_not_modify_input():
    p=pool(); before=p.copy(deep=True); coverage_queue(p); pd.testing.assert_frame_equal(p,before)

@pytest.mark.parametrize('bad',[None,''])
def test_missing_identity(bad):
    p=pool(); p.loc[0,'fanduel_id']=bad
    with pytest.raises(ValueError): coverage_queue(p)

def test_duplicate():
    p=pool(); p.loc[0,'fanduel_id']='1'
    with pytest.raises(ValueError): coverage_queue(p)

def test_unknown_eligibility():
    p=pool(); p['eligible']=p.eligible.astype(object); p.loc[0,'eligible']=None
    with pytest.raises(ValueError): coverage_queue(p)

def test_order_independence():
    p=pool(); pd.testing.assert_frame_equal(coverage_queue(p),coverage_queue(p.sample(frac=1,random_state=42)))

def test_invalid_numeric():
    p=pool(); p.loc[0,'adjusted_fd_points']=float('inf'); p.loc[0,'projection_source_count']=-1
    q=coverage_queue(p).set_index('fanduel_id'); assert not q.loc['0','usable_forecast']; assert q.loc['0','coverage_state']=='source_count_unknown'


@pytest.mark.parametrize('wrong_id', ['1', 'outside-contest'])
def test_solver_dispositions_must_match_exact_contest_ids(wrong_id):
    p = pool()
    decisions = p[['fanduel_id']].assign(solver_decision='selectable')
    decisions.loc[0, 'fanduel_id'] = wrong_id
    with pytest.raises(ValueError, match='every original contest ID'):
        coverage_queue(p, solver_pool=decisions)
