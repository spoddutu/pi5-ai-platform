"""Optional Raspberry Pi 5 hardware adapters (lazy-loaded; safe to import on macOS)."""

from pi5_core.hw.factory import AdapterBundle, HardwareMode, create_adapters

__all__ = [
    "AdapterBundle",
    "HardwareMode",
    "create_adapters",
]