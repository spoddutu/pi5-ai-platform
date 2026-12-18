from __future__ import annotations

import re
from dataclasses import dataclass

from photobooth_coach.styling.config import StyleMode

_STYLE_RE = re.compile(r"^style:(?P<style>[a-z0-9_-]+)(?:\s+(?P<flags>.+))?$")
_MODE_RE = re.compile(r"^mode:(?P<mode>auto|cloud|local)$")
_TEMPLATE_RE = re.compile(r"^template:(?P<template_id>[a-z0-9_-]+)$")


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


BoothCommand = StyleCommand | ModeCommand | TemplateCommand


def parse_booth_command(text: str | None) -> BoothCommand | None:
    if text is None:
        return None
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    if not normalized:
        return None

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

    return None