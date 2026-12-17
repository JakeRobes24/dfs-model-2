"""Owner UI and compare-and-swap tests for durable checkpoint storage."""
import base64
from datetime import date
from hashlib import sha1
import json
from urllib.error import HTTPError, URLError

import pytest

from slate_execution import checkpoint_key, new_execution, pack
from slate_execution_github import BRANCH, GitHubSlateStore, read_active_checkpoint, save_active_checkpoint
from test_slate_execution_workflow import add, initial


class ContentsAPI:
    def __init__(self):
        self.files = {}
        self.private = True
        self.fail_after_write = False
        self.before_put = None
        self.puts = 0

    def request(self, location, *, method='GET', data=None, **_):
        if location == '':
            return json.dumps(dict(private=self.private, full_name='JakeRobes24/dfs-model-2-history')).encode()
        if location == f'/git/ref/heads/{BRANCH}':
            return b'{}'
        path, _, ref = location.partition('?ref=')
        assert path.startswith('/contents/active-slates/')
        if method == 'PUT':
            assert not ref and data['branch'] == BRANCH
            self.puts += 1
            if self.before_put is not None:
                callback, self.before_put = self.before_put, None
                callback()
            old = self.files.get(path)
            old_sha = sha1(f'blob {len(old)}\0'.encode() + old).hexdigest() if old is not None else None
            if data.get('sha') != old_sha:
                raise HTTPError(location, 409, 'Conflict', {}, None)
            self.files[path] = base64.b64decode(data['content'])
            if self.fail_after_write:
                raise URLError('Connection ended after the commit')
            return b'{}'
        assert ref == BRANCH
        if path.endswith(('/NBA', '/NFL')):
            return json.dumps([dict(name=file.rsplit('/', 1)[-1], type='file')
                               for file in self.files if file.startswith(path + '/')]).encode()
        if path not in self.files:
            raise HTTPError(location, 404, 'Not found', {}, None)
        return self.files[path]


@pytest.fixture
def contents(monkeypatch):
    api = ContentsAPI()
    monkeypatch.setattr(GitHubSlateStore, '_request', lambda _self, *a, **kw: api.request(*a, **kw))
    return api


def test_remote_checkpoint_exact_prior_candidate_and_concurrent_updates(contents):
    first = initial()
    pool = add(first, 'reconciliation', 'pool.csv', b'pool')
    eligible = add(pool, 'eligibility', 'eligible.csv', b'eligibility')
    scored = add(eligible, 'projection_review', 'scores.csv', b'original scores')
    proven = add(scored, 'optimization', 'nba_candidates.csv', b'four saved lineups')
    store = GitHubSlateStore('test-only')
    scope = checkpoint_key(proven)
    assert store.recover(scope) == (None, None)
    revision = save_active_checkpoint(store, proven, None)
    assert store.scopes('NBA') == [scope] and store.scopes('NFL') == []
    assert store.recover(scope) == ((revision, proven), (revision, proven))
    assert read_active_checkpoint(GitHubSlateStore('test-only'), scope) == (revision, proven)

    updated = add(proven, 'projection_review', 'scores.csv', b'reviewed fresh news')
    contents.fail_after_write = True
    new_revision = store.save(updated, expected_revision=revision)
    assert store.save(updated, expected_revision=revision) == new_revision
    assert contents.puts == 2
    assert GitHubSlateStore('test-only').recover(scope) == ((new_revision, updated), (revision, proven))

    authoritative = add(updated, 'projection_review', 'scores.csv', b'other session updated')
    contents.before_put = lambda: store.save(authoritative, expected_revision=new_revision)
    with pytest.raises(ValueError, match='could not be verified'):
        store.save(add(updated, 'projection_review', 'scores.csv', b'stale reviewer'), expected_revision=new_revision)
    current, fallback = store.recover(scope)
    assert current[1] == authoritative and fallback == (revision, proven)
    with pytest.raises(ValueError, match='newer checkpoint'):
        store.save(proven, expected_revision=revision)

    manifest, files = first
    replacement = new_execution('NBA', date.fromisoformat(manifest['slate_date']), manifest['contest_id'],
                                files['contest.csv'], b'updated daily', names=manifest['original_names'],
                                observed_at=manifest['stages']['import']['observed_at'], model_version=manifest['model_version'])
    store.save(replacement, expected_revision=current[0])
    assert store.recover(scope)[1] is None


def test_remote_write_requires_private_history_repo(contents):
    contents.private = False
    with pytest.raises(ValueError, match='private history repository'):
        GitHubSlateStore('test-only').save(initial(), expected_revision=None)
    assert not contents.puts


def test_owner_rerun_batches_remote_writes_and_recovers_in_fresh_session(contents, monkeypatch, tmp_path):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv('DFS_ACTIVE_SLATE_GITHUB', '1')
    monkeypatch.setenv('DFS_ACTIVE_SLATE_TOKEN', 'test-only')
    monkeypatch.setenv('DFS_HISTORY_OWNER_EMAIL', 'owner@example.test')
    old_local_directory = tmp_path / 'old-runtime-volume'
    old_local_directory.mkdir()
    monkeypatch.setenv('DFS_ACTIVE_SLATE_DIR', str(old_local_directory))
    owner = dict(is_logged_in=True, email_verified=True, email='owner@example.test')
    source = '''
import streamlit as st
from datetime import date
from slate_execution_ui import restore_controls, save_stage, show_checkpoint, start
from slate_upload_session import SlateUpload
restored = restore_controls('NBA')
if st.button('Prepare reviewed slate', key='prepare') or restored:
    pair = restored or (SlateUpload('contest.csv', b'contest'), SlateUpload('daily.csv', b'DAILY'))
    start('NBA', date(2026, 12, 2), '123', pair)
    save_stage('NBA', 'reconciliation', 'passed', {'pool.csv': b'pool'}, 'Reconciled.')
    save_stage('NBA', 'eligibility', 'passed', {'eligible.csv': b'evidence'}, 'Reviewed.')
    save_stage('NBA', 'final_availability', 'partial', {'availability.json': b'official injury/starter evidence'}, 'Saved.')
    save_stage('NBA', 'lock_and_swaps', 'partial', {'actual-entry.csv': b'entered roster and verified locks'}, 'Saved.')
    save_stage('NBA', 'preservation', 'passed', {'scoring-inputs.json': b'exact sources and settings'}, 'Saved.')
if 'nba_execution' in st.session_state:
    show_checkpoint('NBA')
'''
    monkeypatch.setattr(st, 'user', dict(owner, email_verified=False))
    app = AppTest.from_string(source).run()
    app.button(key='prepare').click().run()
    assert not app.exception and not contents.puts

    monkeypatch.setattr(st, 'user', owner)
    app = AppTest.from_string(source).run()
    app.button(key='prepare').click().run()
    assert not app.exception and not app.warning and contents.puts == 1
    original = app.session_state['nba_execution']
    assert app.session_state['nba_save_receipt']['status'] == 'verified'
    app.run()
    assert contents.puts == 1

    fresh = AppTest.from_string(source).run()
    fresh.selectbox(key='nba_checkpoint_scope').select(checkpoint_key(original)).run()
    fresh.button(key='nba_checkpoint_recover').click().run()
    fresh.button(key='nba_checkpoint_continue').click().run()
    assert not fresh.exception and not fresh.warning and contents.puts == 1
    assert fresh.session_state['nba_execution'] == original
    assert fresh.session_state['nba_original_checkpoint'][3] == pack(original)
    assert not (old_local_directory / 'active-slates.sqlite').exists()

    monkeypatch.delenv('DFS_ACTIVE_SLATE_TOKEN')
    monkeypatch.delenv('DFS_HISTORY_INTAKE_TOKEN', raising=False)
    from slate_execution_ui import _storage
    assert _storage() is None
