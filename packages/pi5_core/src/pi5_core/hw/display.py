from __future__ import annotations

import html
import json
import mimetypes
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote

from pi5_core.display.adapter import PoseGroupDisplay, QrShareView, XMarkView

TouchCommandCallback = Callable[[str], None]
HtmlRenderer = Callable[[str, dict[str, Any]], str]


@dataclass
class _DisplayState:
    kind: str = "clear"
    payload: dict[str, Any] = field(default_factory=dict)


class LocalWebDisplayAdapter:
    """Kiosk-style local HTTP display with touch-style command buttons."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        on_touch_command: TouchCommandCallback | None = None,
        poses_dir: Path | str | None = None,
        html_renderer: HtmlRenderer | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._on_touch_command = on_touch_command
        self._poses_dir = Path(poses_dir).expanduser() if poses_dir else None
        self._html_renderer = html_renderer
        self._lock = threading.RLock()
        self._state = _DisplayState()
        self._closed = False
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def set_html_renderer(self, renderer: HtmlRenderer | None) -> None:
        with self._lock:
            self._html_renderer = renderer

    def set_poses_dir(self, poses_dir: Path | str | None) -> None:
        with self._lock:
            self._poses_dir = Path(poses_dir).expanduser() if poses_dir else None

    def start(self) -> None:
        """Start the HTTP server before the first ``show_*`` call."""
        with self._lock:
            self._ensure_started_locked()

    def show_pose_groups(self, groups: Sequence[PoseGroupDisplay]) -> None:
        with self._lock:
            self._ensure_started_locked()
            self._state = _DisplayState(
                kind="pose_groups",
                payload={
                    "groups": [
                        {
                            "group_id": g.group_id,
                            "title": g.title,
                            "image_paths": list(g.image_paths),
                            "cues": list(g.cues),
                        }
                        for g in groups
                    ]
                },
            )

    def show_voice_prompt(
        self,
        *,
        title: str,
        subtitle: str,
        buttons: Sequence[tuple[str, str]],
    ) -> None:
        with self._lock:
            self._ensure_started_locked()
            self._state = _DisplayState(
                kind="voice_prompt",
                payload={
                    "title": title,
                    "subtitle": subtitle,
                    "buttons": list(buttons),
                },
            )

    def show_photobooth_preview_share_state(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self._ensure_started_locked()
            self._state = _DisplayState(kind="photobooth_preview", payload=dict(payload))

    def show_x_mark(self, view: XMarkView) -> None:
        with self._lock:
            self._ensure_started_locked()
            self._state = _DisplayState(
                kind="x_mark",
                payload={"message": view.message, "status": view.status},
            )

    def show_countdown_capture(self, *, step: str, photo_index: int) -> None:
        with self._lock:
            self._ensure_started_locked()
            self._state = _DisplayState(
                kind="countdown",
                payload={"step": step, "photo_index": photo_index},
            )

    def show_qr_share(self, view: QrShareView) -> None:
        with self._lock:
            self._ensure_started_locked()
            self._state = _DisplayState(
                kind="qr_share",
                payload={
                    "qr_payload": view.qr_payload,
                    "share_options": list(view.share_options),
                    "photo_count": view.photo_count,
                },
            )

    def clear(self) -> None:
        with self._lock:
            self._state = _DisplayState(kind="clear", payload={})

    def close(self) -> None:
        with self._lock:
            self._closed = True
            server = self._server
            self._server = None
        if server is not None:
            server.shutdown()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _ensure_started_locked(self) -> None:
        if self._closed:
            raise RuntimeError("LocalWebDisplayAdapter is closed")
        if self._server is not None:
            return

        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
                del format, args

            def do_GET(self) -> None:  # noqa: N802
                if self.path.startswith("/state"):
                    self._respond_json(parent._snapshot())
                    return
                if self.path.startswith("/poses/"):
                    self._serve_pose_asset()
                    return
                if self.path == "/" or self.path.startswith("/?"):
                    self._respond_html(parent._render_html())
                    return
                self.send_error(HTTPStatus.NOT_FOUND)

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode("utf-8") if length else ""
                params = parse_qs(body)
                command = (params.get("command") or [""])[0].strip()
                if command and parent._on_touch_command is not None:
                    parent._on_touch_command(command)
                self._respond_json({"ok": True, "command": command})

            def _serve_pose_asset(self) -> None:
                root = parent._poses_dir
                if root is None or not root.is_dir():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                rel = unquote(self.path[len("/poses/") :])
                if not rel or ".." in rel.replace("\\", "/"):
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                file_path = (root / rel).resolve()
                try:
                    file_path.relative_to(root.resolve())
                except ValueError:
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                if not file_path.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                data = file_path.read_bytes()
                mime, _ = mimetypes.guess_type(str(file_path))
                if mime is None:
                    mime = "application/octet-stream"
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _respond_json(self, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _respond_html(self, page: str) -> None:
                raw = page.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = ThreadingHTTPServer((self._host, self._port), Handler)
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever,
            name="local-web-display",
            daemon=True,
        )
        self._thread.start()

    def _snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {"kind": self._state.kind, "payload": dict(self._state.payload)}

    def _render_html(self) -> str:
        snap = self._snapshot()
        kind = snap["kind"]
        payload = snap["payload"]
        renderer = self._html_renderer
        if renderer is not None:
            return renderer(kind, payload)

        body = "<p>Waiting for booth…</p>"
        if kind == "pose_groups":
            items = []
            for group in payload.get("groups", []):
                title = html.escape(str(group.get("title", "")))
                items.append(f"<li><strong>{title}</strong></li>")
            body = "<h1>Pose groups</h1><ul>" + "".join(items) + "</ul>"
        elif kind == "x_mark":
            message = html.escape(str(payload.get("message", "")))
            status = html.escape(str(payload.get("status", "")))
            body = f"<h1>Camera</h1><p>{message}</p><p><em>{status}</em></p>"
        elif kind == "countdown":
            step = html.escape(str(payload.get("step", "")))
            idx = html.escape(str(payload.get("photo_index", "")))
            body = f"<h1>Photo {idx}</h1><p class='countdown'>{step}</p>"
        elif kind == "qr_share":
            qr_payload = html.escape(str(payload.get("qr_payload", "")))
            count = html.escape(str(payload.get("photo_count", "")))
            body = (
                f"<h1>Share photos ({count})</h1>"
                f"<p>QR payload: <code>{qr_payload}</code></p>"
                "<form method='POST'>"
                "<button name='command' value='more_photos'>More Photos</button>"
                "<button name='command' value='done'>Done</button>"
                "</form>"
            )

        return f"""<!DOCTYPE html>
<html><head>
<meta charset="utf-8"/>
<meta http-equiv="refresh" content="1"/>
<title>Photo Booth</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 2rem; }}
.countdown {{ font-size: 4rem; }}
button {{ font-size: 1.5rem; margin: 0.5rem; padding: 0.75rem 1.25rem; }}
</style>
</head><body>{body}</body></html>"""