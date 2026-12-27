"""Stdin / commands-file REPL for cooking_assistant CLI harness."""

from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path
from typing import Callable, TextIO

from pi5_core.runtime import AppContext
from pi5_core.runtime.bus import InMemoryEventBus

from cooking_assistant.flow import publish_ui_intent
from cooking_assistant.kiosk_server import KioskDisplayBridge
from cooking_assistant.topics import (
    ALL_PUBLISH_UI_INTENTS,
    UI_INTENT_DONE,
    UI_INTENT_HEY_CHEF,
)

logger = logging.getLogger(__name__)

_REPL_EXIT = frozenset({"quit", "exit", "q"})


def format_interactive_catalog_lines() -> list[str]:
    lines = [
        "Interactive commands (one per line; publish_ui_intent + EventBus drain):",
        "",
        "  Meta:",
        "    quit | exit | q     — stop the app",
        f"    done                — stop the app (not {UI_INTENT_DONE!r} intent)",
        "",
        "  Session:",
        f"    {UI_INTENT_HEY_CHEF}",
        "",
        "  Navigation / UI (UI_CMD_*):",
    ]
    for intent in ALL_PUBLISH_UI_INTENTS:
        if intent in (UI_INTENT_HEY_CHEF, UI_INTENT_DONE):
            continue
        lines.append(f"    {intent}")
    lines.append("")
    lines.append("Lines starting with # are ignored.")
    return lines


def print_interactive_catalog() -> None:
    for line in format_interactive_catalog_lines():
        print(line)


def _iter_repl_lines(*, commands_file: Path | None, stdin: TextIO) -> list[str]:
    if commands_file is not None:
        return commands_file.read_text(encoding="utf-8").splitlines()
    return list(stdin)


def run_interactive_repl(
    ctx: AppContext,
    *,
    request_stop: Callable[[str], None],
    is_running: Callable[[], bool],
    commands_file: Path | None = None,
    kiosk_bridge: KioskDisplayBridge | None = None,
    boot_ready: threading.Event | None = None,
    stdin: TextIO | None = None,
) -> None:
    """Read commands and route each line through publish_ui_intent."""
    if boot_ready is not None:
        if not boot_ready.wait(timeout=15.0):
            logger.error("Timed out waiting for cooking flow to boot")
            request_stop("interactive_boot_timeout")
            return

    print_interactive_catalog()

    bus = ctx.bus
    if not isinstance(bus, InMemoryEventBus):
        logger.error("Interactive mode requires InMemoryEventBus")
        request_stop("interactive_unsupported_bus")
        return

    source = stdin if stdin is not None else sys.stdin
    for raw in _iter_repl_lines(commands_file=commands_file, stdin=source):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lower = stripped.lower()
        if lower in _REPL_EXIT or lower == UI_INTENT_DONE:
            request_stop("interactive_complete")
            break

        publish_ui_intent(ctx, lower)
        bus.drain()
        if kiosk_bridge is not None:
            kiosk_bridge.forward_display_command(lower)
        if not is_running():
            break