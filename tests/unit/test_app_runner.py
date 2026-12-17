from __future__ import annotations

import os
import signal
import threading
from pathlib import Path

import pytest

from pi5_core.audio import WakeWordConfig
from pi5_core.events import CoreError, CoreErrorCode
from pi5_core.mocks import MockCameraService, MockSpeechOutput, MockWakeWordEngine
from pi5_core.runtime import AppContext, BusEvent, InMemoryEventBus, SingleAppRunner, TOPIC_SHUTDOWN, TOPIC_WAKE
from pi5_core.state import InMemoryFlowStateMachine, JsonFileSessionStore, TransitionSpec


def _make_context(
    tmp_path: Path,
    app_name: str = "app_a",
    session_id: str = "s1",
    *,
    camera: MockCameraService | None = None,
    wake_word: MockWakeWordEngine | None = None,
    speech: MockSpeechOutput | None = None,
    bus: InMemoryEventBus | None = None,
) -> AppContext:
    spec = TransitionSpec(
        allowed_transitions={"idle": frozenset({"running", "stopped"}), "running": frozenset({"stopped"})},
        terminal_states=frozenset({"stopped"}),
    )
    return AppContext(
        app_name=app_name,
        session_id=session_id,
        bus=bus or InMemoryEventBus(),
        camera=camera or MockCameraService(),
        wake_word=wake_word or MockWakeWordEngine(),
        speech=speech or MockSpeechOutput(),
        store=JsonFileSessionStore(tmp_path / "sessions"),
        state_machine=InMemoryFlowStateMachine(app_name, session_id, "idle", spec),
    )


def test_normal_lifecycle_and_ordered_teardown(tmp_path: Path) -> None:
    order: list[str] = []
    shutdown_events: list[BusEvent] = []
    started = threading.Event()

    class RecordingCamera(MockCameraService):
        def open(self) -> None:
            order.append("camera.open")
            super().open()

        def close(self) -> None:
            order.append("camera.close")
            super().close()

    class RecordingWake(MockWakeWordEngine):
        def start(self, config: WakeWordConfig, on_wake: object) -> None:
            order.append("wake.start")
            super().start(config, on_wake)  # type: ignore[arg-type]

        def stop(self) -> None:
            order.append("wake.stop")
            super().stop()

    class RecordingSpeech(MockSpeechOutput):
        def stop_speaking(self) -> None:
            order.append("speech.stop_speaking")
            super().stop_speaking()

        def close(self) -> None:
            order.append("speech.close")
            super().close()

    bus = InMemoryEventBus()
    bus.subscribe(TOPIC_SHUTDOWN, shutdown_events.append)

    ctx = _make_context(
        tmp_path,
        camera=RecordingCamera(),
        wake_word=RecordingWake(),
        speech=RecordingSpeech(),
        bus=bus,
    )
    runner = SingleAppRunner(tmp_path / "platform.lock")

    class DemoLifecycle:
        def start(self, c: AppContext) -> None:
            order.append("lifecycle.start")
            c.wake_word.start(
                WakeWordConfig(phrases=("hey pi",)),
                lambda ev: c.bus.publish(BusEvent(topic=TOPIC_WAKE, payload={"phrase": ev.phrase})),
            )
            c.state_machine.transition("running")
            started.set()

        def stop(self, c: AppContext) -> None:
            order.append("lifecycle.stop")
            c.state_machine.transition("stopped")

    def stopper() -> None:
        assert started.wait(timeout=2.0)
        runner.request_stop(reason="normal_exit")
        runner.request_stop(reason="duplicate_ignored")  # idempotent

    t = threading.Thread(target=stopper)
    t.start()
    runner.run(ctx, DemoLifecycle())
    t.join()

    assert runner.is_running is False
    assert runner.stop_reason == "normal_exit"
    assert ctx.camera.is_open is False
    assert ctx.wake_word.is_running is False
    assert ctx.speech.is_closed is True
    assert bus.is_running is False
    assert len(shutdown_events) == 1
    assert shutdown_events[0].payload["reason"] == "normal_exit"

    assert order == [
        "camera.open",
        "lifecycle.start",
        "wake.start",
        "lifecycle.stop",
        "wake.stop",
        "speech.stop_speaking",
        "speech.close",
        "camera.close",
    ]


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_signal_cleanup_and_handler_restoration(tmp_path: Path, sig: signal.Signals) -> None:
    started = threading.Event()
    ctx = _make_context(tmp_path)
    runner = SingleAppRunner(tmp_path / "signal.lock", poll_interval_seconds=0.01)

    prev_handler = signal.getsignal(sig)

    class WaitLifecycle:
        def start(self, c: AppContext) -> None:
            c.wake_word.start(WakeWordConfig(phrases=("hey pi",)), lambda _e: None)
            started.set()

        def stop(self, _c: AppContext) -> None:
            pass

    def send_signal() -> None:
        assert started.wait(timeout=2.0)
        os.kill(os.getpid(), sig)

    sender = threading.Thread(target=send_signal)
    sender.start()
    runner.run(ctx, WaitLifecycle())
    sender.join()

    assert runner.stop_reason == sig.name
    assert runner.is_running is False
    assert ctx.camera.is_open is False
    assert ctx.wake_word.is_running is False
    assert ctx.speech.is_closed is True
    # Signal handler must be restored cleanly after run() exits.
    assert signal.getsignal(sig) == prev_handler


def test_partial_startup_teardown_when_camera_open_fails(tmp_path: Path) -> None:
    lock_file = tmp_path / "partial_cam.lock"
    cam = MockCameraService(fail_on_open=True)
    ctx = _make_context(tmp_path, camera=cam)
    runner = SingleAppRunner(lock_file)

    lifecycle_called: list[str] = []

    class NeverReachedLifecycle:
        def start(self, _c: AppContext) -> None:
            lifecycle_called.append("start")

        def stop(self, _c: AppContext) -> None:
            lifecycle_called.append("stop")

    with pytest.raises(CoreError) as exc_info:
        runner.run(ctx, NeverReachedLifecycle())

    assert exc_info.value.code is CoreErrorCode.CAMERA_UNAVAILABLE
    assert lifecycle_called == []
    assert cam.open_count == 0
    assert cam.close_count == 0  # close() is still invoked; mock is a no-op when never opened
    assert ctx.speech.is_closed is True
    assert ctx.speech.close_count == 1
    assert ctx.bus.is_running is False  # type: ignore[attr-defined]
    assert runner.is_running is False

    # Lock must be released so a subsequent app can run immediately.
    ctx_next = _make_context(tmp_path, app_name="app_next")
    runner_next = SingleAppRunner(lock_file)

    class ImmediateStopLifecycle:
        def start(self, _c: AppContext) -> None:
            runner_next.request_stop("done")

        def stop(self, _c: AppContext) -> None:
            pass

    runner_next.run(ctx_next, ImmediateStopLifecycle())
    assert ctx_next.camera.open_count == 1
    assert ctx_next.camera.close_count == 1


def test_partial_startup_teardown_when_lifecycle_start_fails(tmp_path: Path) -> None:
    lock_file = tmp_path / "partial_lifecycle.lock"
    ctx = _make_context(tmp_path)
    runner = SingleAppRunner(lock_file)
    stop_called = False

    class FailingStartLifecycle:
        def start(self, c: AppContext) -> None:
            # Simulates partial initialization before crashing.
            c.wake_word.start(WakeWordConfig(phrases=("hey pi",)), lambda _e: None)
            raise RuntimeError("startup crashed midway")

        def stop(self, _c: AppContext) -> None:
            nonlocal stop_called
            stop_called = True

    with pytest.raises(RuntimeError, match="startup crashed midway"):
        runner.run(ctx, FailingStartLifecycle())

    # lifecycle.stop is not called since start failed, but all hardware is torn down.
    assert stop_called is False
    assert ctx.wake_word.is_running is False
    assert ctx.wake_word.stop_count == 1
    assert ctx.speech.stop_count == 1
    assert ctx.speech.is_closed is True
    assert ctx.camera.is_open is False
    assert ctx.camera.close_count == 1
    assert ctx.bus.is_running is False  # type: ignore[attr-defined]


def test_flock_exclusion_blocks_second_concurrent_app(tmp_path: Path) -> None:
    lock_file = tmp_path / "exclusive.lock"
    app_a_started = threading.Event()
    runner_a = SingleAppRunner(lock_file, install_signal_handlers=False)
    ctx_a = _make_context(tmp_path, app_name="app_a")

    class HoldingLifecycle:
        def start(self, _c: AppContext) -> None:
            app_a_started.set()

        def stop(self, _c: AppContext) -> None:
            pass

    thread_a = threading.Thread(target=runner_a.run, args=(ctx_a, HoldingLifecycle()))
    thread_a.start()

    try:
        assert app_a_started.wait(timeout=2.0)

        runner_b = SingleAppRunner(lock_file, install_signal_handlers=False)
        ctx_b = _make_context(tmp_path, app_name="app_b")

        with pytest.raises(CoreError) as exc_info:
            runner_b.run(ctx_b, HoldingLifecycle())

        assert exc_info.value.code is CoreErrorCode.RESOURCE_BUSY
        # App B must never touch hardware when lock acquisition fails.
        assert ctx_b.camera.open_count == 0
        assert ctx_a.camera.is_open is True
    finally:
        runner_a.request_stop("release_a")
        thread_a.join(timeout=5.0)

    assert not thread_a.is_alive()
    assert ctx_a.camera.is_open is False


def test_sequential_app_a_to_app_b_handoff(tmp_path: Path) -> None:
    lock_file = tmp_path / "handoff.lock"
    events: list[str] = []

    def run_app(app_name: str) -> AppContext:
        ctx = _make_context(tmp_path, app_name=app_name)
        runner = SingleAppRunner(lock_file)

        class OneShotLifecycle:
            def start(self, c: AppContext) -> None:
                events.append(f"{app_name}:start")
                frame = c.camera.capture_frame()
                assert frame.is_usable is True
                c.speech.speak(f"{app_name} ready")
                runner.request_stop(f"{app_name}_complete")

            def stop(self, _c: AppContext) -> None:
                events.append(f"{app_name}:stop")

        runner.run(ctx, OneShotLifecycle())
        return ctx

    ctx_a = run_app("app_a")
    ctx_b = run_app("app_b")

    assert events == ["app_a:start", "app_a:stop", "app_b:start", "app_b:stop"]
    assert ctx_a.camera.is_open is False
    assert ctx_b.camera.is_open is False
    assert ctx_a.speech.is_closed is True
    assert ctx_b.speech.is_closed is True
    assert ctx_a.speech.spoken_texts == ("app_a ready",)
    assert ctx_b.speech.spoken_texts == ("app_b ready",)


def test_teardown_continues_releasing_lock_even_when_stop_raises(tmp_path: Path) -> None:
    lock_file = tmp_path / "resilient.lock"
    ctx = _make_context(tmp_path, app_name="failing_stop")
    runner = SingleAppRunner(lock_file)

    class FailingStopLifecycle:
        def start(self, _c: AppContext) -> None:
            runner.request_stop("done")

        def stop(self, _c: AppContext) -> None:
            raise RuntimeError("lifecycle stop failed")

    with pytest.raises(RuntimeError, match="lifecycle stop failed"):
        runner.run(ctx, FailingStopLifecycle())

    # Hardware and lock were still released despite lifecycle.stop() raising.
    assert ctx.camera.is_open is False
    assert ctx.speech.is_closed is True

    # Confirm lock is free for a follow-up app.
    next_runner = SingleAppRunner(lock_file)
    next_ctx = _make_context(tmp_path, app_name="follow_up")

    class QuickLifecycle:
        def start(self, _c: AppContext) -> None:
            next_runner.request_stop("ok")

        def stop(self, _c: AppContext) -> None:
            pass

    next_runner.run(next_ctx, QuickLifecycle())
    assert next_ctx.camera.close_count == 1


def test_partial_startup_teardown_when_camera_open_raises_after_partial_init(tmp_path: Path) -> None:
    lock_file = tmp_path / "partial_open.lock"

    class PartialOpenCamera(MockCameraService):
        def open(self) -> None:
            with self._lock:
                self._is_open = True
                self._open_count += 1
            raise CoreError(
                CoreErrorCode.CAMERA_UNAVAILABLE,
                "Mock partial camera open failure",
                recoverable=True,
            )

    cam = PartialOpenCamera()
    ctx = _make_context(tmp_path, camera=cam)
    runner = SingleAppRunner(lock_file)

    class NeverReachedLifecycle:
        def start(self, _c: AppContext) -> None:
            raise AssertionError("lifecycle.start should not run")

        def stop(self, _c: AppContext) -> None:
            raise AssertionError("lifecycle.stop should not run")

    with pytest.raises(CoreError) as exc_info:
        runner.run(ctx, NeverReachedLifecycle())

    assert exc_info.value.code is CoreErrorCode.CAMERA_UNAVAILABLE
    assert cam.open_count == 1
    assert cam.close_count == 1
    assert cam.is_open is False
    assert ctx.speech.is_closed is True


class _FailingShutdownSubscribeBus(InMemoryEventBus):
    def subscribe(self, topic: str, handler: object) -> None:
        if topic == TOPIC_SHUTDOWN:
            raise RuntimeError("subscribe failed")
        super().subscribe(topic, handler)  # type: ignore[arg-type]


def test_partial_startup_teardown_closes_speech_when_bus_subscribe_fails(tmp_path: Path) -> None:
    lock_file = tmp_path / "bus_sub_fail.lock"
    ctx = _make_context(tmp_path, bus=_FailingShutdownSubscribeBus())
    runner = SingleAppRunner(lock_file)

    class NeverReachedLifecycle:
        def start(self, _c: AppContext) -> None:
            raise AssertionError("lifecycle.start should not run")

        def stop(self, _c: AppContext) -> None:
            raise AssertionError("lifecycle.stop should not run")

    with pytest.raises(RuntimeError, match="subscribe failed"):
        runner.run(ctx, NeverReachedLifecycle())

    assert ctx.camera.open_count == 0
    assert ctx.speech.is_closed is True
    assert ctx.speech.close_count == 1

    next_runner = SingleAppRunner(lock_file)
    next_ctx = _make_context(tmp_path, app_name="after_bus_fail")
    next_runner.run(
        next_ctx,
        type(
            "ImmediateStopLifecycle",
            (),
            {
                "start": lambda _self, _c: next_runner.request_stop("ok"),
                "stop": lambda _self, _c: None,
            },
        )(),
    )


def test_teardown_completes_hardware_and_lock_release_on_keyboard_interrupt_in_stop(
    tmp_path: Path,
) -> None:
    lock_file = tmp_path / "ki_stop.lock"
    ctx = _make_context(tmp_path, app_name="ki_app")
    runner = SingleAppRunner(lock_file)

    class KeyboardStopLifecycle:
        def start(self, _c: AppContext) -> None:
            runner.request_stop("done")

        def stop(self, _c: AppContext) -> None:
            raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        runner.run(ctx, KeyboardStopLifecycle())

    assert ctx.camera.is_open is False
    assert ctx.speech.is_closed is True

    follow_up = SingleAppRunner(lock_file)
    follow_ctx = _make_context(tmp_path, app_name="follow_up_ki")
    follow_up.run(
        follow_ctx,
        type(
            "ImmediateStopLifecycle",
            (),
            {
                "start": lambda _self, _c: follow_up.request_stop("ok"),
                "stop": lambda _self, _c: None,
            },
        )(),
    )


def test_shutdown_bus_event_stops_runner_cleanly(tmp_path: Path) -> None:
    started = threading.Event()
    ctx = _make_context(tmp_path, app_name="bus_shutdown_app")
    runner = SingleAppRunner(tmp_path / "bus_shutdown.lock")

    class BusWaitLifecycle:
        def start(self, _c: AppContext) -> None:
            started.set()

        def stop(self, _c: AppContext) -> None:
            pass

    def publish_shutdown() -> None:
        assert started.wait(timeout=2.0)
        ctx.bus.publish(BusEvent(topic=TOPIC_SHUTDOWN, payload={"reason": "user_quit"}))

    t = threading.Thread(target=publish_shutdown)
    t.start()
    runner.run(ctx, BusWaitLifecycle())
    t.join()

    assert runner.stop_reason == "user_quit"
    assert ctx.camera.is_open is False
    assert ctx.speech.is_closed is True
