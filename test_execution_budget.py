from threading import Event
from time import monotonic

import pytest

from execution_budget import acquire_sources, acquired, request_timeout


def test_slow_source_does_not_erase_completed_observations():
    release = Event()
    try:
        def slow_source():
            release.wait()
        deadline = monotonic() + 0.25
        healthy, slow = acquire_sources([lambda: ('captured', request_timeout(5)), slow_source], deadline=deadline)
        assert acquired(healthy)[0] == 'captured'
        assert 0 < acquired(healthy)[1] <= 0.25
        with pytest.raises(TimeoutError, match='acquisition budget'):
            acquired(slow)
    finally:
        release.set()


def test_expired_deadline_does_not_start_a_new_request():
    def not_called():
        pytest.fail('Expired request started.')
    assert acquire_sources([not_called], deadline=monotonic() - 1) == [None]
