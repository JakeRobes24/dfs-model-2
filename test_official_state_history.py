from datetime import timedelta
import pandas as pd
import pytest
from prelock import official_state_history, review_prelock_evidence, official_changes, apply_prelock
from slate_research import DFF, score_slate, historical_context, PROPSIMS
from slate_import import reconcile_exports, contest_player_key
from test_nba_csv_pipeline_integration import synthetic_exports
NOW=pd.Timestamp('2026-12-06T17:48:00-05:00')

def note(pid, stamp, status='out', retrieved=None, **extra):
    return dict(fanduel_id=pid,source='NBA official fixture',independent_group='nba',official=True,status=status,starter='',role='',minutes=None,observed_at=stamp.isoformat(),retrieved_at=retrieved,**extra)

@pytest.mark.parametrize('newstatus,expected',[('out',1),('available',2),('questionable',2)])
def test_aged_state_not_new_event(newstatus,expected):
    pool,_,_=reconcile_exports(*synthetic_exports()); pid=pool.fanduel_id.iloc[0]
    n=pd.DataFrame([note(pid,NOW-timedelta(hours=6,minutes=3)),note(pid,NOW-timedelta(hours=5,minutes=48),newstatus)])
    audit=review_prelock_evidence(pool,n,NOW); assert audit.review.tolist()==['Stale','Reviewed']
    state=official_state_history(audit,NOW); ev=official_changes(state); assert len(ev)==expected
    assert ev.transition.sum()==expected-1

@pytest.mark.parametrize('reason',['future_retrieval','bad_retrieval','unknown_id','missing_source','future_publication'])
def test_invalid_stale_state_not_used(reason):
    pool,_,_=reconcile_exports(*synthetic_exports()); pid=pool.fanduel_id.iloc[0]
    x=note(pid,NOW-timedelta(hours=7))
    if reason=='future_retrieval': x['retrieved_at']=(NOW+timedelta(seconds=1)).isoformat()
    if reason=='bad_retrieval': x['retrieved_at']='bad'
    if reason=='unknown_id': x['fanduel_id']='99999-99999'
    if reason=='missing_source': x['source']=''
    if reason=='future_publication': x['observed_at']=(NOW+timedelta(seconds=1)).isoformat()
    assert official_state_history(review_prelock_evidence(pool,pd.DataFrame([x]),NOW),NOW).empty

def test_stale_out_does_not_set_current_availability():
    pool,_,_=reconcile_exports(*synthetic_exports()); pid=pool.fanduel_id.iloc[0]; h=historical_context(pool,pd.DataFrame(),[],NOW.date())
    scored,_=score_slate(pool,h,[note(pid,NOW-timedelta(hours=7))],[],NOW)
    r=scored.set_index('fanduel_id').loc[pid]; assert r.eligible and r.prelock_status==''


def test_first_official_clearance_invalidates_earlier_estimates_for_the_affected_team():
    pool, _, _ = reconcile_exports(*synthetic_exports())
    cleared, teammate = pool.loc[pool.team.eq(pool.team.iloc[0])].iloc[:2].itertuples()
    opponent = next(pool.loc[pool.game.eq(cleared.game) & pool.team.ne(cleared.team)].itertuples())
    pool.loc[pool.fanduel_id.eq(cleared.fanduel_id), 'injury_flag'] = 'Q'
    history = historical_context(pool, pd.DataFrame(), [], NOW.date())
    forecasts = [
        dict(fanduel_id=row.fanduel_id, source=source, projection_basis='unconditional',
             points=row.projected_fd_points + 2, published_at=(NOW - timedelta(minutes=20)).isoformat())
        for row in (teammate, opponent) for source in (DFF, PROPSIMS)
    ]
    before, _ = score_slate(pool, history, [], forecasts, NOW)
    after, _ = score_slate(pool, history, [note(cleared.fanduel_id, NOW - timedelta(minutes=5), 'available')],
                           forecasts, NOW)
    assert before.projection_source_count.loc[before.fanduel_id.isin({teammate.fanduel_id, opponent.fanduel_id})].eq(2).all()
    reviewed = after.set_index('fanduel_id')
    assert reviewed.at[cleared.fanduel_id, 'prelock_status'] == 'available'
    assert reviewed.at[teammate.fanduel_id, 'projection_source_count'] == 0
    assert reviewed.at[opponent.fanduel_id, 'projection_source_count'] == 2

def test_contest_alias_scope():
    assert contest_player_key('Trey Murphy','137688-157847')=='treymurphyiii'
    assert contest_player_key('Trey Murphy','99999-157847')=='treymurphy'
    assert contest_player_key('Darius Acuff','137658-248954')=='dariusacuffjr'
    assert contest_player_key('Darius Acuff','99999-248954')=='dariusacuff'
