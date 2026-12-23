from __future__ import annotations

import html
import time
from typing import Any, Mapping, Sequence


def preview_view_to_payload(view: object) -> dict[str, Any]:
    """Serialize ``PhotoboothPreviewShareView`` for the local web display."""
    from photobooth_coach.display.preview_share import PhotoboothPreviewShareView

    if not isinstance(view, PhotoboothPreviewShareView):
        raise TypeError("expected PhotoboothPreviewShareView")
    ps = view.preview_state
    return {
        "preview_image_url": view.preview_image_url,
        "photo_count": view.photo_count,
        "touch_commands": list(view.touch_commands),
        "variant_count": view.variant_count,
        "show_gallery_qr": view.show_gallery_qr,
        "qr_payload": view.qr_payload,
        "gallery_url": view.gallery_url,
        "preview_state": {
            "local_styles": list(ps.local_styles),
            "cloud_styles": list(ps.cloud_styles),
            "show_cloud_toggle": ps.show_cloud_toggle,
            "cloud_panel_open": ps.cloud_panel_open,
            "template_ids": list(ps.template_ids),
            "active_style": ps.active_style,
            "active_template_id": ps.active_template_id,
            "style_backend": str(ps.style_backend),
        },
        "cache_bust": int(time.time() * 1000),
    }


def render_kiosk_page(kind: str, payload: Mapping[str, Any]) -> str:
    """Build fullscreen-friendly booth HTML for ``LocalWebDisplayAdapter``."""
    if kind == "photobooth_preview":
        body = _render_preview_body(payload)
    elif kind == "pose_groups":
        body = _render_pose_groups_body(payload)
    elif kind == "voice_prompt":
        body = _render_voice_prompt_body(payload)
    elif kind == "x_mark":
        message = html.escape(str(payload.get("message", "")))
        status = html.escape(str(payload.get("status", "")))
        body = f"<h1>Camera</h1><p class='lead'>{message}</p><p><em>{status}</em></p>"
    elif kind == "countdown":
        step = html.escape(str(payload.get("step", "")))
        idx = html.escape(str(payload.get("photo_index", "")))
        body = f"<h1>Photo {idx}</h1><p class='countdown'>{step}</p>"
    elif kind == "qr_share":
        body = _render_qr_share_fallback(payload)
    elif kind == "clear":
        body = "<p class='lead'>Waiting for booth…</p>"
    else:
        body = "<p class='lead'>Waiting for booth…</p>"

    return f"""<!DOCTYPE html>
<html><head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<meta http-equiv="refresh" content="1"/>
<title>Photo Booth</title>
<style>
body {{
  font-family: system-ui, sans-serif;
  margin: 1rem;
  max-width: 720px;
}}
.lead {{ font-size: 1.25rem; }}
.countdown {{ font-size: 4rem; margin: 2rem 0; }}
.preview-img {{
  max-width: 100%;
  border-radius: 8px;
  border: 1px solid #ccc;
}}
.chip-row {{ display: flex; flex-wrap: wrap; gap: 0.5rem; margin: 0.75rem 0; }}
.chip {{
  font-size: 1rem;
  padding: 0.5rem 0.75rem;
  border-radius: 999px;
  border: 2px solid #444;
  background: #f5f5f5;
  cursor: pointer;
}}
.chip.active {{ background: #2563eb; color: #fff; border-color: #1d4ed8; }}
.section {{ margin: 1rem 0; }}
.pose-grid {{ display: flex; flex-wrap: wrap; gap: 0.75rem; }}
.pose-card {{ max-width: 140px; }}
.pose-card img {{ width: 100%; border-radius: 6px; }}
button, .chip {{ touch-action: manipulation; min-height: 44px; }}
.actions {{ margin-top: 1rem; display: flex; flex-wrap: wrap; gap: 0.5rem; }}
.actions button {{
  font-size: 1.25rem;
  padding: 0.75rem 1.25rem;
  border-radius: 8px;
}}
</style>
</head><body>{body}</body></html>"""


def _command_button(label: str, command: str, *, active: bool = False) -> str:
    safe_label = html.escape(label)
    safe_cmd = html.escape(command, quote=True)
    cls = "chip active" if active else "chip"
    return (
        f"<button class='{cls}' type='submit' name='command' value='{safe_cmd}'>"
        f"{safe_label}</button>"
    )


def _post_form(inner: str) -> str:
    return f"<form method='POST' class='touch-form'>{inner}</form>"


def _style_label(style_id: str) -> str:
    return style_id.replace("_", " ").title()


def _render_preview_body(payload: Mapping[str, Any]) -> str:
    ps = payload.get("preview_state") or {}
    active_style = str(ps.get("active_style", ""))
    active_template = ps.get("active_template_id")
    preview_url = payload.get("preview_image_url")
    cache_bust = payload.get("cache_bust", "")
    img_html = ""
    if preview_url:
        url = html.escape(f"{preview_url}?t={cache_bust}", quote=True)
        img_html = f"<img class='preview-img' src='{url}' alt='Preview'/>"

    chips: list[str] = []
    for style_id in ps.get("local_styles") or []:
        sid = str(style_id)
        chips.append(
            _command_button(
                _style_label(sid),
                f"style:{sid}",
                active=sid == active_style,
            )
        )
    if ps.get("show_cloud_toggle"):
        chips.append(_command_button("Cloud AI styles", "mode:cloud"))
        if ps.get("cloud_panel_open"):
            for style_id in ps.get("cloud_styles") or []:
                sid = str(style_id)
                chips.append(
                    _command_button(
                        _style_label(sid),
                        f"style:{sid}",
                        active=sid == active_style,
                    )
                )
            chips.append(_command_button("Instant filters", "mode:local"))

    templates: list[str] = []
    for tid in ps.get("template_ids") or []:
        tid_s = str(tid)
        templates.append(
            _command_button(
                tid_s.replace("_", " ").title(),
                f"template:{tid_s}",
                active=tid_s == active_template,
            )
        )

    edit_row = _chip_row_from_commands(
        (
            ("Brighter", "edit:brightness:1.2"),
            ("Contrast", "edit:contrast:1.1"),
            ("Warmer", "edit:warmth:0.2"),
            ("Auto", "edit:auto"),
            ("Rotate", "edit:rotate:90"),
            ("Flip", "edit:flip:h"),
            ("Zoom", "edit:zoom:1.2"),
            ("Reset", "edit:reset"),
            ("Save variant", "save_variant"),
        )
    )

    footer = _chip_row_from_commands(
        (("More photos", "more_photos"), ("Done", "done")),
        button_class="actions",
    )

    backend = html.escape(str(ps.get("style_backend", "")))
    count = html.escape(str(payload.get("photo_count", "")))
    parts = [
        f"<h1>Your photo ({count})</h1>",
        img_html,
        f"<p><small>Filter backend: {backend}</small></p>",
        "<div class='section'><h2>Styles</h2>",
        _post_form("".join(chips)),
        "</div>",
    ]
    if templates:
        parts.extend(
            [
                "<div class='section'><h2>Templates</h2>",
                _post_form("".join(templates)),
                "</div>",
            ]
        )
    parts.extend(
        [
            "<div class='section'><h2>Edits</h2>",
            edit_row,
            "</div>",
            "<div class='section'><h2>Next</h2>",
            footer,
            "</div>",
        ]
    )
    gallery_url = payload.get("gallery_url")
    if payload.get("show_gallery_qr") and gallery_url:
        parts.append(
            f"<p>Gallery: <code>{html.escape(str(gallery_url))}</code></p>"
        )
    return "".join(parts)


def _chip_row_from_commands(
    pairs: Sequence[tuple[str, str]],
    *,
    button_class: str = "chip-row",
) -> str:
    buttons = "".join(_command_button(label, cmd) for label, cmd in pairs)
    return f"<div class='{button_class}'>" + _post_form(buttons) + "</div>"


def _render_pose_groups_body(payload: Mapping[str, Any]) -> str:
    sections: list[str] = ["<h1>Pose ideas</h1>"]
    for group in payload.get("groups") or []:
        title = html.escape(str(group.get("title", "")))
        sections.append(f"<h2>{title}</h2><div class='pose-grid'>")
        paths = group.get("image_paths") or []
        cues = group.get("cues") or []
        for index, rel_path in enumerate(paths):
            rel = str(rel_path).lstrip("/")
            src = html.escape(f"/poses/{rel}", quote=True)
            cue = ""
            if index < len(cues) and cues[index]:
                cue = f"<p>{html.escape(str(cues[index]))}</p>"
            sections.append(
                f"<div class='pose-card'><img src='{src}' alt=''/>{cue}</div>"
            )
        sections.append("</div>")
    return "".join(sections)


def _render_voice_prompt_body(payload: Mapping[str, Any]) -> str:
    title = html.escape(str(payload.get("title", "")))
    subtitle = html.escape(str(payload.get("subtitle", "")))
    buttons: list[str] = []
    for label, command in payload.get("buttons") or []:
        buttons.append(
            f"<button type='submit' name='command' value='{html.escape(str(command), quote=True)}'>"
            f"{html.escape(str(label))}</button>"
        )
    form = _post_form("".join(buttons)) if buttons else ""
    return f"<h1>{title}</h1><p class='lead'>{subtitle}</p><div class='actions'>{form}</div>"


def _render_qr_share_fallback(payload: Mapping[str, Any]) -> str:
    qr_payload = html.escape(str(payload.get("qr_payload", "")))
    count = html.escape(str(payload.get("photo_count", "")))
    return (
        f"<h1>Share photos ({count})</h1>"
        f"<p>QR payload: <code>{qr_payload}</code></p>"
        + _chip_row_from_commands((("More photos", "more_photos"), ("Done", "done")))
    )