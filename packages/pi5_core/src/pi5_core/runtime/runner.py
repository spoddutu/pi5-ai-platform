from __future__ import annotations

import errno
import fcntl
import logging
import os
import signal
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TextIO

from pi5_core.audio.input import SpeechInput
from pi5_core.audio.speech import SpeechOutput
from pi5_core.audio.wake_word import WakeWordEngine
from pi5_core.display.adapter import DisplayAdapter
from pi5_core.events import CoreError, CoreErrorCode
from pi5_core.runtime.bus import BusEvent, EventBus, InMemoryEventBus, TOPIC_SHUTDOWN
from pi5_core.state.machine import FlowStateMachine
from pi5_core.state.store import SessionStore
from pi5_core.vision.camera import CameraService

logger = logging.getLogger(__name__)


@dataclass
class AppContext:
    app_name: str
    session_id: str
    bus: EventBus
    camera: CameraService
    wake_word: WakeWordEngine
    speech: SpeechOutput
    store: SessionStore
    state_machine: FlowStateMachine
    speech_input: SpeechInput | None = None
    display: DisplayAdapter | None = None


class AppLifecycle(Protocol):
    def start(self, ctx: AppContext) -> None:
        """Initialize app flow and start listening/running."""
        ...

    def stop(self, ctx: AppContext) -> None:
        """Tear down app-specific resources cleanly."""
        ...


class AppRunner(Protocol):
    def run(self, ctx: AppContext, lifecycle: AppLifecycle) -> None:
        """Open hardware, run lifecycle, and close hardware on exit or signal."""
        ...


class SingleAppRunner:
    """Enforces exclusive single-app ownership and deterministic hardware teardown.

    Acquires an exclusive non-blocking `fcntl.flock` lock before opening hardware,
    installs `SIGINT`/`SIGTERM` handlers on the main thread, and executes ordered,
    idempotent `try/finally` cleanup even when startup fails partway.
    """

    def __init__(
        self,
        lock_file: Path | str,
        *,
        install_signal_handlers: bool = True,
        poll_interval_seconds: float = 0.02,
    ) -> None:
        if poll_interval_seconds <= 0.0:
            raise ValueError("poll_interval_seconds must be > 0.0")
        self._lock_file = Path(lock_file)
        self._install_signal_handlers = install_signal_handlers
        self._poll_interval_seconds = poll_interval_seconds

        self._stop_event = threading.Event()
        self._stop_reason: str | None = None
        self._running = False
        self._state_lock = threading.Lock()
        self._teardown_lock = threading.Lock()

    @property
    def lock_file(self) -> Path:
        return self._lock_file

    @property
    def is_running(self) -> bool:
        with self._state_lock:
            return self._running

    @property
    def stop_reason(self) -> str | None:
        return self._stop_reason

    def request_stop(self, reason: str = "requested") -> None:
        """Signal the runner to exit its run loop and perform ordered teardown."""
        if self._stop_reason is None:
            self._stop_reason = reason
        self._stop_event.set()

    def _acquire_lock(self, app_name: str) -> TextIO:
        try:
            self._lock_file.parent.mkdir(parents=True, exist_ok=True)
            lock_fd = self._lock_file.open("a+", encoding="utf-8")
        except OSError as exc:
            raise CoreError(
                code=CoreErrorCode.STORAGE_ERROR,
                message=f"Unable to open single-app lock file {self._lock_file}: {exc}",
                recoverable=False,
                details={"lock_file": str(self._lock_file), "app_name": app_name},
            ) from exc

        lock_held = False
        try:
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            lock_held = True
            try:
                lock_fd.seek(0)
                lock_fd.truncate()
                lock_fd.write(f"{app_name}:{os.getpid()}\n")
                lock_fd.flush()
            except OSError:
                # Diagnostic write failure should not prevent holding the acquired flock.
                pass
            return lock_fd
        except OSError as exc:
            if isinstance(exc, BlockingIOError) or exc.errno in (
                errno.EAGAIN,
                errno.EWOULDBLOCK,
                errno.EACCES,
            ):
                raise CoreError(
                    code=CoreErrorCode.RESOURCE_BUSY,
                    message=(
                        f"Another application already owns hardware lock {self._lock_file}"
                    ),
                    recoverable=False,
                    details={"lock_file": str(self._lock_file), "app_name": app_name},
                ) from exc
            raise CoreError(
                code=CoreErrorCode.STORAGE_ERROR,
                message=f"Failed to lock {self._lock_file}: {exc}",
                recoverable=False,
                details={"lock_file": str(self._lock_file), "app_name": app_name},
            ) from exc
        except BaseException:
            if lock_held:
                try:
                    fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
                finally:
                    lock_fd.close()
            else:
                lock_fd.close()
            raise

    def run(self, ctx: AppContext, lifecycle: AppLifecycle) -> None:
        self._stop_event.clear()
        self._stop_reason = None

        lock_fd: TextIO | None = None
        previous_handlers: dict[int, Any] = {}
        lock_held = False
        run_started = False
        bus_started_by_runner = False
        shutdown_subscribed = False
        camera_attempted = False
        lifecycle_attempted = False
        lifecycle_started = False
        shutdown_from_bus = False
        torn_down = False
        primary_error: BaseException | None = None

        def _on_shutdown_event(event: BusEvent) -> None:
            nonlocal shutdown_from_bus
            shutdown_from_bus = True
            reason = str(event.payload.get("reason", "shutdown_event"))
            self.request_stop(reason=reason)

        def _handle_signal(signum: int, _frame: Any) -> None:
            try:
                sig_name = signal.Signals(signum).name
            except ValueError:
                sig_name = f"signal-{signum}"
            self.request_stop(reason=sig_name)

        def _teardown() -> tuple[list[BaseException], BaseException | None]:
            nonlocal torn_down
            with self._teardown_lock:
                if torn_down:
                    return [], None
                torn_down = True

            errors: list[BaseException] = []
            deferred_fatal: BaseException | None = None

            def _safe_step(step_name: str, fn: Any) -> None:
                nonlocal deferred_fatal
                try:
                    fn()
                except BaseException as exc:
                    logger.exception("Error during SingleAppRunner teardown step %s", step_name)
                    errors.append(exc)
                    if deferred_fatal is None and isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        deferred_fatal = exc

            if lifecycle_started:
                _safe_step("lifecycle.stop", lambda: lifecycle.stop(ctx))

            if lifecycle_attempted:
                _safe_step("wake_word.stop", ctx.wake_word.stop)

            if run_started:
                _safe_step("speech.stop_speaking", ctx.speech.stop_speaking)
                _safe_step("speech.close", ctx.speech.close)

            if ctx.speech_input is not None:
                _safe_step("speech_input.close", ctx.speech_input.close)

            if ctx.display is not None:
                _safe_step("display.close", ctx.display.close)

            if camera_attempted:
                _safe_step("camera.close", ctx.camera.close)

            if shutdown_subscribed:
                _safe_step(
                    "bus.unsubscribe",
                    lambda: ctx.bus.unsubscribe(TOPIC_SHUTDOWN, _on_shutdown_event),
                )

            if bus_started_by_runner and isinstance(ctx.bus, InMemoryEventBus):
                _safe_step("bus.stop", lambda: ctx.bus.stop(drain=True))

            for sig, prev in previous_handlers.items():
                _safe_step(
                    f"signal.restore({sig})",
                    lambda s=sig, h=prev: signal.signal(s, h),
                )

            def _release_lock() -> None:
                nonlocal lock_fd
                if lock_fd is None:
                    return
                try:
                    if lock_held:
                        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
                finally:
                    lock_fd.close()
                    lock_fd = None

            _safe_step("lock.release", _release_lock)

            with self._state_lock:
                self._running = False

            return errors, deferred_fatal

        try:
            lock_fd = self._acquire_lock(ctx.app_name)
            lock_held = True
            run_started = True

            with self._state_lock:
                self._running = True

            if (
                self._install_signal_handlers
                and threading.current_thread() is threading.main_thread()
            ):
                for sig in (signal.SIGINT, signal.SIGTERM):
                    previous_handlers[sig] = signal.getsignal(sig)
                    signal.signal(sig, _handle_signal)

            if isinstance(ctx.bus, InMemoryEventBus) and not ctx.bus.is_running:
                ctx.bus.start()
                bus_started_by_runner = True

            ctx.bus.subscribe(TOPIC_SHUTDOWN, _on_shutdown_event)
            shutdown_subscribed = True

            camera_attempted = True
            ctx.camera.open()

            lifecycle_attempted = True
            lifecycle.start(ctx)
            lifecycle_started = True

            # #region agent log
            try:
                import json
                import time
                from pathlib import Path

                _root = Path(__file__).resolve()
                for _ in range(12):
                    if (_root / "pyproject.toml").is_file():
                        break
                    if _root.parent == _root:
                        break
                    _root = _root.parent
                _log_path = _root / ".cursor" / "debug-2568c5.log"
                _payload = {
                    "sessionId": "2568c5",
                    "timestamp": int(time.time() * 1000),
                    "location": "runner.py:run",
                    "message": "lifecycle_started_waiting_for_wake",
                    "data": {"app_name": ctx.app_name},
                    "hypothesisId": "H5",
                    "runId": "pre-fix",
                }
                _log_path.parent.mkdir(parents=True, exist_ok=True)
                with _log_path.open("a", encoding="utf-8") as _handle:
                    _handle.write(json.dumps(_payload) + "\n")
            except OSError:
                pass
            # #endregion

            while not self._stop_event.wait(timeout=self._poll_interval_seconds):
                pass

            if not shutdown_from_bus:
                ctx.bus.publish(
                    BusEvent(
                        topic=TOPIC_SHUTDOWN,
                        payload={
                            "app_name": ctx.app_name,
                            "session_id": ctx.session_id,
                            "reason": self._stop_reason or "stopped",
                        },
                    )
                )
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            teardown_errors, deferred_fatal = _teardown()
            if primary_error is None:
                if deferred_fatal is not None:
                    raise deferred_fatal
                if teardown_errors:
                    raise teardown_errors[0]