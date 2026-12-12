"""Mobile-friendly checkpoint controls shared by NBA and NFL staging."""
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from subprocess import DEVNULL, PIPE, SubprocessError, run

import streamlit as st

from slate_execution import (CONFIG_BYTES, POLICY, checkpoint_key, checkpoint_scopes, entry_blockers, load_execution,
                             new_execution, pack, record, same_execution_inputs, save_execution, stage_report, unpack)
from slate_execution_github import BRANCH, GitHubSlateStore
from slate_upload_session import NO_DAILY, SlateUpload


def _root():
    from history_panel import owner_can_view_history

    # Explicit Git storage must never silently write to a stale local volume.
    if os.environ.get('DFS_ACTIVE_SLATE_GITHUB') == '1':
        return None
    owner = os.environ.get('DFS_HISTORY_OWNER_EMAIL', '').strip()
    root = os.environ.get('DFS_ACTIVE_SLATE_DIR', '').strip()
    return root if owner and root and owner_can_view_history(owner, st.user) else None


def _storage():
    root = _root()
    if root or os.environ.get('DFS_ACTIVE_SLATE_GITHUB') != '1':
        return root
    from history_panel import owner_can_view_history

    owner = os.environ.get('DFS_HISTORY_OWNER_EMAIL', '').strip()
    token = (os.environ.get('DFS_ACTIVE_SLATE_TOKEN', '').strip()
             or os.environ.get('DFS_HISTORY_INTAKE_TOKEN', '').strip())
    if owner and token and owner_can_view_history(owner, st.user):
        return GitHubSlateStore(token)
    return None


def _save_change(sport):
    if _root() is not None:
        persist(sport)
    else:
        st.session_state[f'{sport.lower()}_active_pending'] = True


@lru_cache(maxsize=1)
def _model_revision():
    configured = os.environ.get('DFS_MODEL_REVISION', '').strip()
    if re.fullmatch(r'[0-9a-f]{40}', configured):
        return configured
    try:
        cwd = Path(__file__).resolve().parent
        baseline = run(['git','diff','--quiet','HEAD','--'], cwd=cwd, stderr=DEVNULL, timeout=2)
        result = run(['git','rev-parse','--verify','HEAD'], cwd=cwd, stderr=DEVNULL,
                     stdout=PIPE, text=True, check=True, timeout=2).stdout.strip()
    except (OSError, SubprocessError):
        return None
    if baseline.returncode == 0 and re.fullmatch(r'[0-9a-f]{40}', result):
        return result
    return None


def _now():
    return datetime.now(timezone.utc).isoformat()


def restore_controls(sport, *, on_continue=None):
    name = sport.lower()
    storage = _storage()
    remote = isinstance(storage, GitHubSlateStore)
    with st.expander('Recover a saved slate'):
        uploaded = st.file_uploader('Verified slate checkpoint ZIP', type=['zip'], key=f'{name}_checkpoint_upload')
        scopes = []
        try:
            if remote:
                cache_key = f'{name}_remote_scopes'
                saved_scopes = st.session_state.get(cache_key)
                refresh = st.button('List private saved slates', key=f'{name}_checkpoint_list')
                if saved_scopes is None or refresh:
                    st.session_state[cache_key] = []
                    st.session_state[cache_key] = storage.scopes(sport)
                scopes = st.session_state[cache_key]
            elif storage:
                scopes = checkpoint_scopes(storage, sport)
        except (ValueError, OSError, sqlite3.Error) as exc:
            st.warning(f'Saved slate listing unavailable. {exc}')
        try:
            key = st.selectbox('Saved active slate', scopes, index=None, key=f'{name}_checkpoint_scope') if scopes else None
            if st.button('Recover slate', key=f'{name}_checkpoint_recover', disabled=not (uploaded or key)):
                if uploaded is not None:
                    packet = uploaded.getvalue()
                    execution = unpack(packet)
                    revision = None
                    prior = None
                else:
                    packet = None
                    if remote:
                        recovered, prior = storage.recover(key)
                    else:
                        recovered = load_execution(storage, key)
                        prior = load_execution(storage, key, candidate_fallback=True)
                    if recovered is None:
                        raise ValueError('Saved slate no longer exists.')
                    revision, execution = recovered
                if execution[0]['sport'] != sport:
                    raise ValueError('This checkpoint belongs to a different sport.')
                fallback = (prior[1] if prior and prior[0] != revision
                            and same_execution_inputs(prior[1], execution) else None)
                st.session_state[f'{name}_resume'] = execution
                st.session_state[f'{name}_resume_record'] = (revision, fallback, packet)
        except (ValueError, OSError, sqlite3.Error) as exc:
            st.warning(f'Slate recovery unavailable. {exc}')
        saved = st.session_state.get(f'{name}_resume')
        if saved is not None:
            manifest, files = saved
            st.caption(f"Recovered {manifest['contest_id']} · {manifest['slate_date']} · "
                       'A fresh review is required before modifying a saved lineup.')
            for field in ('nba_candidates.csv','nfl_alternatives.json','nba_simulation.json',
                          'nba_scoring_coverage_by_game.csv', 'nba_player_coverage_queue.csv',
                          'nba_scoring_inputs.json', 'nba_position_component_shadow.json'):
                if field in files:
                    st.download_button('Download saved ' + field.replace('_', ' '), files[field], field,
                                       key=f'{name}_restore_{field}', on_click='ignore')
            revision, fallback, packet = st.session_state.get(f'{name}_resume_record', (None, None, None))
            if same_execution_inputs(fallback, saved):
                st.download_button('Download the earlier candidate checkpoint for review', pack(fallback),
                                   'earlier-candidates.zip','application/zip',key=f'{name}_fallback_download',
                                   on_click='ignore')
            st.dataframe(stage_report(saved), hide_index=True)
            if st.button('Continue from verified original files', key=f'{name}_checkpoint_continue',
                         on_click=on_continue):
                settings = {}
                if sport == 'NBA':
                    try:
                        for field in ('nba_review_settings.json', 'nba_solver_settings.json'):
                            values = json.loads(files.get(field, b'{}'))
                            if not isinstance(values, dict):
                                raise ValueError('Checkpoint settings require a JSON object.')
                            settings.update(values)
                    except ValueError as exc:
                        st.warning(f'Slate settings could not be recovered. {exc}')
                        return None
                st.session_state.pop(f'{name}_resume', None)
                st.session_state.pop(f'{name}_resume_record', None)
                st.session_state.pop(f'{name}_revision', None)
                st.session_state.pop(f'{name}_save_receipt', None)
                st.session_state.pop(f'{name}_active_pending', None)
                st.session_state.pop(f'{name}_fallback', None)
                st.session_state.pop(f'{name}_recovered_candidate_execution', None)
                st.session_state[f'{name}_execution'] = saved
                st.session_state[f'{name}_original_checkpoint'] = (
                    checkpoint_key(saved), files['contest.csv'], files['daily.csv'], packet or pack(saved))
                if fallback is not None:
                    st.session_state[f'{name}_fallback'] = fallback
                if revision is not None:
                    scope = checkpoint_key(saved)
                    st.session_state[f'{name}_revision'] = (scope, revision)
                    st.session_state[f'{name}_save_receipt'] = {
                        'scope':scope,'revision':revision,'status':'verified','checked_at':_now()}
                if sport=='NBA':
                    from datetime import date
                    from nba_scoring_inputs import agreement_widget_key

                    st.session_state.pop('nba_saved_research', None)
                    binding = tuple(sha256(files[n]).hexdigest() for n in ('contest.csv', 'daily.csv'))
                    st.session_state['slate_conditional_' + binding[0]] = settings.get('include_questionable_scenario') is True
                    agreement_key = agreement_widget_key(date.fromisoformat(manifest['slate_date']),
                                                        files['contest.csv'], files['daily.csv'])
                    st.session_state[agreement_key] = settings.get('numerical_policy') == 'agreement'
                    if 'nba_frozen_research.json' in files:
                        st.session_state['nba_saved_research'] = (binding, files['nba_frozen_research.json'])
                    st.session_state['nba_recovered_candidate_execution'] = (
                        fallback if same_execution_inputs(fallback, saved) and not settings.get('solver_proven') else
                        saved if 'nba_candidates.csv' in files else None)
                if settings:
                    overlap = settings.get('max_overlap')
                    single_game = settings.get('contest_format') == 'single_game'
                    if single_game:
                        if type(overlap) is int and 4 <= overlap <= 5:
                            st.session_state['slate_single_game_overlap'] = overlap
                    elif type(overlap) is int and 4 <= overlap <= 8:
                        st.session_state['slate_overlap'] = overlap
                    number = settings.get('requested_lineups', POLICY['NBA']['lineup_count'])
                    if type(number) is int and number in (2, 4):
                        count_key = 'nba_single_game_lineup_count' if single_game else 'nba_classic_lineup_count'
                        st.session_state[count_key] = number
                    if type(settings.get('exclude_low_confidence')) is bool:
                        st.session_state['slate_exclude'] = settings['exclude_low_confidence']
                    st.session_state['slate_gpp'] = settings.get('objective')=='gpp_objective'
                return tuple(NO_DAILY if n is None else SlateUpload(n, files[key]) for n,key in
                             zip(manifest['original_names'], ('contest.csv','daily.csv')))
    return None


def start(sport, slate, contest_id, pair):
    key = f'{sport.lower()}_execution'
    current = st.session_state.get(key)
    model_version = _model_revision()
    if current is None or (checkpoint_key(current), current[1]['contest.csv'], current[1]['daily.csv'],
                           current[1]['execution_policy.json'], current[0]['model_version']) != (
            f'{sport}/{slate.isoformat()}/{contest_id}', pair[0].data, pair[1].data, CONFIG_BYTES, model_version):
        current = new_execution(sport, slate, contest_id, pair[0].data, pair[1].data,
                                names=[None if p.omitted else p.name for p in pair], observed_at=_now(),
                                model_version=model_version, daily_omitted=pair[1].omitted)
        st.session_state[key] = current
        _save_change(sport)
    name = sport.lower()
    archived_key = f'{name}_original_checkpoint'
    archived = st.session_state.get(archived_key)
    if archived is not None and archived[:3] != (checkpoint_key(current), pair[0].data, pair[1].data):
        st.session_state.pop(archived_key, None)
    for field in ('fallback', 'recovered_candidate_execution'):
        state_key = f'{name}_{field}'
        if not same_execution_inputs(st.session_state.get(state_key), current):
            st.session_state.pop(state_key, None)
    return current


def save_stage(sport, stage, status, evidence, detail, *, retain=()):
    key = f'{sport.lower()}_execution'
    prior = st.session_state[key]
    existing = prior[0]['stages'].get(stage, {}).get('evidence', {})
    evidence = {**{k:prior[1][k] for k in retain if k in existing}, **evidence}
    current = record(prior, stage, status, observed_at=_now(), evidence=evidence, detail=detail)
    if current is not prior:
        st.session_state[key] = current
        _save_change(sport)
    return current


def render_operator_entry_status(sport, artifact, *, max_entries=None, clock=_now):
    """Record the operator's contest capacity and entry count separately from optimization."""
    options = ('Unchecked', 'Spots available', 'Full')
    manifest, files = st.session_state[f'{sport.lower()}_execution']
    contest_id, day = manifest['contest_id'], manifest['slate_date']
    scope = f"{contest_id}_{day}_{sha256(files['contest.csv']).hexdigest()}"
    prefix = sport.lower()
    prior_stage = manifest['stages'].get('preservation', {})
    saved = {}
    if artifact in files:
        try:
            saved = json.loads(files[artifact])
            count = saved['model_entries']
            observed = datetime.fromisoformat(saved['observed_at'])
            if (saved['contest_id'] != contest_id or saved['slate_date'] != day or saved['capacity'] not in options
                    or observed.utcoffset() is None
                    or (count is not None and (type(count) is not int or count < 0
                                               or (max_entries is not None and count > max_entries)))):
                raise ValueError('Unrecognized scope or value')
        except (TypeError, ValueError, KeyError):
            saved = {}
            st.warning('Saved FanDuel observation could not be read. Check the contest and My Entries.')
    st.caption('Check FanDuel contest capacity before research. A contest can fill before its first game locks.')
    with st.expander('FanDuel capacity and entry confirmation'):
        capacity = st.radio('Spots in FanDuel', options, index=options.index(saved.get('capacity', 'Unchecked')),
                            key=f'{prefix}_capacity_{scope}')
        count = st.number_input('Model entries confirmed in FanDuel', min_value=0, max_value=max_entries,
                                value=saved.get('model_entries'), step=1, key=f'{prefix}_entry_count_{scope}',
                                help='Count Model 2.0 entries shown in My Entries. Keep personal entries separate.')
        if st.button('Save my FanDuel observation', key=f'{prefix}_entry_observed_{scope}'):
            saved = dict(contest_id=contest_id, slate_date=day, capacity=capacity,
                         model_entries=count, observed_at=clock())
            save_stage(sport, 'preservation', 'passed', {artifact: json.dumps(saved).encode()},
                       prior_stage.get('detail', 'Operator-observed FanDuel capacity and model entry count saved.'),
                       retain=prior_stage.get('evidence', ()))
        if saved:
            recorded_count = saved['model_entries'] if saved['model_entries'] is not None else 'Unchecked'
            st.caption(f"Operator observation at {saved['observed_at']} · {saved['capacity']} · "
                       f'Model entries confirmed: {recorded_count}')
    if saved.get('capacity') == 'Full':
        st.warning('Operator reported this FanDuel contest is full. Check any existing entries in My Entries.')
    return saved.get('capacity')


def persist(sport):
    name = sport.lower()
    receipt_key = f'{name}_save_receipt'
    storage = _storage()
    execution = st.session_state[f'{name}_execution']
    scope = checkpoint_key(execution)
    if storage is None:
        st.session_state.pop(receipt_key, None)
        return
    known = st.session_state.get(f'{name}_revision')
    # A new attempt invalidates the old receipt immediately. A completed write
    # must not be presented as recoverable until its exact revision reads back.
    receipt = {'scope':scope,'status':'unverified','checked_at':_now()}
    st.session_state[receipt_key] = receipt
    try:
        expected = known[1] if known and known[0] == scope else None
        remote = isinstance(storage, GitHubSlateStore)
        revision = (storage.save(execution, expected_revision=expected) if remote
                    else save_execution(storage, execution, expected_revision=expected))
        st.session_state[f'{name}_revision'] = (scope, revision)
        if not remote and load_execution(storage, scope) != (revision, execution):
            raise ValueError('The saved revision could not be confirmed by readback.')
    except (ValueError, OSError, sqlite3.Error) as exc:
        st.session_state[receipt_key] = {**receipt,'status':'unverified','reason':str(exc)}
        st.warning(f'Active slate save unavailable or unverified. {exc} Download the checkpoint below.')
    else:
        st.session_state.pop(f'{name}_active_pending', None)
        if remote and f'{name}_remote_scopes' in st.session_state:
            saved_scopes = st.session_state[f'{name}_remote_scopes']
            st.session_state[f'{name}_remote_scopes'] = sorted({scope, *saved_scopes}, reverse=True)
        st.session_state[receipt_key] = {**receipt,'revision':revision,'status':'verified','checked_at':_now()}


def show_checkpoint(sport):
    name = sport.lower()
    execution = st.session_state.get(f'{name}_execution')
    if execution is None:
        return
    storage = _storage()
    scope = checkpoint_key(execution)
    prior = st.session_state.get(f'{name}_save_receipt', {})
    if (isinstance(storage, GitHubSlateStore) and st.session_state.get(f'{name}_active_pending')
            and (prior.get('scope'), prior.get('status')) != (scope, 'unverified')):
        # Publish once after assembling the reviewed checkpoint, even when many stages changed.
        persist(sport)
    with st.expander('Execution status and recoverable checkpoint'):
        if storage is None:
            st.info('Owner active-slate storage is not available in this session. Download a checkpoint ZIP to preserve this work.')
        else:
            if isinstance(storage, GitHubSlateStore):
                st.caption(f'Private active-slate storage · {BRANCH}')
            else:
                st.caption('Local checkpoint storage. Recovery after a restart depends on the host volume.')
            receipt = st.session_state.get(f'{name}_save_receipt', {})
            known = st.session_state.get(f'{name}_revision')
            if (receipt.get('status')=='verified' and receipt.get('scope')==checkpoint_key(execution)
                    and known==(receipt['scope'],receipt['revision'])):
                st.caption(f"Active-slate save read back successfully · {receipt['revision'][:12]} · {receipt['checked_at']}")
            else:
                st.warning('The current active-slate save has no verified readback. Download a ZIP before leaving.')
                if st.button('Retry active-slate save', key=f'{name}_checkpoint_retry'):
                    persist(sport)
                    receipt = st.session_state.get(f'{name}_save_receipt', {})
                    if receipt.get('status')=='verified':
                        st.success(f"Save read back successfully · {receipt['revision'][:12]}")
        blockers = entry_blockers(execution)
        st.caption(f'{len(blockers)} entry checks still need evidence.' if blockers else 'All required stages have saved evidence.')
        st.dataframe(stage_report(execution), hide_index=True)
        archived = st.session_state.get(f'{name}_original_checkpoint')
        if archived is not None:
            st.download_button('Download original recovered checkpoint', archived[3],
                               scope.replace('/', '-') + '-original.zip', 'application/zip',
                               key=f'{name}_original_checkpoint_download', on_click='ignore')
        try:
            packet = pack(execution)
        except ValueError as exc:
            st.warning(str(exc))
        else:
            st.download_button('Download active slate checkpoint', packet,
                               checkpoint_key(execution).replace('/', '-')+'.zip', 'application/zip',
                               key=f'{name}_checkpoint_download', on_click='ignore')
