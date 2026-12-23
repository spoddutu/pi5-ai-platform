from __future__ import annotations

import re
from dataclasses import dataclass

from photobooth_coach.styling.config import StyleMode

_STYLE_RE = re.compile(r"^style:(?P<style>[a-z0-9_-]+)(?:\s+(?P<flags>.+))?$")
_MODE_RE = re.compile(r"^mode:(?P<mode>auto|cloud|local)$")
_TEMPLATE_RE = re.compile(r"^template:(?P<template_id>[a-z0-9_-]+)$")
_INTENT_RE = re.compile(r"^intent:(?P<intent>yes|no|ready|more_time)$")


@dataclass(frozen=True)
class StyleCommand:
    style: str
    mode_override: StyleMode | None = None


@dataclass(frozen=True)
class ModeCommand:
    mode: StyleMode


@dataclass(frozen=True)
class TemplateCommand:
    template_id: str


@dataclass(frozen=True)
class EditAdjustCommand:
    setting: str
    value: float


@dataclass(frozen=True)
class EditActionCommand:
    action: str


@dataclass(frozen=True)
class SaveVariantCommand:
    kind: str = "save_variant"


@dataclass(frozen=True)
class MorePhotosCommand:
    kind: str = "more_photos"


@dataclass(frozen=True)
class DoneCommand:
    kind: str = "done"


@dataclass(frozen=True)
class FlowIntentCommand:
    intent: str


BoothCommand = (
    StyleCommand
    | ModeCommand
    | TemplateCommand
    | EditAdjustCommand
    | EditActionCommand
    | SaveVariantCommand
    | MorePhotosCommand
    | DoneCommand
    | FlowIntentCommand
)


def parse_flow_intent_command(text: str | None) -> FlowIntentCommand | None:
    if text is None:
        return None
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    match = _INTENT_RE.match(normalized)
    if match:
        return FlowIntentCommand(intent=match.group("intent"))
    return None


def parse_booth_command(text: str | None) -> BoothCommand | None:
    if text is None:
        return None
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    if not normalized:
        return None

    intent_command = parse_flow_intent_command(normalized)
    if intent_command is not None:
        return intent_command

    mode_match = _MODE_RE.match(normalized)
    if mode_match:
        return ModeCommand(mode=mode_match.group("mode"))  # type: ignore[arg-type]

    template_match = _TEMPLATE_RE.match(normalized)
    if template_match:
        return TemplateCommand(template_id=template_match.group("template_id"))

    style_match = _STYLE_RE.match(normalized)
    if style_match:
        flags = style_match.group("flags") or ""
        mode_override: StyleMode | None = None
        if "--cloud" in flags.split():
            mode_override = "cloud"
        elif "--local" in flags.split():
            mode_override = "local"
        return StyleCommand(
            style=style_match.group("style"),
            mode_override=mode_override,
        )

    if normalized.startswith("style "):
        parts = normalized.split()
        style_name = parts[1]
        mode_override = None
        if "--cloud" in parts:
            mode_override = "cloud"
        elif "--local" in parts:
            mode_override = "local"
        return StyleCommand(style=style_name, mode_override=mode_override)

    if normalized in ("more_photos", "more photos"):
        return MorePhotosCommand()
    if normalized == "done":
        return DoneCommand()
    if normalized == "save_variant":
        return SaveVariantCommand()

    if normalized.startswith("edit:"):
        parts = normalized.split(":")
        if len(parts) == 2 and parts[1] == "auto":
            return EditActionCommand(action="auto")
        if len(parts) == 2 and parts[1] == "reset":
            return EditActionCommand(action="reset")
        if len(parts) == 3 and parts[1] == "rotate" and parts[2] == "90":
            return EditActionCommand(action="rotate_90")
        if len(parts) == 3 and parts[1] == "flip" and parts[2] == "h":
            return EditActionCommand(action="flip_h")
        if len(parts) == 3:
            setting = parts[1]
            if setting in ("brightness", "contrast", "saturation", "warmth", "zoom"):
                try:
                    return EditAdjustCommand(setting=setting, value=float(parts[2]))
                except ValueError:
                    return None

    return None