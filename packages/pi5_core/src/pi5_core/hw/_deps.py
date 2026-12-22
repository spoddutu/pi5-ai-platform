from __future__ import annotations

import importlib
from typing import Any


class HwDependencyError(ImportError):
    """Raised when a Pi-only optional dependency is not installed."""


_PORTAUDIO_APT_HINT = (
    "Install PortAudio system libraries: sudo apt install -y libportaudio2 portaudio19-dev"
)


def require_module(name: str, *, install_hint: str) -> Any:
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise HwDependencyError(
            f"Optional dependency '{name}' is not available. {install_hint}"
        ) from exc


def require_sounddevice(*, install_hint: str) -> Any:
    """Import sounddevice; PortAudio missing at runtime raises OSError, not ImportError."""
    try:
        return importlib.import_module("sounddevice")
    except ImportError as exc:
        raise HwDependencyError(
            f"Optional dependency 'sounddevice' is not available. {install_hint}"
        ) from exc
    except OSError as exc:
        raise HwDependencyError(
            "PortAudio is not available for sounddevice. "
            f"{_PORTAUDIO_APT_HINT}. Original error: {exc}"
        ) from exc