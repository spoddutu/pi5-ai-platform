from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from typing import Sequence

from pi5_core.display.adapter import DisplayAdapter, PoseGroupDisplay, QrShareView, XMarkView

logger = logging.getLogger(__name__)


@dataclass
class CookingDisplayBridge:
    """Routes cooking UI payloads through an optional app-level display hook."""

    inner: DisplayAdapter | None = None
    views: list[dict[str, Any]] = field(default_factory=list)
    _closed: bool = False

    def show_cooking(self, *, kind: str, payload: dict[str, Any]) -> None:
        if self._closed:
            raise RuntimeError("CookingDisplayBridge is closed")
        self.views.append({"kind": kind, "payload": dict(payload)})
        logger.debug("Cooking display %s: %s", kind, payload)

    def show_pose_groups(self, groups: Sequence[PoseGroupDisplay]) -> None:
        if self.inner is not None:
            self.inner.show_pose_groups(groups)

    def show_x_mark(self, view: XMarkView) -> None:
        if self.inner is not None:
            self.inner.show_x_mark(view)

    def show_countdown_capture(self, *, step: str, photo_index: int) -> None:
        if self.inner is not None:
            self.inner.show_countdown_capture(step=step, photo_index=photo_index)

    def show_qr_share(self, view: QrShareView) -> None:
        if self.inner is not None:
            self.inner.show_qr_share(view)

    def clear(self) -> None:
        if self.inner is not None:
            self.inner.clear()

    def close(self) -> None:
        self._closed = True
        if self.inner is not None:
            self.inner.close()