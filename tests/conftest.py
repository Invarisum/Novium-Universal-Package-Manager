"""Shared test isolation.

Auto-starting the persistent daemon is a production performance optimisation;
tests must not spawn detached processes or depend on a previous run's state.
Individual daemon tests override this with ``monkeypatch`` where needed.
"""
from __future__ import annotations

import pytest


@pytest.fixture(scope="session", autouse=True)
def _ensure_handler_globals():
    """Bind commands.py lazy globals once per session.

    Handlers reference heavy collaborators as bare globals that
    ``cli.main`` normally binds via ``_ensure_handler_globals`` before
    dispatch (bare name lookups bypass module ``__getattr__``). Tests
    that call handlers directly therefore used to depend on an earlier
    in-process CLI dispatch having populated the globals — an order
    dependence that breaks when test files run in isolation.
    """
    from nupm import commands

    commands._ensure_globals(commands._LAZY_IMPORTS.keys())
    yield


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
