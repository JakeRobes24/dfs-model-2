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

from slate_execution import (CONFIG_BYTES, checkpoint_key, checkpoint_scopes, entry_blockers, load_execution,
                             new_execution, pack, record, same_execution_inputs, save_execution, stage_report, unpack)
from slate_upload_session import SlateUpload


def _root():
    from history_panel import owner_can_view_history

    owner = os.environ.get('DFS_HISTORY_OWNER_EMAIL', '').strip()
    root = os.environ.get('DFS_ACTIVE_SLATE_DIR', '').strip()
    return root if owner and root and owner_can_view_history(owner, st.user) else None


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
    root = _root()
    with st.expander('Recover a saved slate'):
        uploaded = st.file_uploader('Verified slate checkpoint ZIP', type=['zip'], key=f'{name}_checkpoint_upload')
        try:
            scopes = checkpoint_scopes(root, sport) if root else []
            key = st.selectbox('Saved active slate', scopes, index=None, key=f'{name}_checkpoint_scope') if scopes else None
            if st.button('Recover slate', key=f'{name}_checkpoint_recover', disabled=not (uploaded or key)):
                if uploaded is not None:
                    execution = unpack(uploaded.getvalue())
                    revision = None
                    prior = None
                else:
                    recovered = load_execution(root, key)
                    if recovered is None:
                        raise ValueError('Saved slate no longer exists.')
                    revision, execution = recovered
                    prior = load_execution(root, key, candidate_fallback=True)
                if execution[0]['sport'] != sport:
                    raise ValueError('This checkpoint belongs to a different sport.')
                fallback = (prior[1] if prior and prior[0] != revision
                            and same_execution_inputs(prior[1], execution) else None)
                st.session_state[f'{name}_resume'] = execution
                st.session_state[f'{name}_resume_record'] = (revision, fallback)
        except (ValueError, OSError, sqlite3.Error) as exc:
            st.warning(f'Slate recovery unavailable. {exc}')
        saved = st.session_state.get(f'{name}_resume')
        if saved is not None:
            manifest, files = saved
            st.caption(f"Recovered {manifest['contest_id']} · {manifest['slate_date']} · "
                       'A fresh review is required before modifying a saved lineup.')
            for field in ('nba_candidates.csv','nfl_alternatives.json','nba_simulation.json',
                          'nba_scoring_inputs.json', 'nba_position_component_shadow.json'):
                if field in files:
                    st.download_button('Download saved ' + field.replace('_', ' '), files[field], field,
                                       key=f'{name}_restore_{field}', on_click='ignore')
            revision, fallback = st.session_state.get(f'{name}_resume_record', (None, None))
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
                st.session_state.pop(f'{name}_fallback', None)
                st.session_state.pop(f'{name}_recovered_candidate_execution', None)
                st.session_state[f'{name}_execution'] = saved
                if fallback is not None:
                    st.session_state[f'{name}_fallback'] = fallback
                if revision is not None:
                    scope = checkpoint_key(saved)
                    st.session_state[f'{name}_revision'] = (scope, revision)
                    st.session_state[f'{name}_save_receipt'] = {
                        'scope':scope,'revision':revision,'status':'verified','checked_at':_now()}
                if sport=='NBA':
                    st.session_state.pop('nba_saved_research', None)
                    binding = tuple(sha256(files[n]).hexdigest() for n in ('contest.csv', 'daily.csv'))
                    st.session_state['slate_conditional_' + binding[0]] = settings.get('include_questionable_scenario') is True
                    if 'nba_frozen_research.json' in files:
                        st.session_state['nba_saved_research'] = (binding, files['nba_frozen_research.json'])
                    st.session_state['nba_recovered_candidate_execution'] = (
                        fallback if same_execution_inputs(fallback, saved) and not settings.get('solver_proven') else
                        saved if 'nba_candidates.csv' in files else None)
                if settings:
                    if type(settings.get('max_overlap')) is int and 4<=settings['max_overlap']<=8:
                        st.session_state['slate_overlap'] = settings['max_overlap']
                    if type(settings.get('exclude_low_confidence')) is bool:
                        st.session_state['slate_exclude'] = settings['exclude_low_confidence']
                    st.session_state['slate_gpp'] = settings.get('objective')=='gpp_objective'
                return tuple(SlateUpload(n, files[key]) for n,key in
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
                                names=[p.name for p in pair], observed_at=_now(), model_version=model_version)
        st.session_state[key] = current
        persist(sport)
    name = sport.lower()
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
        persist(sport)
    return current


def persist(sport):
    name = sport.lower()
    receipt_key = f'{name}_save_receipt'
    root = _root()
    execution = st.session_state[f'{name}_execution']
    scope = checkpoint_key(execution)
    if root is None:
        st.session_state.pop(receipt_key, None)
        return
    known = st.session_state.get(f'{name}_revision')
    # A new attempt invalidates the old receipt immediately. A completed write
    # must not be presented as recoverable until its exact revision reads back.
    receipt = {'scope':scope,'status':'unverified','checked_at':_now()}
    st.session_state[receipt_key] = receipt
    try:
        revision = save_execution(root, execution, expected_revision=known[1] if known and known[0]==scope else None)
        st.session_state[f'{name}_revision'] = (scope, revision)
        recovered = load_execution(root, scope)
        if recovered is None or recovered[0] != revision or recovered[1] != execution:
            raise ValueError('The saved revision could not be confirmed by readback.')
    except (ValueError, OSError, sqlite3.Error) as exc:
        st.session_state[receipt_key] = {**receipt,'status':'unverified','reason':str(exc)}
        st.warning(f'Active slate save unavailable or unverified. {exc} Download the checkpoint below.')
    else:
        st.session_state[receipt_key] = {**receipt,'revision':revision,'status':'verified','checked_at':_now()}


def show_checkpoint(sport):
    name = sport.lower()
    execution = st.session_state.get(f'{name}_execution')
    if execution is None:
        return
    with st.expander('Execution status and recoverable checkpoint'):
        if _root() is None:
            st.info('Owner active-slate storage is not available in this session. Download a checkpoint ZIP to preserve this work.')
        else:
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
        try:
            packet = pack(execution)
        except ValueError as exc:
            st.warning(str(exc))
        else:
            st.download_button('Download active slate checkpoint', packet,
                               checkpoint_key(execution).replace('/', '-')+'.zip', 'application/zip',
                               key=f'{name}_checkpoint_download', on_click='ignore')
