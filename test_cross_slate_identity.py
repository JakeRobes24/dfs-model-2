from datetime import date, datetime, timezone

import pandas as pd
import pytest
from cross_slate_identity import audit, contest_identity_review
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


def test_known_nba_alias_works_when_original_contest_uses_the_long_name():
    contest, daily = synthetic_exports()
    contest = contest.replace(b'99999-1000,Fixture Player 0,', b'99999-84676,Wendell Carter Jr.,')
    daily = daily.replace(b'Fixture Player 0,', b'Wendell Carter,')
    rows, _, _ = reconcile_exports(contest, daily)
    row = rows.set_index('fanduel_id').loc['99999-84676']
    assert row.identity_match == 'known_alias' and row.projected_fd_points == 50
    assert match_public(rows, [dict(player='Wendell Carter', team=row.team, game=row.game)])[0]['fanduel_id']=='99999-84676'
    wrong = daily.replace(b'Wendell Carter,ATL,ATL@BOS,', b'Wendell Carter,BOS,ATL@BOS,')
    assert reconcile_exports(contest, wrong)[0].iloc[0].identity_match == 'unmatched'


def test_registered_4for4_family_passes_nfl_identity_provenance():
    day = date(2026, 12, 6)
    pool = [dict(fanduel_id='137393-88297', player='Chig Okonkwo', team='WAS', game='WAS@TEN', positions=['TE'])]
    row = dict(player='Chigoziem Okonkwo', team='WSH', game='WSH@TEN', source_family='4for4',
               source='https://www.4for4.com/fantasy-football-projections/fanduel', provider_player_id='1234',
               raw_sha256='1'*64, retrieved_at='2026-12-06T14:30:00Z', slate_date=day.isoformat())
    result, = contest_identity_review('NFL', pool, [row], slate=day, cutoff='2026-12-06T15:00:00Z')
    assert result['identity_review'] == 'matched_exact_identity'
    assert result['matched_contest_id'] == '137393-88297'


def test_nfl_team_defense_nickname_binds_to_the_same_team_and_game():
    slate = date(2026, 12, 14)
    pool = [dict(fanduel_id='137960-12554', player='Jacksonville Jaguars', team='JAC', game='PIT@JAC',
                 positions=['DEF'])]
    original = dict(player='Jaguars', team='JAX', game='PIT@JAX', source_family='daily-fantasy-fuel',
                    source='https://www.dailyfantasyfuel.com/nfl/showdown-single-game-projections/fanduel',
                    provider_player_id='16D', raw_sha256='1'*64, retrieved_at='2026-12-15T00:12:52Z',
                    slate_date=slate.isoformat())
    checked = contest_identity_review('NFL', pool, [original, dict(original, team='PIT'),
        dict(original, game='JAX@PIT'), dict(original, player='Steelers')],
        slate=slate, cutoff='2026-12-15T00:15:00Z')
    assert checked[0]['matched_contest_id'] == '137960-12554'
    assert [row['identity_review'] for row in checked[1:]] == ['unmatched_name_team_game'] * 3


@pytest.mark.parametrize('sport,team,game,name,player_id', [
    ('NBA', 'NOP', 'NOP@MEM', 'Trey Murphy', '137688-157847'),
    ('NFL', 'NE', 'MIN@NE', 'Official Player', '137700-17'),
])
def test_dated_provider_identity_keeps_scope_and_rejects_conflicts(sport, team, game, name, player_id):
    slate = date(2026, 12, 10)
    cutoff = '2026-12-10T23:00:00Z'
    other_id = player_id.split('-')[0] + '-170'
    pool = [dict(fanduel_id=player_id, player=name, team=team, game=game),
            dict(fanduel_id=other_id, player='Other Person', team=team, game=game)]
    row = dict(provider_player_id='00-0000001', source_family='verified_league',
               source='Official optical archive', raw_sha256='a' * 64,
               slate_date=slate.isoformat(), retrieved_at='2026-12-10T22:00:00Z',
               player=name + (' III' if sport == 'NBA' else ''), team=team, game=game)
    observations = [row, dict(row, provider_player_id='other'),
                    dict(row, player='Other Person'), dict(row, fanduel_id='99999-17'),
                    dict(row, game='DAL@ATL'), dict(row, slate_date='2026-12-11'),
                    dict(row, retrieved_at='2026-12-11T00:00:00Z'), dict(row, raw_sha256='not archived')]
    reviewed = contest_identity_review(sport, pool, observations, slate=slate, cutoff=cutoff)
    assert [item['identity_review'] for item in reviewed] == [
        'conflicting_provider_id', 'conflicting_provider_id', 'conflicting_provider_id',
        'conflicting_contest_id', 'unmatched_name_team_game', 'wrong_slate',
        'invalid_or_future_retrieval', 'missing_source_identity_or_provenance',
    ]
    assert all(item['matched_contest_id'] is None for item in reviewed)
    assert contest_identity_review(sport, pool, [row, row], slate=slate, cutoff=cutoff) == [
        dict(row, matched_contest_id=player_id, identity_review='matched_exact_identity')
    ] * 2


if __name__=='__main__':
    test_matches_and_conflicts();test_reject_duplicate();print('Cross-slate tests passed')
