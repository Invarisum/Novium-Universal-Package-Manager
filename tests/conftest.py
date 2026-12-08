"""Shared test isolation.

Auto-starting the persistent daemon is a production performance optimisation;
tests must not spawn detached processes or depend on a previous run's state.
Individual daemon tests override this with ``monkeypatch`` where needed.
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_daemon_autostart(monkeypatch):
    monkeypatch.setenv("NOVIUM_NO_AUTODAEMON", "1")
    yield
    # A test that queues a real background job leaves the jobs worker thread
    # running for the rest of the session; it would then race on the global
    # _jobs_dir with later tests. Stop it between tests.
    from nupm import jobs

    jobs._stop_worker()
    # Reset the signal so tests that drive _worker_loop() directly still run.
    jobs._worker_stop.clear()
