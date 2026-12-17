from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence


@dataclass(frozen=True)
class PoseGroupDisplay:
    group_id: str
    title: str
    image_paths: tuple[str, ...]
    cues: tuple[str | None, ...]


@dataclass(frozen=True)
class XMarkView:
    message: str
    status: str


@dataclass(frozen=True)
class QrShareView:
    qr_payload: str
    share_options: tuple[str, ...]
    photo_count: int


class DisplayAdapter(Protocol):
    """App-level UI surface (touch display, iPad stand, etc.)."""

    def show_pose_groups(self, groups: Sequence[PoseGroupDisplay]) -> None:
        ...

    def show_x_mark(self, view: XMarkView) -> None:
        ...

    def show_countdown_capture(self, *, step: str, photo_index: int) -> None:
        ...

    def show_qr_share(self, view: QrShareView) -> None:
        ...

    def clear(self) -> None:
        ...

    def close(self) -> None:
        ...