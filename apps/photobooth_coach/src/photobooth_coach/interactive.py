from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Callable, Iterable, Iterator

from pi5_core.runtime import AppContext

from photobooth_coach.display.preview_share import (
    build_preview_ui_state,
    format_preview_ui_lines,
    touch_commands_for_preview,
)
from photobooth_coach.flow import PhotoBoothCoachFlow
from photobooth_coach.styling.commands import parse_booth_command

logger = logging.getLogger(__name__)

LineSource = Iterable[str]
RequestStopFn = Callable[[str], None]


def iter_command_lines(*, commands_file: Path | None) -> Iterator[str]:
    if commands_file is not None:
        text = commands_file.read_text(encoding="utf-8")
        for line in text.splitlines():
            yield line
        return
    for line in sys.stdin:
        yield line.rstrip("\n")


def format_interactive_catalog_lines(flow: PhotoBoothCoachFlow) -> list[str]:
    template_ids = flow._template_ids()
    allow_cloud = flow._event_policy.allow_cloud_style
    ui_state = build_preview_ui_state(
        allow_cloud_style=allow_cloud,
        cloud_panel_open=flow._cloud_style_panel_open,
        template_ids=template_ids,
        active_style=flow._active_style,
        active_template_id=flow._active_template_id,
        style_backend=flow._style_backend_label(),
    )
    lines = list(format_preview_ui_lines(ui_state))
    commands = touch_commands_for_preview(
        allow_cloud_style=allow_cloud,
        cloud_panel_open=flow._cloud_style_panel_open,
        template_ids=template_ids,
    )
    lines.append("  Commands (stdin):")
    for command in commands:
        lines.append(f"    {command}")
    return lines


def print_interactive_catalog(flow: PhotoBoothCoachFlow) -> None:
    for line in format_interactive_catalog_lines(flow):
        print(line)


def run_interactive_session(
    flow: PhotoBoothCoachFlow,
    ctx: AppContext,
    *,
    commands_file: Path | None = None,
    request_stop: RequestStopFn | None = None,
) -> None:
    """Capture an initial shot, then dispatch booth commands until ``done`` or EOF."""
    flow.prepare_interactive_session(ctx)
    if not flow.capture_interactive_shot(ctx):
        logger.error("Interactive mode: initial capture failed")
        if request_stop is not None:
            request_stop("interactive_capture_failed")
        return

    print_interactive_catalog(flow)

    for line in iter_command_lines(commands_file=commands_file):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower() == "done":
            break

        outcome = flow.dispatch_interactive_line(ctx, stripped)
        if outcome == "more_photos":
            if not flow.capture_interactive_shot(ctx):
                logger.error("Interactive mode: capture failed after more_photos")
                break
            print_interactive_catalog(flow)
            continue
        if outcome == "done":
            break
        if parse_booth_command(stripped) is None:
            logger.warning("Unrecognized interactive command: %r", stripped)

    gallery = flow._session_gallery
    if gallery is not None:
        summary = gallery.to_summary()
        print(
            f"session_id={summary['session_id']} "
            f"gallery_url={summary['gallery_url']} "
            f"variant_count={summary['variant_count']}"
        )

    if request_stop is not None:
        request_stop("interactive_complete")