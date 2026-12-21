from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from photobooth_coach.styling.config import StyleMode

_CLOUD_MODE_PHRASES = (
    "use cloud",
    "cloud mode",
    "more styles",
    "more ai styles",
    "ai styles",
)
_LOCAL_MODE_PHRASES = (
    "local mode",
    "back to local",
    "instant filters",
)

_STYLE_ALIASES: dict[str, tuple[str, ...]] = {
    "original": ("original", "no filter", "normal"),
    "bw": ("bw", "black and white", "black & white", "grayscale", "greyscale"),
    "charcoal": ("charcoal", "sketch", "pencil"),
    "cartoon": ("cartoon",),
    "watercolor": ("watercolor", "water colour"),
    "oil_painting": ("oil painting", "oil paint"),
    "comic": ("comic",),
    "vintage_portrait": ("vintage portrait", "vintage", "sepia portrait"),
}


@dataclass(frozen=True)
class CloudModeVoiceIntent:
    kind: Literal["cloud_mode"] = "cloud_mode"


@dataclass(frozen=True)
class LocalModeVoiceIntent:
    kind: Literal["local_mode"] = "local_mode"


@dataclass(frozen=True)
class StyleVoiceIntent:
    style: str
    kind: Literal["style"] = "style"


@dataclass(frozen=True)
class EditBrighterVoiceIntent:
    kind: Literal["edit_brighter"] = "edit_brighter"


@dataclass(frozen=True)
class EditWarmerVoiceIntent:
    kind: Literal["edit_warmer"] = "edit_warmer"


@dataclass(frozen=True)
class EditRotateVoiceIntent:
    kind: Literal["edit_rotate"] = "edit_rotate"


@dataclass(frozen=True)
class EditFlipVoiceIntent:
    kind: Literal["edit_flip"] = "edit_flip"


@dataclass(frozen=True)
class EditZoomInVoiceIntent:
    kind: Literal["edit_zoom_in"] = "edit_zoom_in"


@dataclass(frozen=True)
class EditResetVoiceIntent:
    kind: Literal["edit_reset"] = "edit_reset"


PreviewVoiceIntent = (
    CloudModeVoiceIntent
    | LocalModeVoiceIntent
    | StyleVoiceIntent
    | EditBrighterVoiceIntent
    | EditWarmerVoiceIntent
    | EditRotateVoiceIntent
    | EditFlipVoiceIntent
    | EditZoomInVoiceIntent
    | EditResetVoiceIntent
)


def parse_preview_voice_intent(text: str | None) -> PreviewVoiceIntent | None:
    if text is None:
        return None
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    if not normalized:
        return None

    for phrase in _CLOUD_MODE_PHRASES:
        if normalized == phrase or phrase in normalized:
            return CloudModeVoiceIntent()

    for phrase in _LOCAL_MODE_PHRASES:
        if normalized == phrase or phrase in normalized:
            return LocalModeVoiceIntent()

    for style_id, aliases in _STYLE_ALIASES.items():
        for alias in aliases:
            if normalized == alias or alias in normalized:
                return StyleVoiceIntent(style=style_id)

    if "reset edits" in normalized or normalized == "reset edit":
        return EditResetVoiceIntent()
    if "brighter" in normalized or "brighten" in normalized:
        return EditBrighterVoiceIntent()
    if "warmer" in normalized or "more warmth" in normalized:
        return EditWarmerVoiceIntent()
    if "rotate" in normalized:
        return EditRotateVoiceIntent()
    if "flip" in normalized:
        return EditFlipVoiceIntent()
    if "zoom in" in normalized or normalized == "zoom":
        return EditZoomInVoiceIntent()

    return None


def cloud_mode_override_from_intent(intent: PreviewVoiceIntent) -> StyleMode | None:
    if isinstance(intent, CloudModeVoiceIntent):
        return "cloud"
    if isinstance(intent, LocalModeVoiceIntent):
        return "local"
    return None