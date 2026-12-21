from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal, Sequence

from pi5_core.display.adapter import QrShareView

LOCAL_STYLE_IDS: tuple[str, ...] = ("original", "bw", "charcoal", "cartoon")
CLOUD_STYLE_IDS: tuple[str, ...] = (
    "watercolor",
    "oil_painting",
    "comic",
    "vintage_portrait",
)
CLOUD_AI_STYLES_TOGGLE = "[Cloud AI Styles]"

StyleBackendLabel = Literal["local", "cloud", "local_fallback"]


@dataclass(frozen=True)
class PreviewUiState:
    local_styles: tuple[str, ...]
    cloud_styles: tuple[str, ...]
    show_cloud_toggle: bool
    cloud_panel_open: bool
    template_ids: tuple[str, ...]
    active_style: str
    active_template_id: str | None
    style_backend: StyleBackendLabel | str


@dataclass(frozen=True)
class PhotoboothPreviewShareView:
    share_options: tuple[str, ...]
    photo_count: int
    touch_commands: tuple[str, ...]
    preview_state: PreviewUiState
    preview_image_path: str | None = None
    preview_image_url: str | None = None
    saved_variant_paths: tuple[str, ...] = ()
    variant_count: int = 0
    show_gallery_qr: bool = False
    qr_payload: str = ""
    gallery_url: str | None = None


PreviewUiSink = Callable[[PreviewUiState], None]


def touch_commands_for_preview(
    *,
    allow_cloud_style: bool,
    cloud_panel_open: bool,
    template_ids: Sequence[str],
) -> tuple[str, ...]:
    commands: list[str] = [f"style:{style_id}" for style_id in LOCAL_STYLE_IDS]
    if allow_cloud_style:
        commands.append("mode:cloud")
        if cloud_panel_open:
            commands.extend(f"style:{style_id}" for style_id in CLOUD_STYLE_IDS)
            commands.append("mode:local")
    commands.extend(f"template:{tid}" for tid in template_ids)
    commands.extend(
        (
            "edit:brightness:1.2",
            "edit:contrast:1.1",
            "edit:warmth:0.2",
            "edit:auto",
            "edit:rotate:90",
            "edit:flip:h",
            "edit:zoom:1.2",
            "edit:reset",
            "save_variant",
            "more_photos",
            "done",
        )
    )
    return tuple(commands)


def build_preview_ui_state(
    *,
    allow_cloud_style: bool,
    cloud_panel_open: bool,
    template_ids: Sequence[str],
    active_style: str,
    active_template_id: str | None,
    style_backend: StyleBackendLabel | str,
) -> PreviewUiState:
    cloud_styles: tuple[str, ...] = CLOUD_STYLE_IDS if cloud_panel_open else ()
    return PreviewUiState(
        local_styles=LOCAL_STYLE_IDS,
        cloud_styles=cloud_styles,
        show_cloud_toggle=allow_cloud_style,
        cloud_panel_open=cloud_panel_open,
        template_ids=tuple(template_ids),
        active_style=active_style,
        active_template_id=active_template_id,
        style_backend=style_backend,
    )


def format_preview_ui_lines(state: PreviewUiState) -> list[str]:
    lines = [
        "Preview controls:",
        f"  Local styles: {', '.join(state.local_styles)}",
    ]
    if state.show_cloud_toggle:
        lines.append(f"  Touch: {CLOUD_AI_STYLES_TOGGLE} (mode:cloud)")
        if state.cloud_panel_open and state.cloud_styles:
            lines.append(f"  Cloud AI styles: {', '.join(state.cloud_styles)}")
            lines.append("  Touch: Back to instant filters (mode:local)")
    if state.template_ids:
        lines.append(f"  Templates: {', '.join(state.template_ids)}")
    lines.append(
        f"  Active style={state.active_style!r} template={state.active_template_id!r} "
        f"backend={state.style_backend}"
    )
    return lines


def present_preview_share(display: object, view: PhotoboothPreviewShareView) -> None:
    """Show preview/share UI; falls back to QrShareView when no booth extension exists."""
    show_booth = getattr(display, "show_photobooth_preview_share", None)
    if callable(show_booth):
        show_booth(view)
        return
    merged_options = view.touch_commands + view.share_options
    show_qr = getattr(display, "show_qr_share", None)
    if not callable(show_qr):
        return
    qr_payload = view.qr_payload if view.show_gallery_qr else "preview-only"
    show_qr(
        QrShareView(
            qr_payload=qr_payload,
            share_options=merged_options,
            photo_count=view.photo_count,
        )
    )