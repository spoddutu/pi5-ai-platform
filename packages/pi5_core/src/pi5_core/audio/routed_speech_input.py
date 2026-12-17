from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Literal

from pi5_core.audio.input import SpeechInput, SpeechListenResult
from pi5_core.audio.stt_config import SttConfig

logger = logging.getLogger(__name__)

SttBackendTag = Literal["cloud", "local_fallback", "local"]
HealthProbe = Callable[[], float]


class RoutedSpeechInput:
    """Routes listen turns across optional cloud STT and a required local fallback."""

    def __init__(
        self,
        *,
        local: SpeechInput,
        config: SttConfig,
        cloud: SpeechInput | None = None,
        health_probe: HealthProbe | None = None,
    ) -> None:
        self._local = local
        self._cloud = cloud
        self._config = config
        self._health_probe = health_probe
        self._closed = False
        self._backend_history: list[SttBackendTag] = []

    @property
    def backend_history(self) -> tuple[SttBackendTag, ...]:
        return tuple(self._backend_history)

    def listen(
        self,
        *,
        timeout_seconds: float = 8.0,
        prompt: str | None = None,
    ) -> SpeechListenResult:
        if self._closed:
            raise RuntimeError("RoutedSpeechInput is closed")

        mode = self._config.mode
        if mode == "local":
            return self._listen_local(timeout_seconds=timeout_seconds, prompt=prompt, tag="local")

        if mode == "cloud":
            return self._listen_cloud_or_fallback(
                timeout_seconds=timeout_seconds,
                prompt=prompt,
            )

        # auto
        if self._cloud is None or not self._cloud_healthy():
            return self._listen_local(timeout_seconds=timeout_seconds, prompt=prompt, tag="local")

        result = self._try_cloud_listen(timeout_seconds=timeout_seconds, prompt=prompt)
        if result is not None:
            return result
        return self._listen_local(
            timeout_seconds=timeout_seconds,
            prompt=prompt,
            tag="local_fallback",
        )

    def close(self) -> None:
        self._closed = True
        if self._cloud is not None:
            self._cloud.close()
        self._local.close()

    def _cloud_healthy(self) -> bool:
        if self._cloud is None:
            return False
        if self._health_probe is None:
            return True
        try:
            latency_ms = self._health_probe()
        except Exception as exc:
            logger.warning("STT health probe failed (%s); using local backend", exc)
            return False
        if latency_ms > self._config.cloud_latency_threshold_ms:
            logger.warning(
                "STT health probe slow (%.1fms > %.1fms); using local backend",
                latency_ms,
                self._config.cloud_latency_threshold_ms,
            )
            return False
        return True

    def _listen_cloud_or_fallback(
        self,
        *,
        timeout_seconds: float,
        prompt: str | None,
    ) -> SpeechListenResult:
        if self._cloud is None:
            logger.warning("STT cloud mode requested but no cloud backend; using local")
            return self._listen_local(
                timeout_seconds=timeout_seconds,
                prompt=prompt,
                tag="local_fallback",
            )

        result = self._try_cloud_listen(timeout_seconds=timeout_seconds, prompt=prompt)
        if result is not None:
            return result
        return self._listen_local(
            timeout_seconds=timeout_seconds,
            prompt=prompt,
            tag="local_fallback",
        )

    def _try_cloud_listen(
        self,
        *,
        timeout_seconds: float,
        prompt: str | None,
    ) -> SpeechListenResult | None:
        assert self._cloud is not None
        cloud_timeout = min(self._config.cloud_timeout_s, timeout_seconds)
        try:
            result = self._call_cloud_listen(
                timeout_seconds=cloud_timeout,
                prompt=prompt,
                overall_timeout_s=self._config.cloud_timeout_s,
            )
        except (FuturesTimeoutError, TimeoutError, ConnectionError, OSError) as exc:
            logger.warning("STT cloud listen failed (%s); falling back to local", exc)
            return None
        except Exception as exc:
            logger.warning("STT cloud listen error (%s); falling back to local", exc)
            return None

        self._record_backend("cloud")
        return result

    def _call_cloud_listen(
        self,
        *,
        timeout_seconds: float,
        prompt: str | None,
        overall_timeout_s: float,
    ) -> SpeechListenResult:
        assert self._cloud is not None
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                self._cloud.listen,
                timeout_seconds=timeout_seconds,
                prompt=prompt,
            )
            return future.result(timeout=overall_timeout_s)

    def _listen_local(
        self,
        *,
        timeout_seconds: float,
        prompt: str | None,
        tag: SttBackendTag,
    ) -> SpeechListenResult:
        result = self._local.listen(timeout_seconds=timeout_seconds, prompt=prompt)
        self._record_backend(tag)
        return result

    def _record_backend(self, tag: SttBackendTag) -> None:
        self._backend_history.append(tag)
        logger.info("STT backend for turn: %s", tag)