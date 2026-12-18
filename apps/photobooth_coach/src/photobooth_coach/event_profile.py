from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

SttMode = Literal["auto", "cloud", "local"]
StyleMode = Literal["auto", "cloud", "local"]

_BOOL_KEYS = frozenset({"allow_cloud_stt", "allow_cloud_style"})
_STR_KEYS = frozenset({"event_name", "stt_mode", "style_mode"})


@dataclass
class EventPolicy:
    """Per-event authoritative cloud/STT routing locks."""

    event_name: str = "default"
    allow_cloud_stt: bool = True
    allow_cloud_style: bool = False
    stt_mode: SttMode = "auto"
    style_mode: StyleMode = "local"

    def with_cloud_locks_enforced(self) -> EventPolicy:
        """Return a copy with modes forced local when cloud is disallowed."""
        stt_mode: SttMode = self.stt_mode
        style_mode: StyleMode = self.style_mode
        if not self.allow_cloud_stt:
            stt_mode = "local"
        if not self.allow_cloud_style:
            style_mode = "local"
        if stt_mode == self.stt_mode and style_mode == self.style_mode:
            return self
        return replace(self, stt_mode=stt_mode, style_mode=style_mode)


class EventProfileError(ValueError):
    """Raised when event_profile.json is missing, invalid, or malformed."""


def _expect_mapping(data: Any, *, context: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise EventProfileError(f"{context} must be a JSON object, got {type(data).__name__}")
    return data


def _parse_bool(value: Any, *, field: str) -> bool:
    if isinstance(value, bool):
        return value
    raise EventProfileError(f"{field} must be a boolean, got {value!r}")


def _parse_mode(value: Any, *, field: str, allowed: frozenset[str]) -> str:
    if not isinstance(value, str):
        raise EventProfileError(f"{field} must be a string, got {value!r}")
    normalized = value.strip().lower()
    if normalized not in allowed:
        raise EventProfileError(
            f"{field} must be one of {sorted(allowed)}, got {value!r}"
        )
    return normalized


def load_event_policy_from_json(path: Path) -> EventPolicy:
    """Load EventPolicy from event_profile.json; validates types strictly."""
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise EventProfileError(f"Unable to read event profile {path}: {exc}") from exc

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise EventProfileError(f"Malformed JSON in event profile {path}: {exc}") from exc

    data = _expect_mapping(parsed, context=f"Root of {path}")

    unknown = set(data.keys()) - _BOOL_KEYS - _STR_KEYS
    if unknown:
        raise EventProfileError(
            f"Unknown keys in event profile {path}: {sorted(unknown)}"
        )

    kwargs: dict[str, Any] = {}
    if "event_name" in data:
        name = data["event_name"]
        if not isinstance(name, str) or not name.strip():
            raise EventProfileError("event_name must be a non-empty string")
        kwargs["event_name"] = name.strip()
    if "allow_cloud_stt" in data:
        kwargs["allow_cloud_stt"] = _parse_bool(data["allow_cloud_stt"], field="allow_cloud_stt")
    if "allow_cloud_style" in data:
        kwargs["allow_cloud_style"] = _parse_bool(
            data["allow_cloud_style"],
            field="allow_cloud_style",
        )
    if "stt_mode" in data:
        kwargs["stt_mode"] = _parse_mode(
            data["stt_mode"],
            field="stt_mode",
            allowed=frozenset({"auto", "cloud", "local"}),
        )
    if "style_mode" in data:
        kwargs["style_mode"] = _parse_mode(
            data["style_mode"],
            field="style_mode",
            allowed=frozenset({"auto", "cloud", "local"}),
        )

    return EventPolicy(**kwargs).with_cloud_locks_enforced()


def resolve_event_policy(
    *,
    profile_path: Path | None = None,
    disable_cloud_style: bool = False,
    disable_cloud_stt: bool = False,
    cli_stt_mode: SttMode | None = None,
    cli_style_mode: StyleMode | None = None,
) -> EventPolicy:
    """Merge optional JSON profile with CLI overrides (disable flags win)."""
    if profile_path is not None:
        policy = load_event_policy_from_json(profile_path)
    else:
        policy = EventPolicy()

    if disable_cloud_stt:
        policy = replace(policy, allow_cloud_stt=False)
    if disable_cloud_style:
        policy = replace(policy, allow_cloud_style=False)
    if cli_stt_mode is not None:
        policy = replace(policy, stt_mode=cli_stt_mode)
    if cli_style_mode is not None:
        policy = replace(policy, style_mode=cli_style_mode)

    return policy.with_cloud_locks_enforced()