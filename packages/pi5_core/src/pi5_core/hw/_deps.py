from __future__ import annotations

import importlib
from typing import Any


class HwDependencyError(ImportError):
    """Raised when a Pi-only optional dependency is not installed."""


def require_module(name: str, *, install_hint: str) -> Any:
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise HwDependencyError(
            f"Optional dependency '{name}' is not available. {install_hint}"
        ) from exc