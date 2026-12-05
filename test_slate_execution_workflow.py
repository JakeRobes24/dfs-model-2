from datetime import date
import json
from pathlib import Path
import subprocess
import sys
from io import BytesIO
from zipfile import ZipFile

import pytest
from slate_execution import (checkpoint_key, deadlines, entry_blockers, load_execution, new_execution,
                             pack, record, save_execution, unpack)

CAPTURE = '2026-11-30T20:00:00-05:00'
ROOT = Path(__file__).resolve().parent


def initial(sport='NBA'):
    return new_execution(sport,date(2026,11,30),'137373',b'ID,Salary\r\n001,9000\r\n',b'points\n30\n',
                         names=('contest.csv','DAILY Original.csv'),observed_at=CAPTURE,model_version='a'*40)


def add(state, stage, filename, contents, status='passed'):
    return record(state,stage,status,observed_at=CAPTURE,evidence={filename:contents},detail=f'{stage} evidence')


def test_deadlines_use_actual_lock_offset():
    d = deadlines('2026-11-30T19:00:00-05:00')
    assert d['research_review']=='2026-11-30T20:00:00+00:00'
    assert d['recoverable_checkpoint']=='2026-11-30T23:15:00+00:00'
    assert d['late_news_only']=='2026-11-30T23:45:00+00:00'


def test_evidence_invalidation_and_ownership_is_conditional():
    s = initial()
    with pytest.raises(ValueError,match='prerequisites'):
        add(s,'optimization','nba_candidates.csv',b'x')
    s = add(s,'reconciliation','pool.csv',b'full exact originals')
    s = add(s,'eligibility','eligible.csv',b'eligible')
    s = add(s,'projection_review','forecast.csv',b'old')
    s = add(s,'optimization','nba_candidates.csv',b'earlier candidates')
    s = add(s,'portfolio','portfolio.csv',b'pending evaluation','partial')
    assert 'optimization' not in entry_blockers(s)
    assert 'ownership' not in entry_blockers(s)
    assert 'portfolio' in entry_blockers(s)
    updated = add(s,'projection_review','forecast.csv',b'new')
    assert 'nba_candidates.csv' not in updated[1] and 'portfolio.csv' not in updated[1]
    assert {'contest.csv','daily.csv','execution_policy.json','forecast.csv'} <= updated[1].keys()
    assert {'portfolio','optimization'} <= set(entry_blockers(updated))


def test_packet_deterministic_and_detects_tampered_immutable_daily():
    s = initial()
    assert pack(s)==pack(unpack(pack(s)))
    damaged = BytesIO()
    with ZipFile(BytesIO(pack(s))) as before, ZipFile(damaged,'w') as after:
        for name in before.namelist():
            after.writestr(name,b'other forecasts' if name=='daily.csv' else before.read(name))
    with pytest.raises(ValueError,match='fingerprint'):
        unpack(damaged.getvalue())


@pytest.mark.parametrize('sport',['NBA','NFL'])
def test_fresh_process_resume_after_each_checkpoint_and_rollback_mid_write(tmp_path,sport):
    first = initial(sport)
    reconciled = add(first,'reconciliation','pool.csv',b'all players')
    ready = add(reconciled,'eligibility','eligible.csv',b'[all]')
    common = add(ready,'projection_review','scores.csv',b'scores')
    final = add(common,'optimization',f'{sport.lower()}_candidates.csv' if sport=='NBA' else 'nfl_alternatives.json',b'rosters')
    scope = checkpoint_key(first)
    writer = '''
import os, pathlib, sys
from slate_execution import save_execution, unpack
root, file, version = sys.argv[1:]
save_execution(root, unpack(pathlib.Path(file).read_bytes()), expected_revision=None if version=='none' else version)
os._exit(42)
'''
    revision = None
    for state in (first,reconciled,final):
        packet = tmp_path/'to-save.zip'
        packet.write_bytes(pack(state))
        end = subprocess.run([sys.executable,'-c',writer,str(tmp_path),str(packet),revision or 'none'],cwd=ROOT)
        assert end.returncode==42
        revision, recovered = load_execution(tmp_path,scope)
        assert pack(recovered)==pack(state)
    mid_write = '''
import os, sqlite3, sys
from pathlib import Path
conn = sqlite3.connect(Path(sys.argv[1])/'active-slates.sqlite')
conn.execute('BEGIN IMMEDIATE')
conn.execute('UPDATE active_slates SET packet=? WHERE scope=?', (b"interrupted",sys.argv[2]))
os._exit(43)
'''
    end = subprocess.run([sys.executable,'-c',mid_write,str(tmp_path),scope],cwd=ROOT)
    assert end.returncode==43
    old = load_execution(tmp_path,scope)
    assert old==(revision,final)
    changed = add(final,'projection_review','scores.csv',b'new score')
    updated_revision = save_execution(tmp_path,changed,expected_revision=revision)
    with pytest.raises(ValueError,match='newer checkpoint'):
        save_execution(tmp_path,final,expected_revision=revision)
    assert load_execution(tmp_path,scope)==(updated_revision,changed)
    assert load_execution(tmp_path,scope,candidate_fallback=True)==(revision,final)
    candidate_file = 'nba_candidates.csv' if sport=='NBA' else 'nfl_alternatives.json'
    partial = add(changed,'optimization',candidate_file,b'partial result','partial')
    save_execution(tmp_path,partial,expected_revision=updated_revision)
    assert load_execution(tmp_path,scope,candidate_fallback=True)==(revision,final)


def test_nba_site_recovers_candidates_via_fresh_session(tmp_path,monkeypatch):
    monkeypatch.setattr('slate_execution_ui._model_revision', lambda: 'a'*40)
    from streamlit.testing.v1 import AppTest
    from test_nba_csv_pipeline_integration import synthetic_exports

    monkeypatch.setattr('slate_execution_ui._root', lambda: str(tmp_path))
    monkeypatch.setattr('site_ui.public_research', lambda day, stamp: ([], [], []))
    monkeypatch.setattr('site_ui.public_rotations', lambda day, games: ([], 'none'))
    contest, daily = synthetic_exports()
    first = AppTest.from_file(str(ROOT/'app_staging.py')).run()
    first.file_uploader(key='slate_contest').upload('2026-11-29-contest.csv',contest,'text/csv')
    first.file_uploader(key='slate_daily').upload('daily.csv',daily,'text/csv').run()
    first.button(key='slate_optimize').click().run()
    assert not first.exception
    before_breadth = first.session_state['nba_execution'][1]['nba_candidates.csv']
    breadth_button = next(b for b in first.button if b.label == 'Compare alternative constructions')
    breadth_button.click().run(timeout=45)
    assert not first.exception
    original = first.session_state['nba_execution']
    assert original[1]['nba_candidates.csv'] == before_breadth
    import pandas as pd
    from io import BytesIO
    saved_candidates = pd.read_csv(BytesIO(before_breadth))
    breadth_files = ('nba_breadth_candidates.csv','nba_breadth_audit.csv','nba_breadth_receipt.json')
    assert set(breadth_files) <= original[1].keys()
    from nba_scoring_inputs import ARTIFACT, replay_scoring_inputs
    assert ARTIFACT in original[1]
    replay, _ = replay_scoring_inputs(original[1][ARTIFACT],contest,daily,date(2026,11,29))
    reviewed = pd.read_csv(BytesIO(original[1]['nba_reviewed_scores.csv']))
    assert replay.fanduel_id.tolist() == reviewed.fanduel_id.tolist()
    assert replay.adjusted_fd_points.tolist() == pytest.approx(reviewed.adjusted_fd_points.tolist())
    breadth_receipt = json.loads(original[1]['nba_breadth_receipt.json'])
    assert breadth_receipt['historical_replay'] is True
    assert breadth_receipt['objective'] == 'adjusted_fd_points'
    assert {'nba_daily_player_review.csv','nba_daily_review_summary.json','nba_rate_review.csv',
            'nba_history_readiness.csv','nba_reference_forecasts.csv','nba_research_checklist.csv'} <= original[1].keys()
    settings = json.loads(original[1]['nba_solver_settings.json'])
    assert settings['max_overlap']==7 and settings['requested_lineups']==4
    fresh = AppTest.from_file(str(ROOT/'app_staging.py')).run()
    fresh.selectbox(key='nba_checkpoint_scope').select(checkpoint_key(original)).run()
    fresh.button(key='nba_checkpoint_recover').click().run()
    assert not fresh.exception
    restored = fresh.session_state['nba_resume']
    assert restored[1]['contest.csv']==contest and restored[1]['daily.csv']==daily
    assert restored[1]['nba_candidates.csv']==original[1]['nba_candidates.csv']
    assert all(restored[1][name] == original[1][name] for name in (*breadth_files, ARTIFACT))
    assert restored[1]['nba_solver_settings.json']==original[1]['nba_solver_settings.json']
    assert restored[1]['nba_daily_player_review.csv']==original[1]['nba_daily_player_review.csv']
    # A different current review must not relabel projections in the saved results.
    from slate_research import DFF, PROPSIMS

    def changed_research(day, as_of):
        return [], [dict(player='Fixture Player 0', team='ATL', game='ATL@BOS',
                         source=source, points=53, observed_at=as_of.isoformat())
                    for source in (DFF, PROPSIMS)], []

    monkeypatch.setattr('site_ui.public_research', changed_research)
    # Restart uses the saved pair even though neither new widget received input bytes.
    fresh.button(key='nba_checkpoint_continue').click().run()
    assert not fresh.exception and fresh.session_state['slate_retained_uploads'][0].data==contest
    assert any(exp.label == 'Recovered candidates · read-only' for exp in fresh.expander)
    archived = next(table.value for table in fresh.dataframe if 'Saved FD points' in table.value)
    assert archived['FanDuel ID'].tolist() == saved_candidates.fanduel_id.tolist()
    assert archived['Saved FD points'].tolist() == saved_candidates.adjusted_fd_points.tolist()
    assert fresh.session_state['nba_archived_candidate_reference'][1] == before_breadth
    assert 'slate_results' not in fresh.session_state
    assert 'nba_candidates.csv' not in fresh.session_state['nba_execution'][1]
    current = pd.read_csv(BytesIO(fresh.session_state['nba_execution'][1]['nba_reviewed_scores.csv']))
    assert current.adjusted_fd_points.iloc[0] != reviewed.adjusted_fd_points.iloc[0]
    from site_ui import _recovered_portfolio_for_refresh
    earlier = fresh.session_state['nba_recovered_candidate_execution']
    assert _recovered_portfolio_for_refresh(earlier,date(2026,11,29),original[0]['contest_id'],contest,daily)
    assert not _recovered_portfolio_for_refresh(earlier,date(2026,11,29),original[0]['contest_id'],contest,daily+b'\n')
    # A read-only old-model display cannot qualify as a current late-news refresh.
    monkeypatch.setattr('slate_execution_ui._model_revision', lambda: 'b'*40)
    fresh.run()
    assert not fresh.exception
    assert any(exp.label == 'Recovered candidates · read-only' for exp in fresh.expander)
    assert 'nba_recovered_candidate_execution' not in fresh.session_state
    assert not _recovered_portfolio_for_refresh(earlier,date(2026,11,29),original[0]['contest_id'],contest,daily)


def test_portfolio_comparison_uses_joint_draws_and_same_entry_count():
    import numpy as np
    import pandas as pd
    from nba_candidate_sensitivity import compare_portfolio_subsets
    from nba_simulation import OutcomeDraws

    ids = pd.Index([f'p{i}' for i in range(1,13)])
    # Same one-player average, but the alternate offers upside on different outcomes.
    scores = np.full((6,12),25.)
    scores[:,8] = [35,35,35,15,15,15]
    scores[:,9] = [34,34,34,14,14,14]
    scores[:,10:] = np.array([[15,25],[15,25],[15,25],[35,25],[35,25],[35,25]])
    candidates = {'A':[*ids[:8], ids[8]],'B':[*ids[:7],ids[9],ids[11]],'C':[*ids[:7],ids[10],ids[11]]}
    rosters = pd.DataFrame.from_records((dict(lineup=key,fanduel_id=pid)
                                          for key, group in candidates.items() for pid in group))
    report = compare_portfolio_subsets(OutcomeDraws(ids,np.ones_like(scores),scores),rosters,
                                       pd.Series(25.,index=ids),('A','B'),max_overlap=7)
    assert set(report.Candidates)=={'A | B','A | C'}
    assert report.loc[report.Candidates.eq('A | C'),'Expected best score'].iloc[0] > report.loc[report['Original portfolio'],'Expected best score'].iloc[0]
    assert report['Mean reviewed FD per lineup'].eq(225).all()


def test_nfl_staging_recovers_original_slate_and_mode_in_fresh_session(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    from test_nfl_full_pool_challenger import single

    monkeypatch.setattr('slate_execution_ui._root',lambda: str(tmp_path))
    contest,daily,opts = single()
    path=str(ROOT/'app_nfl_staging.py')
    first=AppTest.from_file(path).run()
    first.radio[0].set_value('Single game')
    first.text_input[0].set_value(opts['contest_id'])
    first.file_uploader[0].upload('2026-11-30-nfl.csv',contest,'text/csv')
    first.file_uploader[1].upload('daily.csv',daily,'text/csv').run()
    assert not first.exception
    saved=first.session_state['nfl_execution']
    assert json.loads(saved[1]['nfl_reconciliation.json'])['single_game'] is True
    coverage = json.loads(saved[1]['nfl_player_coverage.json'])
    assert len(coverage['players']) == json.loads(saved[1]['nfl_reconciliation.json'])['contest_players']
    assert coverage['certified'] is False
    fresh=AppTest.from_file(path).run()
    fresh.selectbox(key='nfl_checkpoint_scope').select(checkpoint_key(saved)).run()
    fresh.button(key='nfl_checkpoint_recover').click().run()
    fresh.button(key='nfl_checkpoint_continue').click().run()
    assert not fresh.exception and not fresh.error
    assert fresh.session_state['nfl_execution']==saved
    assert fresh.session_state['nfl_recovered_inputs'][0].data==contest
    assert fresh.radio(key='nfl_contest_format').value == 'Single game'
    assert fresh.text_input(key='nfl_contest_id_input').value == opts['contest_id']
    # The visible controls must remain aligned after ordinary reruns.
    fresh.run()
    assert not fresh.exception
    assert fresh.radio(key='nfl_contest_format').value == 'Single game'
    assert fresh.text_input(key='nfl_contest_id_input').value == opts['contest_id']
    # Conflicting edits cannot silently reinterpret a recovered pair.
    fresh.radio(key='nfl_contest_format').set_value('Classic').run()
    assert not fresh.exception
    assert any('does not match the recovered files' in w.value for w in fresh.warning)
    assert fresh.session_state['nfl_execution']==saved
    fresh.radio(key='nfl_contest_format').set_value('Single game').run()
    fresh.text_input(key='nfl_contest_id_input').set_value('999999').run()
    assert not fresh.exception
    assert any('does not match the recovered files' in w.value for w in fresh.warning)
    assert fresh.session_state['nfl_execution']==saved
    fresh.text_input(key='nfl_contest_id_input').set_value(opts['contest_id']).run()
    assert not fresh.exception
    # The original pair must not be combined with a changed partial upload.
    fresh.file_uploader[1].upload('replacement.csv',daily+b'\n','text/csv').run()
    assert not fresh.exception
    assert 'nfl_recovered_inputs' not in fresh.session_state
    assert fresh.session_state['nfl_execution']==saved


def test_nba_site_refuses_first_solve_in_final_fifteen_minutes(monkeypatch):
    from datetime import datetime
    from streamlit.testing.v1 import AppTest
    from slate_research import ET
    from test_nba_csv_pipeline_integration import synthetic_exports
    from slate_import import reconcile_exports

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            when=datetime(2026,11,30,18,50,tzinfo=ET)
            return when.astimezone(tz) if tz else when.replace(tzinfo=None)
    contest,daily=synthetic_exports()
    pool,_,_=reconcile_exports(contest,daily)
    schedule=[dict(awayTeam={'teamTricode':game.split('@')[0]},homeTeam={'teamTricode':game.split('@')[1]},
                   gameTimeUtc='2026-12-01T00:00:00Z',gameStatus=1) for game in pool.game.unique()]
    monkeypatch.setattr('site_ui.datetime',Clock)
    monkeypatch.setattr('site_ui.public_research',lambda day,stamp:([],[],[]))
    monkeypatch.setattr('site_ui.public_rotations',lambda day,games:([],'Unavailable'))
    monkeypatch.setattr('site_ui.public_slate_schedule',lambda day:schedule)
    monkeypatch.setattr('slate_research.get_reference_research',lambda day,stamp,games:({},{}))
    def disallowed(*args,**kwargs):
        raise AssertionError('Fresh optimizer entered late news window')
    monkeypatch.setattr('site_ui.generate_and_challenge',disallowed)
    app=AppTest.from_file(str(ROOT/'app_staging.py'),default_timeout=15).run()
    app.file_uploader(key='slate_contest').upload('2026-11-30-contest.csv',contest,'text/csv')
    app.file_uploader(key='slate_daily').upload('daily.csv',daily,'text/csv').run()
    app.button(key='slate_optimize').click().run()
    assert not app.exception
    assert any('final 15 minutes' in element.value for element in app.error)
    assert 'slate_results' not in app.session_state


def test_portfolio_cannot_outlive_revised_simulations():
    run = initial()
    for stage in ('reconciliation', 'eligibility', 'projection_review', 'optimization', 'simulation', 'portfolio'):
        run = add(run, stage, stage+'.json', b'original evidence')
    revised = add(run, 'simulation', 'simulation.json', b'revised shared draws')
    assert 'portfolio' not in revised[0]['stages']
    assert 'portfolio.json' not in revised[1]
    assert 'optimization' in revised[0]['stages']


def test_nba_preserves_pre_tip_starter_file_after_a_new_session_and_lock(tmp_path, monkeypatch):
    from datetime import datetime, timedelta

    from streamlit.testing.v1 import AppTest
    from nba_prelock_availability_receipt import STARTER_ARCHIVE
    from slate_research import ET, RW_LINEUPS
    from test_nba_csv_pipeline_integration import synthetic_exports

    tip = datetime(2026,11,30,19,0,tzinfo=ET)
    clock = [tip - timedelta(minutes=3)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz) if tz else clock[0].replace(tzinfo=None)

    notes = [dict(player=f'Fixture Player {i}', team='ATL', game='ATL@BOS', source=RW_LINEUPS,
                  independent_group='rotowire', observed_at=clock[0].isoformat(), official=True,
                  retrieved_at=clock[0].isoformat(), status='', starter='starter', role='', minutes=None)
             for i in range(0,20,4)]
    schedule = [dict(awayTeam={'teamTricode':away},homeTeam={'teamTricode':home},gameStatus=1,
                     gameTimeUtc=(tip+timedelta(hours=hours)).isoformat())
                for away,home,hours in [('ATL','BOS',0),('NYK','CHI',1)]]

    def research(*args):
        return ((notes if clock[0]<tip else [], [], []), ([], 'none'), ({}, {}),
                {'elapsed_seconds':0.0, 'tasks':{}})

    monkeypatch.setattr('slate_execution_ui._root', lambda: str(tmp_path))
    monkeypatch.setattr('site_ui.datetime', Clock)
    monkeypatch.setattr('site_ui.public_slate_schedule', lambda day: schedule)
    monkeypatch.setattr('nba_research_acquisition.acquire_research', research)
    contest, daily = synthetic_exports()
    app = AppTest.from_file(str(ROOT/'app_staging.py')).run()
    app.file_uploader(key='slate_contest').upload('2026-11-30-contest.csv',contest,'text/csv')
    app.file_uploader(key='slate_daily').upload('daily.csv',daily,'text/csv').run()
    assert not app.exception
    before = app.session_state['nba_execution']
    saved = before[1][STARTER_ARCHIVE]
    assert json.loads(saved)['teams'][0]['team']=='ATL'
    clock[0]=tip
    fresh = AppTest.from_file(str(ROOT/'app_staging.py')).run()
    fresh.selectbox(key='nba_checkpoint_scope').select(checkpoint_key(before)).run()
    fresh.button(key='nba_checkpoint_recover').click().run()
    fresh.button(key='nba_checkpoint_continue').click().run()
    assert not fresh.exception
    recovered = fresh.session_state['nba_execution']
    assert json.loads(recovered[1]['nba_starter_coverage.json'])['confirmed_teams']==0
    assert recovered[1][STARTER_ARCHIVE]==saved
    assert unpack(pack(recovered))[1][STARTER_ARCHIVE]==saved


@pytest.mark.parametrize('sport',['NBA','NFL'])
@pytest.mark.parametrize('changed',['contest','daily','model','unknown_model'])
def test_stale_candidate_pointer_removed_on_replacement(tmp_path,sport,changed):
    first = initial(sport)
    final = add(add(add(add(first,'reconciliation','pool.csv',b'pool'),
                        'eligibility','eligible.csv',b'eligible'),
                    'projection_review','scores.csv',b'scores'),
                'optimization','nba_candidates.csv' if sport=='NBA' else 'nfl_alternatives.json',b'rosters')
    rev = save_execution(tmp_path,final,expected_revision=None)
    assert load_execution(tmp_path,checkpoint_key(first),candidate_fallback=True)==(rev,final)
    m,f = first
    updated = new_execution(sport,date.fromisoformat(m['slate_date']),m['contest_id'],
                            f['contest.csv']+(b'\n' if changed=='contest' else b''),
                            f['daily.csv']+(b'\n' if changed=='daily' else b''),
                            names=m['original_names'],observed_at=CAPTURE,
                            model_version='b'*40 if changed=='model' else None if changed=='unknown_model' else m['model_version'])
    rev2 = save_execution(tmp_path,updated,expected_revision=rev)
    assert load_execution(tmp_path,checkpoint_key(first))==(rev2,updated)
    assert load_execution(tmp_path,checkpoint_key(first),candidate_fallback=True) is None

def test_candidate_input_equivalence_requires_policy_and_known_version():
    from slate_execution import same_execution_inputs
    s = initial()
    assert same_execution_inputs(s,s)
    assert not same_execution_inputs(s,(dict(s[0],model_version=None),s[1]))
    assert not same_execution_inputs(s,(s[0],dict(s[1],**{'execution_policy.json':b'other'})))
    assert not same_execution_inputs(s,initial('NFL'))
    assert not same_execution_inputs(None,s)


@pytest.mark.parametrize('sport',['NBA','NFL'])
def test_active_save_receipt_requires_exact_readback(tmp_path,monkeypatch,sport):
    import slate_execution_ui as ui
    from types import SimpleNamespace
    name=sport.lower()
    session={f'{name}_execution':initial(sport)}
    messages=[]
    monkeypatch.setattr(ui,'st',SimpleNamespace(session_state=session,warning=messages.append))
    monkeypatch.setattr(ui,'_root',lambda:str(tmp_path))
    ui.persist(sport)
    receipt=session[f'{name}_save_receipt']
    assert receipt['status']=='verified'
    revision,actual=load_execution(tmp_path,receipt['scope'])
    assert revision==receipt['revision'] and actual==session[f'{name}_execution']
    original_load=ui.load_execution
    changed=add(session[f'{name}_execution'],'reconciliation','pool.csv',b'new evidence')
    session[f'{name}_execution']=changed
    monkeypatch.setattr(ui,'load_execution',lambda *a,**k:None)
    ui.persist(sport)
    assert session[f'{name}_save_receipt']['status']=='unverified' and messages
    # The write completed; retry can verify it without discarding exact scope.
    monkeypatch.setattr(ui,'load_execution',original_load)
    ui.persist(sport)
    assert session[f'{name}_save_receipt']['status']=='verified'

def test_save_receipt_does_not_claim_concurrent_revision_or_unavailable_storage(tmp_path,monkeypatch):
    import slate_execution_ui as ui
    from types import SimpleNamespace
    first=initial()
    session={'nba_execution':first}
    monkeypatch.setattr(ui,'st',SimpleNamespace(session_state=session,warning=lambda msg:None))
    monkeypatch.setattr(ui,'_root',lambda:str(tmp_path))
    ui.persist('NBA')
    revision=session['nba_save_receipt']['revision']
    other=add(first,'reconciliation','pool.csv',b'other tab')
    save_execution(tmp_path,other,expected_revision=revision)
    session['nba_execution']=add(first,'reconciliation','pool.csv',b'this tab')
    ui.persist('NBA')
    assert session['nba_save_receipt']['status']=='unverified'
    assert load_execution(tmp_path,checkpoint_key(first))[1]==other
    monkeypatch.setattr(ui,'_root',lambda:None)
    ui.persist('NBA')
    assert 'nba_save_receipt' not in session
