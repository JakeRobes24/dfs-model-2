"""Monotonic time limits for launcher phases and public acquisition."""
from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import ContextVar, copy_context
from time import monotonic


_source_deadline = ContextVar('source_deadline', default=None)


def request_timeout(default, deadline=None):
    inherited = _source_deadline.get()
    if inherited is not None:
        deadline = min(inherited, deadline) if deadline is not None else inherited
    if deadline is None:
        return default
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError('Source acquisition budget expired.')
    return min(default, remaining)


def acquire_sources(jobs, *, deadline=None, workers=None):
    """Return completed sources in submission order and mark timed-out sources."""
    inherited = _source_deadline.get()
    if inherited is not None:
        deadline = min(deadline, inherited) if deadline is not None else inherited
    if not jobs or (deadline is not None and deadline <= monotonic()):
        return [None for _ in jobs]

    token = _source_deadline.set(deadline)
    pool = ThreadPoolExecutor(max_workers=workers or len(jobs))
    try:
        futures = [pool.submit(copy_context().run, job) for job in jobs]
        timeout = max(0, deadline - monotonic()) if deadline is not None else None
        done, _ = wait(futures, timeout=timeout)
        # The caller can continue with all completed observations and a
        # source-level failure for each pending job.
        return [future if future in done else None for future in futures]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        _source_deadline.reset(token)


def acquired(future):
    if future is None:
        raise TimeoutError('Source acquisition budget expired.')
    return future.result()
