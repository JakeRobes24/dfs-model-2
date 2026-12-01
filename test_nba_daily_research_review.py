import pandas as pd
import pytest
from coverage_queue import coverage_queue
from nba_daily_research_review import daily_review

def fixture():
    pool=pd.DataFrame([dict(fanduel_id=p,fanduel_name=p,team='A',game='A@B',salary=5000,
         eligible=e,adjusted_fd_points=fd,projection_source_count=n,blend_status='unchanged')
         for p,e,fd,n in [('a',True,30,2),('b',True,None,0),('c',False,20,2)]])
    coverage=coverage_queue(pool)
    p=pd.DataFrame({'fanduel_id':['a'],'Paired providers':[2]})
    r=pd.DataFrame({'fanduel_id':['a'],'Paired rate families':[2],'Observed FD/min':[1.],
                    'Reviewed FD/min':[1.],'Review magnitude FD':[0.]})
    h=pd.DataFrame({'fanduel_id':['a'],'history_eight_recent_usable':[True],
                    'history_pooled_usable':[False]})
    return coverage,p,r,h,pd.DataFrame(),pd.DataFrame()

def test_daily_review_keeps_all_eligible_and_unknown_gaps():
    args=fixture(); before=args[0].copy(deep=True)
    q,s=daily_review(*args)
    assert q.fanduel_id.tolist()==['b','a']
    assert s['eligible_players']==2 and s['players_needing_review']==1
    assert s['by_reason']['projection_missing']==1
    assert s['by_reason']['paired_rate_gap']==1
    assert q.iloc[0].gap_count==5 and q.iloc[1].gap_count==0
    pd.testing.assert_frame_equal(args[0],before)

def test_news_and_reference_review_not_independent_votes():
    c,p,r,h,_,_=fixture()
    t=pd.DataFrame({'fanduel_id':['a'],'Opportunity review':['Recheck production']})
    d=pd.DataFrame({'fanduel_id':['a'],'review_reason':['Minutes difference']})
    refs=pd.DataFrame({'fanduel_id':['a','a']})
    q,s=daily_review(c,p,r,h,t,d,refs)
    a=q.set_index('fanduel_id').loc['a']
    assert a.reference_flags==2 and a.gap_count==3
    assert a.projection_source_count==2 and a.adjusted_fd_points==30
    assert s['by_reason']['reference_review']==1

@pytest.mark.parametrize('id',['c','outside'])
def test_reject_out_of_scope_evidence(id):
    c,p,r,h,t,d=fixture()
    with pytest.raises(ValueError):
        daily_review(c,p.assign(fanduel_id=id),r,h,t,d)

def test_reject_duplicate_evidence():
    c,p,r,h,t,d=fixture()
    with pytest.raises(ValueError):
        daily_review(c,pd.concat([p,p]),r,h,t,d)

def test_empty_eligible_pool():
    c,p,r,h,t,d=fixture()
    q,s=daily_review(c.assign(eligible=False),*[pd.DataFrame()]*5)
    assert q.empty and s['eligible_players']==0
