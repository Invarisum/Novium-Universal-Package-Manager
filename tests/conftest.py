"""Shared test isolation.

Auto-starting the persistent daemon is a production performance optimisation;
tests must not spawn detached processes or depend on a previous run's state.
Individual daemon tests override this with ``monkeypatch`` where needed.

Registry isolation: since the hosted registry is the production default,
every test would otherwise hit the real network when it constructs a
``PackageRegistry`` without an explicit URL. The autouse fixture points
``$NOVIUM_REGISTRY`` at an empty local registry so the suite stays hermetic;
tests that exercise the hosted-default behaviour override it themselves.
"""
from __future__ import annotations

import json

import pytest


@pytest.fixture(scope="session", autouse=True)
def _empty_default_registry(tmp_path_factory):
    registry_dir = tmp_path_factory.mktemp("default-registry")
    (registry_dir / "registry.json").write_text(
        json.dumps({"name": "test", "registry_version": "1.0",
                    "packages": {}}),
        encoding="utf-8")
    import os

    previous = os.environ.get("NOVIUM_REGISTRY")
    os.environ["NOVIUM_REGISTRY"] = str(registry_dir)
    yield
    if previous is None:
        os.environ.pop("NOVIUM_REGISTRY", None)
    else:
        os.environ["NOVIUM_REGISTRY"] = previous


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
    # Quests recording is a production habit loop, not test behaviour:
    # keep the suite from writing a real quests.json (quest tests opt back in).
    monkeypatch.setenv("NOVIUM_NO_QUESTS", "1")
    # Holiday theming is date-driven; pin it off so the suite is hermetic
    # whatever the calendar says (holiday tests opt back in per-test).
    monkeypatch.setenv("NOVIUM_NO_HOLIDAY", "1")
    yield
    # A test that queues a real background job leaves the jobs worker thread
    # running for the rest of the session; it would then race on the global
    # _jobs_dir with later tests. Stop it between tests.
    from nupm import jobs

    jobs._stop_worker()
    # Reset the signal so tests that drive _worker_loop() directly still run.
    jobs._worker_stop.clear()
