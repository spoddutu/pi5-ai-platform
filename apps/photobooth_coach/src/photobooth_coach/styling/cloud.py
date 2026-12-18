from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

logger = logging.getLogger(__name__)

CloudStyleClient = Callable[[bytes, str], bytes]


class CloudStyleEngine:
    """Cloud styling adapter with injectable client for tests."""

    def __init__(self, client: CloudStyleClient | None = None) -> None:
        self._client = client

    @property
    def is_available(self) -> bool:
        return self._client is not None

    def apply(self, image_bytes: bytes, style: str, *, timeout_s: float) -> bytes:
        if self._client is None:
            raise RuntimeError("Cloud style client is not configured")
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self._client, image_bytes, style)
            try:
                return future.result(timeout=timeout_s)
            except FuturesTimeoutError as exc:
                raise TimeoutError(f"cloud style timed out after {timeout_s}s") from exc