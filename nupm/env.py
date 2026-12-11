"""Environment isolation for NUPM.

Re-export shim: the implementation lives in ``nupm/eno.py`` (named ``eno`` to
avoid clashing with the stdlib-ish name ``env`` on case-insensitive filesystems).
Everything that imported from ``nupm.env`` continues to work unchanged.
"""
from __future__ import annotations

import subprocess

from .eno import (
    BASE_SET,
    DESCRIPTOR_NAME,
    ENV_DIR_NAME,
    VENV_DIR_NAME,
    EnvironmentDescriptor,
    EnvironmentManager,
    _cmd_escape,
    _ps_escape,
    _render_cmd,
    _render_posix,
    _render_powershell,
    _sh_escape,
    apply_to_environ,
)

__all__ = [
    "BASE_SET",
    "DESCRIPTOR_NAME",
    "ENV_DIR_NAME",
    "VENV_DIR_NAME",
    "EnvironmentDescriptor",
    "EnvironmentManager",
    "_cmd_escape",
    "_ps_escape",
    "_render_cmd",
    "_render_posix",
    "_render_powershell",
    "_sh_escape",
    "apply_to_environ",
    "subprocess",
]
