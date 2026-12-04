from datetime import date, datetime, timezone

import pandas as pd
from cross_slate_identity import audit
from slate_import import reconcile_exports
from slate_research import historical_context, match_public, score_slate
from test_nba_csv_pipeline_integration import synthetic_exports

def test_matches_and_conflicts():
    a=pd.DataFrame({'fanduel_id':['111-1','111-2'],'name':['A Player','B Player']})
    b=pd.DataFrame({'fanduel_id':['222-1','222-2'],'name':['A Player','C Player']})
    x=audit(a,b)
    assert len(x)==2 and x.name_agrees.sum()==1
    assert x.review_status.tolist()==['candidate_same_player_not_verified','conflicting_name_do_not_merge']

def test_reject_duplicate():
    a=pd.DataFrame({'fanduel_id':['111-1','111-1'],'name':['A','B']})
    try: audit(a,a)
    except ValueError: return
    raise AssertionError('Duplicate IDs accepted')


def test_exact_research_binding_preserves_eligibility_until_current_id_is_verified():
    contest, daily = synthetic_exports()
    pool, _, _ = reconcile_exports(contest, daily)
    player = pool.loc[pool.fanduel_id.eq('99999-1000')].iloc[0]
    day = date(2026, 11, 28)
    now = datetime(2026, 11, 28, 20, tzinfo=timezone.utc)
    injury = dict(player=player.fanduel_name, team=player.team, game=player.game,
                  fanduel_id=player.fanduel_id, slate_date=day.isoformat(),
                  source='NBA fixture', independent_group='nba', observed_at=now.isoformat(),
                  official=True, status='out', starter='', role='', minutes=None)
    bad = [dict(injury, fanduel_id='88888-1000'), dict(injury, slate_date='2026-11-27'),
           dict(injury, game_date='2026-11-27'), dict(injury, team='NYK'),
           dict(injury, team=player.game.split('@')[1]), dict(injury, game='NYK@PHI')]
    assert match_public(pool, bad, slate=day) == []
    history = historical_context(pool, pd.DataFrame(), [], day)
    before, _ = score_slate(pool, history, match_public(pool, bad, slate=day), [], now)
    assert before.set_index('fanduel_id').at[player.fanduel_id, 'eligible']

    legacy = {name: value for name, value in injury.items() if name not in {'fanduel_id', 'slate_date'}}
    matched = match_public(pool, [legacy, injury], slate=day)
    assert [item['fanduel_id'] for item in matched] == [player.fanduel_id] * 2
    after, _ = score_slate(pool, history, matched, [], now)
    assert after.set_index('fanduel_id').at[player.fanduel_id, 'prelock_status'] == 'out'


if __name__=='__main__':
    test_matches_and_conflicts();test_reject_duplicate();print('Cross-slate tests passed')
