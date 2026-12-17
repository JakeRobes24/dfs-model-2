"""Durable owner checkpoints on the private history repo's isolated preview branch."""
import base64
from datetime import date
from hashlib import sha1, sha256
from http.client import HTTPException
import json
import os
import re
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from execution_budget import request_timeout
from history_snapshot import HISTORY_REPO_API, NoRedirect
from slate_execution import checkpoint_key, has_proven_candidates, pack, same_execution_inputs, unpack


BRANCH = 'active-slates-preview'
MAX_REMOTE_BYTES = 32 * 1024 * 1024
PREFIX = b'DFS-ACTIVE-1\n'
FILENAME = re.compile(r'(\d{4}-\d{2}-\d{2})-(\d{1,12})\.zip')


def configured_github_store(deadline=None):
    """Use the same private store and secret names as the owner interface."""
    token = (os.environ.get('DFS_ACTIVE_SLATE_TOKEN', '').strip()
             or os.environ.get('DFS_HISTORY_INTAKE_TOKEN', '').strip())
    return GitHubSlateStore(token, deadline=deadline) if token else None


def _location(scope):
    sport, day, contest = scope.split('/')
    if sport not in ('NBA', 'NFL') or date.fromisoformat(day).isoformat() != day or not re.fullmatch(r'\d{1,12}', contest):
        raise ValueError('Invalid active slate scope.')
    return f'/contents/active-slates/{sport}/{day}-{contest}.zip'


def _decode(raw, scope):
    if raw is None:
        return None, None
    if not raw.startswith(PREFIX) or len(raw) > MAX_REMOTE_BYTES:
        raise ValueError('Invalid private active-slate checkpoint.')
    header = len(PREFIX)
    start = header + 8
    end = start + int.from_bytes(raw[header:start], 'big')
    if not start < end <= len(raw):
        raise ValueError('Invalid private active-slate packet length.')
    current = unpack(raw[start:end])
    candidate = unpack(raw[end:]) if end < len(raw) else None
    if (checkpoint_key(current) != scope or (candidate is not None and
            (not same_execution_inputs(candidate, current) or not has_proven_candidates(candidate)))):
        raise ValueError('Private active-slate checkpoint scope mismatch.')
    return (sha256(raw[start:end]).hexdigest(), current), candidate


class GitHubSlateStore:
    """Use one compare-and-swap Git file for the active and last proven revisions."""

    def __init__(self, token, *, deadline=None):
        self.token = token
        self.deadline = deadline

    def _request(self, location, *, method='GET', data=None, raw=False, limit=16 * 1024):
        headers = {'Authorization': f'Bearer {self.token}',
                   'Accept': 'application/vnd.github.raw+json' if raw else 'application/vnd.github+json'}
        if data is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(data).encode()
        url = HISTORY_REPO_API + location
        try:
            with build_opener(NoRedirect()).open(Request(url, data, headers, method=method),
                                                 timeout=request_timeout(12, self.deadline)) as response:
                result = response.read(limit + 1)
        except HTTPException as exc:
            raise OSError('Private storage connection ended before the response completed.') from exc
        if len(result) > limit:
            raise ValueError('Private active-slate response exceeded its size limit.')
        return result

    def scopes(self, sport):
        if sport not in ('NBA', 'NFL'):
            raise ValueError('Invalid active slate sport.')
        try:
            rows = json.loads(self._request(f'/contents/active-slates/{sport}?ref={BRANCH}', limit=1024 * 1024))
        except HTTPError as exc:
            if exc.code == 404:
                return []
            raise
        if not isinstance(rows, list) or len(rows) >= 1000:
            raise ValueError('Private active-slate list could not be verified.')
        matches = (FILENAME.fullmatch(row.get('name', '')) for row in rows if row.get('type') == 'file')
        return sorted((f'{sport}/{match[1]}/{match[2]}' for match in matches if match), reverse=True)

    def _read(self, location):
        try:
            return self._request(f'{location}?ref={BRANCH}', raw=True, limit=MAX_REMOTE_BYTES)
        except HTTPError as exc:
            if exc.code == 404:
                return None
            raise

    def recover(self, scope):
        current, candidate = _decode(self._read(_location(scope)), scope)
        if candidate is not None:
            return current, (sha256(pack(candidate)).hexdigest(), candidate)
        return current, current if current is not None and has_proven_candidates(current[1]) else None

    def save(self, execution, *, expected_revision):
        scope = checkpoint_key(execution)
        location = _location(scope)
        packet = pack(execution)
        revision = sha256(packet).hexdigest()
        previous_raw = self._read(location)
        previous, candidate = _decode(previous_raw, scope)
        if previous == (revision, execution):
            return revision
        if (previous[0] if previous else None) != expected_revision:
            raise ValueError('A newer checkpoint already exists. Recover it before replacing it.')

        if previous is not None and has_proven_candidates(previous[1]):
            candidate = previous[1]
        if has_proven_candidates(execution) or not same_execution_inputs(candidate, execution):
            candidate = None
        raw = PREFIX + len(packet).to_bytes(8, 'big') + packet
        if candidate is not None:
            raw += pack(candidate)
        if len(raw) > MAX_REMOTE_BYTES:
            raise ValueError('Active slate exceeds the private storage size limit. Download the checkpoint ZIP.')

        repo = json.loads(self._request(''))
        if (not isinstance(repo, dict) or repo.get('private') is not True
                or str(repo.get('full_name', '')).casefold() != 'jakerobes24/dfs-model-2-history'):
            raise ValueError('Active-slate storage requires the configured private history repository.')
        if previous_raw is None:
            try:
                self._request(f'/git/ref/heads/{BRANCH}')
            except HTTPError as exc:
                if exc.code == 404:
                    raise OSError(f'Create the private {BRANCH} branch and verify token access.') from exc
                raise
        data = {'message': f'Save active slate {scope}', 'branch': BRANCH,
                'content': base64.b64encode(raw).decode('ascii')}
        if previous_raw is not None:
            header = f'blob {len(previous_raw)}\0'.encode()
            digest = sha1(header, usedforsecurity=False)
            digest.update(previous_raw)
            data['sha'] = digest.hexdigest()
        try:
            self._request(location, method='PUT', data=data, limit=32 * 1024)
        except HTTPError as exc:
            if exc.code not in (409, 422) and not 500 <= exc.code < 600:
                raise OSError(f'Private active-slate write was rejected (HTTP {exc.code}).') from exc
        except (OSError, ValueError):
            pass
        if self._read(location) != raw:
            raise ValueError('Private active-slate save could not be verified. Recover the latest checkpoint before replacing it.')
        return revision


def read_active_checkpoint(storage, key):
    from slate_execution import load_execution

    if isinstance(storage, GitHubSlateStore):
        return storage.recover(key)[0]
    return load_execution(storage, key)


def save_active_checkpoint(storage, execution, previous):
    from slate_execution import checkpoint_key, save_execution

    expected = previous[0] if previous else None
    if isinstance(storage, GitHubSlateStore):
        return storage.save(execution, expected_revision=expected)
    revision = save_execution(storage, execution, expected_revision=expected)
    if read_active_checkpoint(storage, checkpoint_key(execution)) != (revision, execution):
        raise ValueError('Active slate publication changed before readback.')
    return revision
