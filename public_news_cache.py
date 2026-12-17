"""Durable, opt-in acquisition cadence for the existing public news adapters."""
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def configured_cache():
    directory = os.environ.get('DFS_PUBLIC_NEWS_CACHE')
    if directory:
        return Path(directory)
    slate_store = os.environ.get('DFS_ACTIVE_SLATE_DIR')
    return Path(slate_store) / 'public-news' if slate_store else None


def _stamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError('News capture requires a timezone-aware clock.')
    return stamp


def _write(path, state):
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            with gzip.GzipFile(fileobj=handle, mode='wb') as compressed:
                compressed.write(json.dumps(state, allow_nan=False, separators=(',', ':')).encode())
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def cached_observation(directory, key, cadence_seconds, capture, *, clock=None, respect_next_update=False):
    """Keep the last attempt, latest success and previous success in one atomic record."""
    import fcntl

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f'{key}.json.gz'
    with (directory / f'{key}.lock').open('a', encoding='utf-8') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        now = (clock or (lambda: datetime.now(timezone.utc)))()
        if now.utcoffset() is None:
            raise ValueError('News capture requires a timezone-aware clock.')
        state = {'version': 1, 'attempt': None, 'current': None, 'previous': None}
        if path.exists():
            with gzip.open(path, 'rt', encoding='utf-8') as handle:
                state = json.load(handle)
            if state['version'] != 1:
                raise ValueError('Unsupported public news cache version.')
        attempt = state['attempt']
        if attempt is not None:
            age = (now - _stamp(attempt['attempted_at'])).total_seconds()
            if age < 0:
                raise ValueError('Public news cache contains a future attempt.')
            if age < cadence_seconds:
                return state
            next_update = (state['current'] or {}).get('next_update_at')
            if respect_next_update and next_update and now < _stamp(next_update):
                return state
        # Save the attempt before network access, including interruption or timeout.
        state['attempt'] = {'attempted_at': now.isoformat(), 'outcome': 'interrupted'}
        _write(path, state)
        try:
            current = capture()
        except (OSError, ValueError) as error:
            status = getattr(error, 'code', None)
            state['attempt'].update(outcome='unavailable', reason=f'HTTP {status}' if status else type(error).__name__)
        else:
            received = _stamp(current['retrieved_at'])
            if received < now or (state['current'] and received <= _stamp(state['current']['retrieved_at'])):
                raise ValueError('New public news capture has an invalid retrieval clock.')
            state['previous'], state['current'] = state['current'], current
            state['attempt']['outcome'] = 'captured'
        _write(path, state)
        return state
