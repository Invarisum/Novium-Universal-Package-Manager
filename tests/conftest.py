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
