from __future__ import annotations

import urllib.parse
import urllib.request
from queue import Queue

import pytest

from pi5_core.hw.display import LocalWebDisplayAdapter
from photobooth_coach.display.kiosk_html import render_kiosk_page


@pytest.fixture
def display() -> LocalWebDisplayAdapter:
    adapter = LocalWebDisplayAdapter(port=0, html_renderer=render_kiosk_page)
    adapter.start()
    yield adapter
    adapter.close()


def _base_url(adapter: LocalWebDisplayAdapter) -> str:
    assert adapter._server is not None
    host, port = adapter._server.server_address
    return f"http://{host}:{port}"


def test_post_forwards_arbitrary_command(display: LocalWebDisplayAdapter) -> None:
    captured: Queue[str] = Queue()

    display._on_touch_command = captured.put  # noqa: SLF001
    url = _base_url(display)
    body = urllib.parse.urlencode({"command": "style:cartoon"}).encode()
    request = urllib.request.Request(f"{url}/", data=body, method="POST")
    with urllib.request.urlopen(request, timeout=2.0) as response:
        payload = response.read().decode()
    assert '"ok":true' in payload.replace(" ", "")
    assert captured.get_nowait() == "style:cartoon"


def test_preview_html_includes_style_buttons(display: LocalWebDisplayAdapter) -> None:
    display.show_photobooth_preview_share_state(
        {
            "preview_image_url": "http://127.0.0.1:8877/preview.jpg",
            "photo_count": 1,
            "touch_commands": ["style:bw", "done"],
            "variant_count": 0,
            "show_gallery_qr": False,
            "preview_state": {
                "local_styles": ["original", "bw"],
                "cloud_styles": [],
                "show_cloud_toggle": False,
                "cloud_panel_open": False,
                "template_ids": ["classic"],
                "active_style": "original",
                "active_template_id": None,
                "style_backend": "local",
            },
            "cache_bust": 1,
        }
    )
    url = _base_url(display)
    with urllib.request.urlopen(f"{url}/", timeout=2.0) as response:
        html = response.read().decode()
    assert "style:bw" in html
    assert "template:classic" in html
    assert "More photos" in html