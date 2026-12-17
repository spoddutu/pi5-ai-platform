from __future__ import annotations

from enum import StrEnum

from pi5_core.state.machine import TransitionSpec


class PhotoBoothState(StrEnum):
    IDLE = "idle"
    CAPTURING = "capturing"
    CHECKING_HEALTH = "checking_health"
    ANALYZING = "analyzing"
    SPEAKING = "speaking"
    RECOVERING_CAMERA = "recovering_camera"
    STOPPED = "stopped"


_TERMINAL = frozenset({PhotoBoothState.STOPPED.value})


def photobooth_transition_spec() -> TransitionSpec:
    """Allowed Photo Booth Coach flow transitions."""
    allowed: dict[str, frozenset[str]] = {
        PhotoBoothState.IDLE.value: frozenset(
            {PhotoBoothState.CAPTURING.value, PhotoBoothState.STOPPED.value}
        ),
        PhotoBoothState.CAPTURING.value: frozenset(
            {PhotoBoothState.CHECKING_HEALTH.value, PhotoBoothState.STOPPED.value}
        ),
        PhotoBoothState.CHECKING_HEALTH.value: frozenset(
            {
                PhotoBoothState.ANALYZING.value,
                PhotoBoothState.RECOVERING_CAMERA.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.ANALYZING.value: frozenset(
            {PhotoBoothState.SPEAKING.value, PhotoBoothState.STOPPED.value}
        ),
        PhotoBoothState.SPEAKING.value: frozenset(
            {PhotoBoothState.IDLE.value, PhotoBoothState.STOPPED.value}
        ),
        PhotoBoothState.RECOVERING_CAMERA.value: frozenset(
            {PhotoBoothState.IDLE.value, PhotoBoothState.STOPPED.value}
        ),
    }
    return TransitionSpec(
        allowed_transitions=allowed,
        terminal_states=_TERMINAL,
    )