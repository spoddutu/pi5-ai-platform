from __future__ import annotations

from enum import StrEnum

from pi5_core.state.machine import TransitionSpec


class PhotoBoothState(StrEnum):
    IDLE = "idle"
    SESSION_OPEN = "session_open"
    AWAITING_POSE_PREFERENCE = "awaiting_pose_preference"
    SHOWING_POSE_GROUPS = "showing_pose_groups"
    AWAITING_READY = "awaiting_ready"
    POSITIONING_X_MARK = "positioning_x_mark"
    CAPTURING = "capturing"
    CHECKING_HEALTH = "checking_health"
    ANALYZING = "analyzing"
    COUNTDOWN_CAPTURE = "countdown_capture"
    SHOWING_QR_SHARE = "showing_qr_share"
    AWAITING_SHARE_CHOICE = "awaiting_share_choice"
    SPEAKING = "speaking"
    RECOVERING_CAMERA = "recovering_camera"
    STOPPED = "stopped"


_TERMINAL = frozenset({PhotoBoothState.STOPPED.value})

_SESSION_ACTIVE = frozenset(
    {
        PhotoBoothState.SESSION_OPEN.value,
        PhotoBoothState.AWAITING_POSE_PREFERENCE.value,
        PhotoBoothState.SHOWING_POSE_GROUPS.value,
        PhotoBoothState.AWAITING_READY.value,
        PhotoBoothState.POSITIONING_X_MARK.value,
        PhotoBoothState.CAPTURING.value,
        PhotoBoothState.CHECKING_HEALTH.value,
        PhotoBoothState.ANALYZING.value,
        PhotoBoothState.COUNTDOWN_CAPTURE.value,
        PhotoBoothState.SHOWING_QR_SHARE.value,
        PhotoBoothState.AWAITING_SHARE_CHOICE.value,
        PhotoBoothState.SPEAKING.value,
        PhotoBoothState.RECOVERING_CAMERA.value,
    }
)


def photobooth_transition_spec() -> TransitionSpec:
    """Allowed Photo Booth Coach multi-turn flow transitions."""
    allowed: dict[str, frozenset[str]] = {
        PhotoBoothState.IDLE.value: frozenset(
            {PhotoBoothState.SESSION_OPEN.value, PhotoBoothState.STOPPED.value}
        ),
        PhotoBoothState.SESSION_OPEN.value: frozenset(
            {
                PhotoBoothState.AWAITING_POSE_PREFERENCE.value,
                PhotoBoothState.POSITIONING_X_MARK.value,
                PhotoBoothState.IDLE.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.AWAITING_POSE_PREFERENCE.value: frozenset(
            {
                PhotoBoothState.SHOWING_POSE_GROUPS.value,
                PhotoBoothState.AWAITING_READY.value,
                PhotoBoothState.POSITIONING_X_MARK.value,
                PhotoBoothState.SPEAKING.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.SHOWING_POSE_GROUPS.value: frozenset(
            {
                PhotoBoothState.AWAITING_READY.value,
                PhotoBoothState.POSITIONING_X_MARK.value,
                PhotoBoothState.SPEAKING.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.AWAITING_READY.value: frozenset(
            {
                PhotoBoothState.POSITIONING_X_MARK.value,
                PhotoBoothState.SPEAKING.value,
                PhotoBoothState.AWAITING_POSE_PREFERENCE.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.POSITIONING_X_MARK.value: frozenset(
            {
                PhotoBoothState.CAPTURING.value,
                PhotoBoothState.CHECKING_HEALTH.value,
                PhotoBoothState.SPEAKING.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.CAPTURING.value: frozenset(
            {
                PhotoBoothState.CHECKING_HEALTH.value,
                PhotoBoothState.COUNTDOWN_CAPTURE.value,
                PhotoBoothState.SHOWING_QR_SHARE.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.CHECKING_HEALTH.value: frozenset(
            {
                PhotoBoothState.ANALYZING.value,
                PhotoBoothState.RECOVERING_CAMERA.value,
                PhotoBoothState.POSITIONING_X_MARK.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.ANALYZING.value: frozenset(
            {
                PhotoBoothState.COUNTDOWN_CAPTURE.value,
                PhotoBoothState.SPEAKING.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.COUNTDOWN_CAPTURE.value: frozenset(
            {
                PhotoBoothState.CAPTURING.value,
                PhotoBoothState.SHOWING_QR_SHARE.value,
                PhotoBoothState.SPEAKING.value,
                PhotoBoothState.IDLE.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.SHOWING_QR_SHARE.value: frozenset(
            {
                PhotoBoothState.AWAITING_SHARE_CHOICE.value,
                PhotoBoothState.POSITIONING_X_MARK.value,
                PhotoBoothState.IDLE.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.AWAITING_SHARE_CHOICE.value: frozenset(
            {
                PhotoBoothState.AWAITING_POSE_PREFERENCE.value,
                PhotoBoothState.POSITIONING_X_MARK.value,
                PhotoBoothState.SHOWING_POSE_GROUPS.value,
                PhotoBoothState.SPEAKING.value,
                PhotoBoothState.IDLE.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
        PhotoBoothState.SPEAKING.value: frozenset(
            _SESSION_ACTIVE | {PhotoBoothState.IDLE.value, PhotoBoothState.STOPPED.value}
        ),
        PhotoBoothState.RECOVERING_CAMERA.value: frozenset(
            {
                PhotoBoothState.POSITIONING_X_MARK.value,
                PhotoBoothState.SPEAKING.value,
                PhotoBoothState.IDLE.value,
                PhotoBoothState.STOPPED.value,
            }
        ),
    }
    return TransitionSpec(
        allowed_transitions=allowed,
        terminal_states=_TERMINAL,
    )