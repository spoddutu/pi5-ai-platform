"""Append-only NDJSON debug logging for agent debug sessions."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

_DEFAULT_LOG = Path(__file__).resolve().parents[4] / ".cursor" / "debug-a61b35.log"
_LOG_PATH = Path(os.environ.get("COOKING_ASSISTANT_DEBUG_LOG", _DEFAULT_LOG))
_SESSION_ID = "a61b35"


def agent_debug_log(
    *,
    location: str,
    message: str,
    data: dict[str, Any] | None = None,
    hypothesis_id: str = "",
    run_id: str = "pre-fix",
) -> None:
    # #region agent log
    try:
        _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {
            "sessionId": _SESSION_ID,
            "id": f"log_{int(time.time() * 1000)}",
            "timestamp": int(time.time() * 1000),
            "location": location,
            "message": message,
            "data": data or {},
            "runId": run_id,
        }
        if hypothesis_id:
            payload["hypothesisId"] = hypothesis_id
        with _LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, default=str) + "\n")
    except OSError:
        pass
    # #endregion