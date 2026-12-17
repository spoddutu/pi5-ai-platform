from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Sequence

from pi5_core.display.adapter import PoseGroupDisplay, QrShareView, XMarkView

DisplayViewKind = Literal["pose_groups", "x_mark", "countdown", "qr_share", "clear"]


@dataclass(frozen=True)
class CapturedDisplayView:
    kind: DisplayViewKind
    payload: dict[str, Any]
    shown_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class MockDisplayAdapter:
    """Records display updates for tests and mock CLI runs."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._views: list[CapturedDisplayView] = []
        self._closed = False

    @property
    def views(self) -> tuple[CapturedDisplayView, ...]:
        with self._lock:
            return tuple(self._views)

    @property
    def is_closed(self) -> bool:
        with self._lock:
            return self._closed

    def _record(self, kind: DisplayViewKind, payload: dict[str, Any]) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("MockDisplayAdapter is closed")
            self._views.append(CapturedDisplayView(kind=kind, payload=payload))

    def show_pose_groups(self, groups: Sequence[PoseGroupDisplay]) -> None:
        self._record(
            "pose_groups",
            {
                "groups": tuple(
                    {
                        "group_id": g.group_id,
                        "title": g.title,
                        "image_paths": g.image_paths,
                        "cues": g.cues,
                    }
                    for g in groups
                )
            },
        )

    def show_x_mark(self, view: XMarkView) -> None:
        self._record(
            "x_mark",
            {"message": view.message, "status": view.status},
        )

    def show_countdown_capture(self, *, step: str, photo_index: int) -> None:
        self._record(
            "countdown",
            {"step": step, "photo_index": photo_index},
        )

    def show_qr_share(self, view: QrShareView) -> None:
        self._record(
            "qr_share",
            {
                "qr_payload": view.qr_payload,
                "share_options": view.share_options,
                "photo_count": view.photo_count,
                "triggers": ("more_photos", "done"),
            },
        )

    def clear(self) -> None:
        self._record("clear", {})

    def close(self) -> None:
        with self._lock:
            self._closed = True