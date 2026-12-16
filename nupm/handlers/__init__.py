"""Package handler registry for all domains in the Novium software stack."""

from __future__ import annotations

from .base import PackageHandler
from .cabi_handler import CAbiHandler
from .crate_handler import CrateHandler
from .dataset_handler import DatasetHandler
from .hardware_handler import HardwareHandler
from .lang_handler import LangHandler
from .model_handler import ModelHandler
from .python_handler import PythonHandler
from .skill_handler import SkillHandler
from .winget_handler import WingetHandler

_HANDLERS: dict[str, PackageHandler] = {
    "lang": LangHandler(),
    "cabi": CAbiHandler(),
    "model": ModelHandler(),
    "dataset": DatasetHandler(),
    "crate": CrateHandler(),
    "python": PythonHandler(),
    "skill": SkillHandler(),
    "hardware": HardwareHandler(),
    "winget": WingetHandler(),
}


def get_handler(kind: str) -> PackageHandler:
    """Get the appropriate domain handler, defaulting to LangHandler if unknown."""
    return _HANDLERS.get(kind.lower(), _HANDLERS["lang"])


def registered_handlers() -> dict[str, PackageHandler]:
    return dict(_HANDLERS)
