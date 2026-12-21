from __future__ import annotations

import html
import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from photobooth_coach.gallery import DEFAULT_GALLERY_ROOT, SessionGallery

TouchCommandCallback = Callable[[str], None]


class GalleryServer:
    """Minimal stdlib server for session galleries and kiosk preview URLs."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8877,
        base_url: str | None = None,
        gallery_root: Path | None = None,
        on_command: TouchCommandCallback | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.base_url = (base_url or f"http://{host}:{port}").rstrip("/")
        self.gallery_root = gallery_root or DEFAULT_GALLERY_ROOT
        self.on_command = on_command
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._server is not None:
            return
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
                del format, args

            def do_GET(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if path == "/booth":
                    self._respond_html(parent._render_booth_html())
                    return
                if path.startswith("/s/"):
                    parent._handle_session_get(self, path)
                    return
                if path.startswith("/files/"):
                    parent._handle_file_get(self, path)
                    return
                self.send_error(HTTPStatus.NOT_FOUND)

            def do_POST(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if "/command" in path and path.startswith("/s/"):
                    parent._handle_command_post(self, path)
                    return
                self.send_error(HTTPStatus.NOT_FOUND)

            def _respond_html(self, page: str) -> None:
                raw = page.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = ThreadingHTTPServer((self.host, self.port), Handler)
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever,
            name="photobooth-gallery",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.shutdown()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _gallery_for(self, session_id: str) -> SessionGallery:
        return SessionGallery(session_id, base_url=self.base_url, root=self.gallery_root)

    def _safe_path_under(self, root: Path, relative: str) -> Path | None:
        if not relative or relative.startswith("/") or ".." in relative:
            return None
        candidate = (root / relative).resolve()
        try:
            candidate.relative_to(root.resolve())
        except ValueError:
            return None
        return candidate

    def _handle_session_get(self, handler: BaseHTTPRequestHandler, path: str) -> None:
        parts = [p for p in path.split("/") if p]
        if len(parts) < 2:
            handler.send_error(HTTPStatus.NOT_FOUND)
            return
        session_id = unquote(parts[1])
        gallery = self._gallery_for(session_id)
        if len(parts) >= 3 and parts[2] == "download-all":
            data = gallery.create_zip_bytes()
            handler.send_response(HTTPStatus.OK)
            handler.send_header("Content-Type", "application/zip")
            handler.send_header(
                "Content-Disposition",
                f'attachment; filename="{session_id}-gallery.zip"',
            )
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
            return
        if len(parts) >= 4 and parts[2] == "preview" and parts[3] == "current.jpg":
            preview = gallery.preview_image_path
            if not preview.is_file():
                handler.send_error(HTTPStatus.NOT_FOUND)
                return
            data = preview.read_bytes()
            handler.send_response(HTTPStatus.OK)
            handler.send_header("Content-Type", "image/jpeg")
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
            return
        handler._respond_html(self._render_gallery_html(gallery))  # type: ignore[attr-defined]

    def _handle_file_get(self, handler: BaseHTTPRequestHandler, path: str) -> None:
        raw_name = unquote(path.removeprefix("/files/"))
        session_part, sep, remainder = raw_name.partition("/")
        if not sep or not session_part:
            handler.send_error(HTTPStatus.BAD_REQUEST)
            return
        session_root = (self.gallery_root / session_part).resolve()
        try:
            session_root.relative_to(self.gallery_root.resolve())
        except ValueError:
            handler.send_error(HTTPStatus.FORBIDDEN)
            return
        resolved = self._safe_path_under(session_root, remainder)
        if resolved is None or not resolved.is_file():
            handler.send_error(HTTPStatus.NOT_FOUND)
            return
        data = resolved.read_bytes()
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", "application/octet-stream")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def _handle_command_post(self, handler: BaseHTTPRequestHandler, path: str) -> None:
        parts = [p for p in path.split("/") if p]
        if len(parts) < 3:
            handler.send_error(HTTPStatus.NOT_FOUND)
            return
        session_id = unquote(parts[1])
        length = int(handler.headers.get("Content-Length", "0"))
        body = handler.rfile.read(length).decode("utf-8") if length else ""
        params = parse_qs(body)
        command = (params.get("command") or [""])[0]
        if command and self.on_command is not None:
            self.on_command(command)
        payload = {"ok": True, "session_id": session_id, "command": command}
        raw = json.dumps(payload).encode("utf-8")
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)

    def _render_gallery_html(self, gallery: SessionGallery) -> str:
        manifest = gallery.load_manifest()
        items_html = []
        for item in manifest.items:
            file_url = (
                f"/files/{html.escape(gallery.session_id)}/exports/"
                f"{html.escape(item.export_filename)}"
            )
            items_html.append(
                f"<li><a href='{file_url}'>{html.escape(item.export_filename)}</a></li>"
            )
        preview_url = f"/s/{html.escape(gallery.session_id)}/preview/current.jpg"
        zip_url = f"/s/{html.escape(gallery.session_id)}/download-all"
        return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/><title>Gallery {html.escape(gallery.session_id)}</title></head>
<body>
<h1>Session {html.escape(gallery.session_id)}</h1>
<p><img src="{preview_url}" alt="preview" style="max-width:100%"/></p>
<p><a href="{zip_url}">Download all</a></p>
<ul>{''.join(items_html)}</ul>
</body></html>"""

    def _render_booth_html(self) -> str:
        return """<!DOCTYPE html>
<html><head><meta charset="utf-8"/><meta http-equiv="refresh" content="2"/>
<title>Booth preview</title></head>
<body><h1>Booth</h1><p>Use /s/&lt;session_id&gt;/preview/current.jpg for live preview.</p>
</body></html>"""