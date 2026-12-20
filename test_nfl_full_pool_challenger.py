from itertools import combinations
from hashlib import sha256
import json
from pathlib import Path

import pytest
from nfl_full_pool_challenger import optimize_reviewed_nfl
from test_nfl_reviewed_candidates import HEAD,DAILY,DATE,TIME,fixture


def single():
    c,d,kw=fixture(True)
    c+=b'\n137123-7,Player 6,WR,MVP - 1.5X Points/AnyFLEX,6000,KC,KC@BUF,,9000'
    d+=b'\nPlayer 6,KC,KC@BUF,6000,2,0/0,0,0,0,0,0,0,0,0,0,0,20,,,'
    kw.pop('candidates')
    kw['daily_capture']['daily_sha256']=sha256(d).hexdigest()
    return c,d,kw


def test_single_matches_exhaustive_and_reoptimizes():
    c,d,kw=single()
    out=optimize_reviewed_nfl(c,d,**kw,number=2)
    assert out['status']=='complete'
    assert len(out['candidates'])==2
    assert len(set(out['candidates'][0]['player_ids'])&set(out['candidates'][1]['player_ids']))==5
    pool=out['review']['accepted_players']
    scores=[sum(r['projection_fd'] for r in group)+.5*m['projection_fd']
            for group in combinations(pool,6) for m in group
            if len({r['team'] for r in group})==2 and
            sum(r['salary'] for r in group)+m['mvp_salary']-m['salary']<=60000]
    assert out['candidates'][0]['projected_fd']==max(scores)==80
    assert all(x.get('cost_proven') for x in out['exclusion_challenges'])
    assert len(out['exclusion_challenges'])==6


def classic():
    positions=['QB','RB','RB','WR','WR','WR','TE','RB','DEF','QB','WR']
    teams=['KC','BUF','MIA','NYJ','KC','BUF','MIA','NYJ','KC','MIA','BUF']
    cont=[]; daily=[]; evidence=[]
    for i,(pos,t) in enumerate(zip(positions,teams)):
        pid=f'137123-{i+1}'
        g='KC@BUF' if t in ('KC','BUF') else 'MIA@NYJ'
        name=f'Player {i}' if pos!='DEF' else 'Kansas City Chiefs'
        roster=pos+'/FLEX' if pos in ('RB','WR','TE') else pos
        cont.append(f'{pid},{name},{pos},{roster},5000,{t},{g},')
        if pos!='DEF':
            daily.append(f'{name},{t},{g},5000,2,0/0,0,0,0,0,0,0,0,0,0,0,{10+i},,,')
        else:
            for family in ('a','b'):
                evidence.append(dict(player_id=pid,contest_id='137123',slate_date=DATE,team=t,game=g,scoring='FanDuel',source=family,source_family=family,source_record_id='record',independence_reviewed=True,asof_utc=TIME,observed_at=TIME,projection_fd=10))
    c=(HEAD+'\n'+'\n'.join(cont)).encode()
    d=(DAILY+'\n'+'\n'.join(daily)).encode()
    kw=dict(contest_id='137123',single_game=False,slate_date=DATE,cutoff_utc=TIME,
            daily_capture=dict(daily_sha256=sha256(d).hexdigest(),slate_date=DATE,contest_id='137123',source_record_id='fixture',reviewed=True,observed_at=TIME),
            evidence=evidence,salary_cap=60000)
    return c,d,kw


def test_classic_full_pool_alternatives_and_team_composition():
    c,d,kw=classic()
    out=optimize_reviewed_nfl(c,d,**kw,number=2)
    assert out['status']=='complete'
    best=out['candidates'][0]
    pool=out['review']['accepted_players']
    scores=[]
    for group in combinations(pool,9):
        positions=[r['positions'][0] for r in group]
        teams=[r['team'] for r in group]
        if (positions.count('QB')==positions.count('DEF')==1
                and positions.count('RB')>=2 and positions.count('WR')>=3 and positions.count('TE')>=1
                and len(set(teams))>=3 and max(teams.count(t) for t in set(teams))<=4
                and sum(r['salary'] for r in group)<=60000):
            scores.append(sum(r['projection_fd'] for r in group))
    assert scores
    assert best['status']=='optimal'
    assert best['projected_fd']==pytest.approx(max(scores))
    assert best['salary']==45000
    assert len(best['entries'])==9
    assert len(set(best['player_ids']))==9
    assert len(set(best['player_ids'])&set(out['candidates'][1]['player_ids']))<=8
    assert any(x['status']=='infeasible' for x in out['exclusion_challenges'])


def test_reuse_requires_identical_current_review():
    from datetime import datetime, timedelta
    from unittest.mock import patch

    c, d, kw = classic()
    previous = optimize_reviewed_nfl(c, d, **kw, number=1, challenge_each=False)
    later = (datetime.fromisoformat(kw['cutoff_utc']) + timedelta(seconds=1)).isoformat()
    options = {**kw, 'cutoff_utc': later}
    with patch('nfl_full_pool_challenger._solve', side_effect=AssertionError('Unexpected re-solve')):
        reused = optimize_reviewed_nfl(c, d, **options, number=1, challenge_each=False,
                                       prior_verified_solve=previous)
    assert reused['solver_reuse']['solver_executed'] is False
    assert reused['review']['cutoff_utc'] == later
    assert reused['candidates'] == previous['candidates']
    changed = optimize_reviewed_nfl(c, d, **{**options, 'salary_cap': kw['salary_cap'] - 1000},
                                    number=1, challenge_each=False, prior_verified_solve=previous)
    assert 'solver_reuse' not in changed


def test_incomplete_review_and_impossible_salary():
    c,d,kw=classic()
    assert optimize_reviewed_nfl(c,d,**dict(kw,evidence=[]))['status']=='blocked_by_incomplete_review'
    result=optimize_reviewed_nfl(c,d,**dict(kw,salary_cap=40000),number=1)
    assert result['stopped_reason']=='infeasible' and not result['candidates']


def test_two_team_classic_fixture_cannot_be_optimized():
    c,d,kw=fixture()
    kw.pop('candidates')
    r=optimize_reviewed_nfl(c,d,**kw,number=1)
    assert r['stopped_reason']=='infeasible'


def roster_rows(pool, *, inactive_id):
    return [dict(player_id=p['player_id'], team=p['team'], game=p['game'],
                 status='inactive' if p['player_id']==inactive_id else 'active',
                 official=True, source='Official final gameday roster', record_id='official-1',
                 published_at=TIME, observed_at=TIME) for p in pool]


def test_full_pool_applies_timed_official_inactive_before_optimization():
    c,d,kw = single()
    without = optimize_reviewed_nfl(c,d,**kw,number=1)
    removed = without['candidates'][0]['player_ids'][0]
    roster = roster_rows(without['review']['accepted_players'], inactive_id=removed)
    strict = optimize_reviewed_nfl(c,d,**kw,number=1,game_day_roster_evidence=roster)
    assert strict['status']=='complete'
    assert strict['review']['excluded_out_ids']==[removed]
    assert strict['review']['contest_export_eligible_players']==7
    assert strict['review']['eligible_players']==6
    assert removed not in strict['candidates'][0]['player_ids']
    assert strict['execution_settings']['roster_evidence_supplied'] is True
    blocked = optimize_reviewed_nfl(c,d,**kw,number=1,game_day_roster_evidence=roster[1:])
    assert blocked['status']=='blocked_by_incomplete_review'
    assert blocked['review']['unresolved'][0]['reason']=='unresolved_requires_game_day_evidence'
    conflicting = [*roster, dict(next(r for r in roster if r['player_id']==removed),status='active')]
    blocked = optimize_reviewed_nfl(c,d,**kw,number=1,game_day_roster_evidence=conflicting)
    assert blocked['review']['unresolved'][0]['reason']=='conflicting_official_status_review'


@pytest.mark.parametrize('fixture_factory', [classic, single])
def test_provisional_scope_uses_only_confirmed_scored_players(fixture_factory):
    c,d,kw = fixture_factory()
    initial = optimize_reviewed_nfl(c,d,**kw,number=1)
    held = next(row['player_id'] for row in initial['review']['accepted_players']
                if row['player_id'] not in initial['candidates'][0]['player_ids'])
    roster = [row for row in roster_rows(initial['review']['accepted_players'], inactive_id=None)
              if row['player_id'] != held]
    strict = optimize_reviewed_nfl(c,d,**kw,number=1,game_day_roster_evidence=roster)
    scoped = optimize_reviewed_nfl(c,d,**kw,number=1,game_day_roster_evidence=roster,
                                   confirmed_active_scope=True)
    assert strict['status']=='blocked_by_incomplete_review' and strict['candidates']==[]
    assert scoped['status']=='scoped_partial_pool' and not scoped['certified']
    assert scoped['scoped_fallback']['held_ids']==[held]
    assert scoped['scoped_fallback']['held_reasons']=={'unresolved_requires_game_day_evidence':1}
    assert scoped['execution_settings']['confirmed_active_scope'] is True
    assert scoped['candidates']==initial['candidates']
    assert set(scoped['candidates'][0]['player_ids']) <= {row['player_id'] for row in roster}


def test_provisional_scope_holds_confirmed_active_missing_scores_and_unreported_games():
    c,d,kw = classic()
    initial = optimize_reviewed_nfl(c,d,**kw,number=1)
    missing = '137123-9'
    roster = [row for row in roster_rows(initial['review']['accepted_players'], inactive_id=None)
              if row['game']=='KC@BUF']
    scoped = optimize_reviewed_nfl(c,d,**dict(kw,evidence=[]),number=1,game_day_roster_evidence=roster,
                                   confirmed_active_scope=True)
    assert scoped['status']=='scoped_partial_pool_no_solution' and scoped['candidates']==[]
    assert missing in scoped['scoped_fallback']['held_ids']
    assert scoped['scoped_fallback']['held_reasons']=={
        'missing_reviewed_score':1,'unresolved_requires_game_day_evidence':5}


@pytest.mark.parametrize('fixture_factory', [classic, single])
def test_early_daily_draft_holds_injuries_and_never_certifies_activity(fixture_factory):
    c,d,kw = fixture_factory()
    initial = optimize_reviewed_nfl(c,d,**kw,number=1)
    held = next(row['player_id'] for row in initial['review']['accepted_players']
                if row['player_id'] not in initial['candidates'][0]['player_ids'])
    updated = []
    for line in c.decode().splitlines():
        fields = line.split(',')
        if fields[0] == held:
            fields[7] = 'Q'
        updated.append(','.join(fields))
    c = '\n'.join(updated).encode()
    result = optimize_reviewed_nfl(c,d,**kw,number=1,game_day_roster_evidence=[],pre_report_provisional=True)
    assert not result['review']['ready'] and not result['certified']
    assert result['scoped_fallback']['official_availability_pending']
    assert held in result['scoped_fallback']['held_ids']
    assert all(row['decision']=='unresolved_requires_game_day_evidence' for row in result['review']['roster_review']['rows'])
    assert all(row['score_origin']=='DAILY' for row in result['review']['accepted_players'])
    assert result['scoped_fallback']['held_reasons']['contest_injury_flag_requires_review']==1
    if fixture_factory is single:
        assert result['candidates']==initial['candidates']
    else:
        assert '137123-9' in result['scoped_fallback']['held_ids']  # Only independent evidence covered DST.
        assert result['status']=='scoped_partial_pool_no_solution'
    roster = roster_rows(initial['review']['accepted_players'], inactive_id=None)
    with pytest.raises(ValueError, match='explicit, possibly incomplete official roster'):
        optimize_reviewed_nfl(c,d,**kw,pre_report_provisional=True)
    mixed = optimize_reviewed_nfl(c,d,**kw,game_day_roster_evidence=roster,pre_report_provisional=True,number=1)
    assert held in {row['player_id'] for row in mixed['review']['accepted_players']}
    assert not mixed['certified']


def test_reports_for_one_matchup_do_not_drop_later_game_scores():
    c, d, kw = classic()
    d += b'\nKansas City Chiefs,KC,KC@BUF,5000,1.6,20,300,2,1,0.2,0.1,8,,'
    kw['daily_capture']['daily_sha256'] = sha256(d).hexdigest()
    kw['evidence'] = []
    before = optimize_reviewed_nfl(c, d, **kw, number=1, game_day_roster_evidence=[], pre_report_provisional=True)
    players = before['review']['accepted_players']
    other = {p['player_id'] for p in players if p['game'] != 'KC@BUF'}
    early = [p for p in players if p['game'] == 'KC@BUF' and p['positions'] != ['DEF']]
    scratch = next(p['player_id'] for p in early if p['player_id'] not in before['candidates'][0]['player_ids'])
    roster = roster_rows(early, inactive_id=scratch)
    refreshed = optimize_reviewed_nfl(c, d, **kw, number=1, game_day_roster_evidence=roster,
                                      pre_report_provisional=True)
    assert refreshed['candidates'] and scratch in refreshed['review']['excluded_out_ids']
    accepted = {p['player_id']: p for p in refreshed['review']['accepted_players']}
    assert all(accepted[pid]['availability_phase'] == 'provisional_pending' for pid in other)
    assert all(accepted[p['player_id']]['projection_fd'] == p['projection_fd']
               for p in players if p['player_id'] in other)
    assert all(p['player_id'] != scratch for p in accepted.values())
    assert refreshed['scoped_fallback']['official_availability_pending'] and not refreshed['certified']


def test_qualified_team_unit_uses_daily_and_never_infers_individual_activity():
    c,d,kw = classic()
    d += b'\nKansas City Chiefs,KC,KC@BUF,5000,1.6,20,300,2,1,0.2,0.1,8,,'
    kw['daily_capture']['daily_sha256'] = sha256(d).hexdigest()
    kw['evidence'] = []
    initial = optimize_reviewed_nfl(c,d,**kw,number=1)
    dst = '137123-9'
    roster = [r for r in roster_rows(initial['review']['accepted_players'],inactive_id=None) if r['player_id'] != dst]
    strict = optimize_reviewed_nfl(c,d,**kw,number=1,game_day_roster_evidence=roster)
    reviewed = {r['player_id']:r for r in strict['review']['roster_review']['rows']}
    assert strict['status']=='complete'
    assert reviewed[dst]['decision']=='verified_team_unit' and not reviewed[dst]['latest_record_ids']
    assert reviewed[dst]['team_confirmation_record_ids']==['official-1']
    assert {'slot':'DEF','id':dst} in strict['candidates'][0]['entries']
    assert strict['review']['accepted_players'][8]['projection_fd']==8
    opposing = [r for r in roster if r['team']!='KC']
    held = optimize_reviewed_nfl(c,d,**kw,number=1,game_day_roster_evidence=opposing)
    assert dst in {r['player_id'] for r in held['review']['unresolved']}
    scope = optimize_reviewed_nfl(c,d,**kw,number=1,game_day_roster_evidence=roster[:-1],confirmed_active_scope=True)
    assert scope['status']=='scoped_partial_pool' and {'slot':'DEF','id':dst} in scope['candidates'][0]['entries']


def test_nfl_staging_exposes_exact_single_game_alternatives():
    from streamlit.testing.v1 import AppTest

    c,d,kw = single()
    initial = optimize_reviewed_nfl(c,d,**kw,number=1)
    game_day = roster_rows(initial['review']['accepted_players'], inactive_id=None)
    fields = ('slate_date','cutoff_utc','daily_capture','evidence','salary_cap')
    bundle = dict({key:kw[key] for key in fields}, number=2, game_day_roster_evidence=game_day)
    app = AppTest.from_file(str(Path(__file__).with_name('app_nfl_staging.py'))).run()
    app.radio[0].set_value('Single game')
    app.text_input[0].set_value(kw['contest_id'])
    app.file_uploader[0].upload(f"{kw['slate_date']}-contest.csv", c, 'text/csv')
    app.file_uploader[1].upload('daily.csv', d, 'text/csv')
    app.run()
    next(w for w in app.radio if w.label=='Spots in FanDuel').set_value('Full')
    next(w for w in app.number_input if w.label=='Model entries confirmed in FanDuel').set_value(0)
    next(w for w in app.button if w.label=='Save my FanDuel observation').click().run()
    assert any('contest is full' in item.value for item in app.warning)
    observation = json.loads(app.session_state['nfl_execution'][1]['nfl_operator_entry_status.json'])
    assert observation['contest_id'] == kw['contest_id'] and observation['model_entries'] == 0
    wrong = dict(bundle, slate_date='2025-01-01')
    next(w for w in app.file_uploader if w.label=='Full-pool review bundle JSON').upload(
        'wrong_date.json', json.dumps(wrong).encode(), 'application/json').run()
    next(w for w in app.button if w.label=='Find legal full-pool alternatives').click().run()
    assert any('slate date must match' in e.value for e in app.error)
    next(w for w in app.file_uploader if w.label=='Full-pool review bundle JSON').upload(
        'bundle.json', json.dumps(bundle).encode(), 'application/json').run()
    focus = next(w for w in app.multiselect if w.label=='Optional FLEX players to challenge')
    focus.set_value(['137123-7']).run()
    next(w for w in app.button if w.label=='Find legal full-pool alternatives').click().run()
    assert not app.exception
    assert any('candidate_1' in row.value and '80.00 mean FD' in row.value for row in app.markdown)
    result = app.session_state['nfl_full_pool_review'][1]
    assert len(result['exclusion_challenges'])==6
    assert result['flex_inclusions'][0]['required_flex_id']=='137123-7'
    assert result['flex_inclusions'][0]['cost_proven']
    assert json.loads(app.session_state['nfl_execution'][1]['nfl_operator_entry_status.json']) == observation
    app.file_uploader[1].upload('other.csv', d+b'\n', 'text/csv').run()
    assert not any('80.00 mean FD' in row.value for row in app.markdown)


def test_forced_flex_reoptimizes_mvp_and_reports_proven_cost():
    c,d,kw = single()
    contest = kw['contest_id']
    pilot = optimize_reviewed_nfl(c,d,**kw,number=1,challenge_each=False)
    first = pilot['candidates'][0]
    baseline_mvp = next(r['id'] for r in first['entries'] if r['slot']=='MVP')
    flex_id = next(r['id'] for r in first['entries'] if r['slot']=='FLEX')
    unavailable = f'{contest}-9999'
    reviewed = optimize_reviewed_nfl(c,d,**kw,number=1,challenge_each=False,
                                     focus_flex_ids=[baseline_mvp,flex_id,unavailable])
    forced_mvp, same, missing = reviewed['flex_inclusions']
    assert {'slot':'FLEX','id':baseline_mvp} in forced_mvp['entries']
    assert forced_mvp['cost_proven'] and forced_mvp['mean_point_cost'] > 0
    assert forced_mvp['mean_point_cost'] == pytest.approx(first['projected_fd']-forced_mvp['projected_fd'])
    assert same['cost_proven'] and same['mean_point_cost']==0
    assert missing['status']=='not_in_reviewed_pool'


def test_duplicate_or_wrong_contest_focus_rejected():
    c,d,kw = single()
    good = f"{kw['contest_id']}-1"
    for invalid in ([good,good], ['1-1'], [123], [good]*9):
        with pytest.raises(ValueError, match='exact single-game'):
            optimize_reviewed_nfl(c,d,**kw,focus_flex_ids=invalid)
