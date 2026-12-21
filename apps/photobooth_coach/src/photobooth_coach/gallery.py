from __future__ import annotations

import io
import json
import uuid
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# JsonFileSessionStore writes `<session_dir>/<app>/<session>.json`; galleries live
# under `sessions/galleries/<session_id>/` so session JSON keys never collide with
# on-disk gallery folders.
DEFAULT_GALLERY_ROOT = (
    Path.home() / ".pi5-ai-platform" / "sessions" / "galleries"
)


@dataclass
class GalleryItem:
    item_id: str
    shot_id: str
    template_id: str
    style: str
    export_filename: str
    selected_for_print: bool = False


@dataclass
class GalleryManifest:
    session_id: str
    items: list[GalleryItem] = field(default_factory=list)
    print_policy_hint: str = "none"


class SessionGallery:
    """On-disk gallery under sessions/galleries/<session_id>/ (separate from JSON session store)."""

    def __init__(
        self,
        session_id: str,
        *,
        base_url: str,
        root: Path | None = None,
    ) -> None:
        self.session_id = session_id
        self.base_url = base_url.rstrip("/")
        self.root = (root or DEFAULT_GALLERY_ROOT) / session_id
        self.raw_dir = self.root / "raw"
        self.preview_dir = self.root / "preview"
        self.exports_dir = self.root / "exports"
        self.manifest_path = self.root / "gallery.json"
        self._manifest: GalleryManifest | None = None

    @property
    def gallery_url(self) -> str:
        return f"{self.base_url}/s/{self.session_id}"

    @property
    def preview_image_path(self) -> Path:
        return self.preview_dir / "current.jpg"

    @property
    def preview_image_url(self) -> str:
        return f"{self.base_url}/s/{self.session_id}/preview/current.jpg"

    def ensure_dirs(self) -> None:
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.preview_dir.mkdir(parents=True, exist_ok=True)
        self.exports_dir.mkdir(parents=True, exist_ok=True)

    def load_manifest(self) -> GalleryManifest:
        if self._manifest is not None:
            return self._manifest
        if self.manifest_path.exists():
            raw = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            items = [
                GalleryItem(**item)
                for item in raw.get("items", [])
                if isinstance(item, dict)
            ]
            self._manifest = GalleryManifest(
                session_id=raw.get("session_id", self.session_id),
                items=items,
                print_policy_hint=str(raw.get("print_policy_hint", "none")),
            )
        else:
            self._manifest = GalleryManifest(session_id=self.session_id)
        return self._manifest

    def save_manifest(self) -> None:
        manifest = self.load_manifest()
        payload = {
            "session_id": manifest.session_id,
            "print_policy_hint": manifest.print_policy_hint,
            "items": [asdict(item) for item in manifest.items],
        }
        self.ensure_dirs()
        self.manifest_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def write_raw_shot(self, shot_id: str, image_bytes: bytes) -> Path:
        self.ensure_dirs()
        path = self.raw_dir / f"{shot_id}.jpg"
        if not path.exists():
            path.write_bytes(image_bytes)
        return path

    def read_raw_shot(self, shot_id: str) -> bytes:
        path = self.raw_dir / f"{shot_id}.jpg"
        return path.read_bytes()

    def write_preview(self, image_bytes: bytes) -> Path:
        self.ensure_dirs()
        path = self.preview_image_path
        path.write_bytes(image_bytes)
        return path

    def add_variant(
        self,
        *,
        shot_id: str,
        template_id: str,
        style: str,
        image_bytes: bytes,
    ) -> GalleryItem:
        manifest = self.load_manifest()
        item_id = uuid.uuid4().hex[:12]
        safe_template = template_id or "none"
        export_name = f"{shot_id}__{safe_template}__{style}__{item_id}.jpg"
        self.ensure_dirs()
        export_path = self.exports_dir / export_name
        export_path.write_bytes(image_bytes)
        item = GalleryItem(
            item_id=item_id,
            shot_id=shot_id,
            template_id=safe_template,
            style=style,
            export_filename=export_name,
        )
        manifest.items.append(item)
        self.save_manifest()
        return item

    def set_selected_for_print(self, item_id: str, selected: bool) -> GalleryItem | None:
        manifest = self.load_manifest()
        for item in manifest.items:
            if item.item_id == item_id:
                item.selected_for_print = selected
                self.save_manifest()
                return item
        return None

    def variant_export_paths(self) -> tuple[Path, ...]:
        manifest = self.load_manifest()
        return tuple(self.exports_dir / item.export_filename for item in manifest.items)

    def create_zip_bytes(self) -> bytes:
        buffer = io.BytesIO()
        manifest = self.load_manifest()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for item in manifest.items:
                export_path = self.exports_dir / item.export_filename
                if export_path.is_file():
                    archive.write(export_path, arcname=f"exports/{item.export_filename}")
            if self.manifest_path.is_file():
                archive.write(self.manifest_path, arcname="gallery.json")
            for raw_path in sorted(self.raw_dir.glob("*.jpg")):
                archive.write(raw_path, arcname=f"raw/{raw_path.name}")
        return buffer.getvalue()

    def to_summary(self) -> dict[str, Any]:
        manifest = self.load_manifest()
        return {
            "session_id": self.session_id,
            "gallery_url": self.gallery_url,
            "variant_count": len(manifest.items),
            "preview_image_url": self.preview_image_url,
        }