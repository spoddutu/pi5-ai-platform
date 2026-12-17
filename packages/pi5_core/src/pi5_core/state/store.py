from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from pi5_core.events import CoreError, CoreErrorCode

_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_UNSAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass
class SessionRecord:
    app_name: str
    session_id: str
    state: str
    data: dict[str, Any] = field(default_factory=dict)
    updated_at: str = ""


class SessionStore(Protocol):
    def get_or_create(
        self,
        app_name: str,
        session_id: str,
        *,
        initial_state: str,
        initial_data: dict[str, Any] | None = None,
    ) -> SessionRecord:
        """Load an existing session record or create a new one atomically."""
        ...

    def save(self, record: SessionRecord) -> None:
        """Persist session state and data atomically (write temp + fsync + replace)."""
        ...

    def clear(self, app_name: str, session_id: str) -> None:
        """Remove persisted session state when a session ends or resets."""
        ...


def sanitize_store_key(value: str, *, field_name: str = "key") -> str:
    """Sanitize a session store key so it is safe as a single path segment."""
    if not isinstance(value, str) or not value.strip():
        raise CoreError(
            code=CoreErrorCode.STORAGE_ERROR,
            message=f"{field_name} must be a non-empty string",
            recoverable=False,
            details={"field_name": field_name, "value": value},
        )

    stripped = value.strip()
    if stripped == value and _SAFE_KEY_RE.match(stripped) and ".." not in stripped:
        return stripped

    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]
    cleaned = _UNSAFE_CHARS_RE.sub("_", stripped)
    cleaned = cleaned.replace("..", "_").strip("._-")
    if not cleaned:
        cleaned = "key"
    return f"{cleaned}_{digest}"


class JsonFileSessionStore:
    """Atomic JSON-file-backed SessionStore."""

    def __init__(self, base_dir: Path | str) -> None:
        self._base_dir = Path(base_dir)
        self._lock = threading.RLock()

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    def session_path(self, app_name: str, session_id: str) -> Path:
        safe_app = sanitize_store_key(app_name, field_name="app_name")
        safe_session = sanitize_store_key(session_id, field_name="session_id")
        target = self._base_dir / safe_app / f"{safe_session}.json"

        resolved_base = self._base_dir.resolve()
        resolved_target = target.resolve()
        if not resolved_target.is_relative_to(resolved_base):
            raise CoreError(
                code=CoreErrorCode.STORAGE_ERROR,
                message="Resolved session path escapes base storage directory",
                recoverable=False,
                details={
                    "app_name": app_name,
                    "session_id": session_id,
                    "base_dir": str(resolved_base),
                },
            )
        return target

    def load(self, app_name: str, session_id: str) -> SessionRecord | None:
        """Load an existing session record, returning None if not found."""
        with self._lock:
            target = self.session_path(app_name, session_id)
            if not target.exists():
                return None
            return self._read_record(target)

    def get_or_create(
        self,
        app_name: str,
        session_id: str,
        *,
        initial_state: str,
        initial_data: dict[str, Any] | None = None,
    ) -> SessionRecord:
        with self._lock:
            target = self.session_path(app_name, session_id)
            if target.exists():
                return self._read_record(target)

            record = SessionRecord(
                app_name=app_name,
                session_id=session_id,
                state=initial_state,
                data=dict(initial_data) if initial_data is not None else {},
                updated_at="",
            )
            self.save(record)
            return record

    def save(self, record: SessionRecord) -> None:
        with self._lock:
            if not isinstance(record.state, str) or not record.state.strip():
                raise CoreError(
                    code=CoreErrorCode.STORAGE_ERROR,
                    message="SessionRecord.state must be a non-empty string",
                    recoverable=False,
                    details={"app_name": record.app_name, "session_id": record.session_id},
                )
            if not isinstance(record.data, dict):
                raise CoreError(
                    code=CoreErrorCode.STORAGE_ERROR,
                    message="SessionRecord.data must be a dict",
                    recoverable=False,
                    details={"app_name": record.app_name, "session_id": record.session_id},
                )

            target = self.session_path(record.app_name, record.session_id)
            timestamp = datetime.now(timezone.utc).isoformat()
            payload = {
                "app_name": record.app_name,
                "session_id": record.session_id,
                "state": record.state,
                "data": record.data,
                "updated_at": timestamp,
            }

            try:
                serialized = json.dumps(payload, indent=2, sort_keys=True)
            except (TypeError, ValueError) as exc:
                raise CoreError(
                    code=CoreErrorCode.STORAGE_ERROR,
                    message=f"Failed to serialize session record to JSON: {exc}",
                    recoverable=True,
                    details={
                        "app_name": record.app_name,
                        "session_id": record.session_id,
                        "path": str(target),
                    },
                ) from exc

            tmp_path: Path | None = None
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=target.parent,
                    prefix=f".{target.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as tmp_file:
                    tmp_path = Path(tmp_file.name)
                    tmp_file.write(serialized)
                    tmp_file.flush()
                    os.fsync(tmp_file.fileno())
                os.replace(tmp_path, target)
                tmp_path = None
                try:
                    dir_fd = os.open(target.parent, os.O_RDONLY)
                except OSError:
                    dir_fd = None
                if dir_fd is not None:
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
            except OSError as exc:
                raise CoreError(
                    code=CoreErrorCode.STORAGE_ERROR,
                    message=f"Failed to persist session record atomically: {exc}",
                    recoverable=True,
                    details={
                        "app_name": record.app_name,
                        "session_id": record.session_id,
                        "path": str(target),
                    },
                ) from exc
            finally:
                if tmp_path is not None:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except OSError:
                        pass

            record.updated_at = timestamp

    def clear(self, app_name: str, session_id: str) -> None:
        with self._lock:
            target = self.session_path(app_name, session_id)
            try:
                target.unlink(missing_ok=True)
            except OSError as exc:
                raise CoreError(
                    code=CoreErrorCode.STORAGE_ERROR,
                    message=f"Failed to remove session record: {exc}",
                    recoverable=True,
                    details={
                        "app_name": app_name,
                        "session_id": session_id,
                        "path": str(target),
                    },
                ) from exc

    def _read_record(self, target: Path) -> SessionRecord:
        try:
            raw = target.read_text(encoding="utf-8")
        except OSError as exc:
            raise CoreError(
                code=CoreErrorCode.STORAGE_ERROR,
                message=f"Failed to read session file: {exc}",
                recoverable=True,
                details={"path": str(target)},
            ) from exc

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CoreError(
                code=CoreErrorCode.STORAGE_ERROR,
                message=f"Corrupted session JSON file: {exc}",
                recoverable=True,
                details={"path": str(target)},
            ) from exc

        if not isinstance(payload, dict):
            raise CoreError(
                code=CoreErrorCode.STORAGE_ERROR,
                message="Corrupted session file: root JSON value must be an object",
                recoverable=True,
                details={"path": str(target)},
            )

        required_str_fields = ("app_name", "session_id", "state", "updated_at")
        for key in required_str_fields:
            if key not in payload or not isinstance(payload[key], str):
                raise CoreError(
                    code=CoreErrorCode.STORAGE_ERROR,
                    message=f"Corrupted session file: field {key!r} must be a string",
                    recoverable=True,
                    details={"path": str(target), "field": key},
                )

        if "data" not in payload or not isinstance(payload["data"], dict):
            raise CoreError(
                code=CoreErrorCode.STORAGE_ERROR,
                message="Corrupted session file: field 'data' must be an object",
                recoverable=True,
                details={"path": str(target), "field": "data"},
            )

        return SessionRecord(
            app_name=payload["app_name"],
            session_id=payload["session_id"],
            state=payload["state"],
            data=payload["data"],
            updated_at=payload["updated_at"],
        )
