"""Local HTTP bridge for the 7-inch Touch Display 2 kiosk (spec §10).

Serves static assets and exposes coordinator payloads to the browser.

Every touch control POSTs to ``/api/command`` with the same JSON shape as
``publish_ui_intent`` (``intent`` / ``command`` / ``name`` plus fields).
"""

from __future__ import annotations

import json
import logging
import mimetypes
import threading
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from cooking_assistant.display.bridge import CookingDisplayBridge

logger = logging.getLogger(__name__)

DEFAULT_KIOSK_HOST = "127.0.0.1"
DEFAULT_KIOSK_PORT = 8765

KioskCommandCallback = Callable[[dict[str, Any]], None]


@dataclass
class KioskUiStore:
    """Thread-safe holder for the latest ``show_cooking`` payload."""

    _lock: threading.Lock = field(default_factory=threading.Lock)
    _latest_kind: str = "boot"
    _latest_payload: dict[str, Any] = field(default_factory=dict)
    _flow_overlay: dict[str, Any] | None = None

    def update(self, *, kind: str, payload: dict[str, Any]) -> None:
        with self._lock:
            if kind == "flow_state":
                self._flow_overlay = dict(payload)
                return
            self._latest_kind = kind
            self._latest_payload = dict(payload)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data: dict[str, Any] = {
                "kind": self._latest_kind,
                "payload": dict(self._latest_payload),
            }
            if self._flow_overlay is not None:
                data["flow_overlay"] = dict(self._flow_overlay)
            return data


class KioskDisplayBridge(CookingDisplayBridge):
    """Forwards cooking UI to the kiosk store and optional hardware ``inner`` adapter."""

    def __init__(
        self,
        *,
        store: KioskUiStore,
        inner: Any | None = None,
        on_command: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(inner=inner)
        self._store = store
        self._on_command = on_command

    def show_cooking(self, *, kind: str, payload: dict[str, Any]) -> None:
        self._store.update(kind=kind, payload=payload)
        if kind != "flow_state":
            super().show_cooking(kind=kind, payload=payload)

    def forward_display_command(self, command: str) -> None:
        if self._on_command is not None:
            self._on_command(command)


class CookingKioskServer:
    def __init__(
        self,
        *,
        host: str = DEFAULT_KIOSK_HOST,
        port: int = DEFAULT_KIOSK_PORT,
        static_root: Path | None = None,
        store: KioskUiStore | None = None,
        on_command: KioskCommandCallback | None = None,
        dispatch_async: bool = True,
    ) -> None:
        self.host = host
        self.port = port
        self.static_root = static_root or (
            Path(__file__).resolve().parents[2] / "kiosk"
        )
        self.store = store or KioskUiStore()
        self.on_command = on_command
        self.dispatch_async = dispatch_async
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._server is not None:
            return
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
                logger.debug("kiosk %s - %s", self.address_string(), format % args)

            def do_GET(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if path == "/api/health":
                    parent._respond_json(self, {"ok": True})
                    return
                if path == "/api/ui":
                    parent._respond_json(self, parent.store.snapshot())
                    return
                if path in ("", "/"):
                    parent._serve_static(self, "index.html", "text/html; charset=utf-8")
                    return
                if path.startswith("/"):
                    rel = path.lstrip("/")
                    file_path = parent._safe_static(rel)
                    if file_path is None:
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    mime, _ = mimetypes.guess_type(str(file_path))
                    parent._serve_static(
                        self,
                        rel,
                        mime or "application/octet-stream",
                    )
                    return
                self.send_error(HTTPStatus.NOT_FOUND)

            def do_POST(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if path != "/api/command":
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8") or "{}")
                except json.JSONDecodeError:
                    parent._respond_json(
                        self,
                        {"ok": False, "error": "invalid_json"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                if not isinstance(body, dict):
                    parent._respond_json(
                        self,
                        {"ok": False, "error": "body_must_be_object"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                if parent.on_command is not None:
                    payload_copy = dict(body)
                    if parent.dispatch_async:
                        threading.Thread(
                            target=parent._dispatch_command,
                            args=(payload_copy,),
                            name="kiosk-command",
                            daemon=True,
                        ).start()
                    else:
                        parent._dispatch_command(payload_copy)
                parent._respond_json(self, {"ok": True, "command": body})

        server = ThreadingHTTPServer((self.host, self.port), Handler)
        self.port = int(server.server_address[1])
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever,
            name="cooking-kiosk",
            daemon=True,
        )
        self._thread.start()
        logger.info("Cooking kiosk server listening on http://%s:%s", self.host, self.port)

    def _dispatch_command(self, body: dict[str, Any]) -> None:
        try:
            if self.on_command is not None:
                self.on_command(body)
        except Exception:
            logger.exception("kiosk /api/command handler failed")

    def stop(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.shutdown()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _safe_static(self, relative: str) -> Path | None:
        if not relative or ".." in relative.split("/"):
            return None
        root = self.static_root.resolve()
        candidate = (self.static_root / relative).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            return None
        if not candidate.is_file():
            return None
        return candidate

    def _serve_static(
        self,
        handler: BaseHTTPRequestHandler,
        relative: str,
        content_type: str,
    ) -> None:
        file_path = self._safe_static(relative)
        if file_path is None and relative == "index.html":
            handler.send_error(HTTPStatus.NOT_FOUND)
            return
        if file_path is None:
            handler.send_error(HTTPStatus.NOT_FOUND)
            return
        data = file_path.read_bytes()
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    @staticmethod
    def _respond_json(
        handler: BaseHTTPRequestHandler,
        payload: dict[str, Any],
        *,
        status: HTTPStatus = HTTPStatus.OK,
    ) -> None:
        raw = json.dumps(payload).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)