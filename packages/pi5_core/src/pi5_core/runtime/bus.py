from __future__ import annotations

import logging
import queue
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Protocol
from uuid import uuid4

logger = logging.getLogger(__name__)

TOPIC_WAKE = "wake"
TOPIC_SHUTDOWN = "shutdown"
TOPIC_TIMER = "timer"
TOPIC_COMMAND = "command"

_STOP_SENTINEL = object()


@dataclass(frozen=True)
class BusEvent:
    topic: str
    payload: dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: str(uuid4()))
    published_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


EventHandler = Callable[[BusEvent], None]
HandlerErrorCallback = Callable[[BusEvent, EventHandler, Exception], None]


class EventBus(Protocol):
    def subscribe(self, topic: str, handler: EventHandler) -> None:
        """Register a handler for events published on topic."""
        ...

    def unsubscribe(self, topic: str, handler: EventHandler) -> None:
        """Remove a previously registered handler from topic."""
        ...

    def publish(self, event: BusEvent) -> None:
        """Publish an event to subscribers for event.topic."""
        ...


class InMemoryEventBus:
    """Thread-safe queued in-process EventBus with isolated handler exceptions.

    `publish()` enqueues events without blocking the caller on subscriber I/O.
    Events can be dispatched either manually via `dispatch_once()` / `drain()`
    or continuously on a background worker thread via `start()` / `stop()`.
    """

    def __init__(
        self,
        *,
        auto_start: bool = False,
        on_handler_error: HandlerErrorCallback | None = None,
        max_queue_size: int = 0,
    ) -> None:
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)
        self._lock = threading.RLock()
        self._queue: queue.Queue[BusEvent | object] = queue.Queue(maxsize=max_queue_size)
        self._on_handler_error = on_handler_error
        self._handler_error_count = 0

        self._pending_cond = threading.Condition()
        self._unfinished = 0

        self._worker: threading.Thread | None = None
        self._running = False
        self._stop_immediate = threading.Event()

        if auto_start:
            self.start()

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def pending_count(self) -> int:
        with self._pending_cond:
            return self._unfinished

    @property
    def handler_error_count(self) -> int:
        with self._lock:
            return self._handler_error_count

    def subscribe(self, topic: str, handler: EventHandler) -> None:
        if not isinstance(topic, str) or not topic.strip():
            raise ValueError("topic must be a non-empty string")
        with self._lock:
            handlers = self._subscribers[topic]
            if handler not in handlers:
                handlers.append(handler)

    def unsubscribe(self, topic: str, handler: EventHandler) -> None:
        with self._lock:
            handlers = self._subscribers.get(topic)
            if not handlers:
                return
            try:
                handlers.remove(handler)
            except ValueError:
                return
            if not handlers:
                del self._subscribers[topic]

    def publish(self, event: BusEvent) -> None:
        with self._pending_cond:
            self._unfinished += 1
        try:
            self._queue.put(event)
        except Exception:
            with self._pending_cond:
                self._unfinished -= 1
                if self._unfinished == 0:
                    self._pending_cond.notify_all()
            raise

    def dispatch_once(self, timeout: float | None = 0.0) -> bool:
        """Dequeue and dispatch a single event; return True if an event was handled."""
        try:
            if timeout == 0.0:
                item = self._queue.get_nowait()
            else:
                item = self._queue.get(timeout=timeout)
        except queue.Empty:
            return False

        if item is _STOP_SENTINEL:
            self._queue.task_done()
            return False

        assert isinstance(item, BusEvent)
        try:
            self._dispatch_event(item)
        finally:
            self._queue.task_done()
            with self._pending_cond:
                self._unfinished -= 1
                if self._unfinished == 0:
                    self._pending_cond.notify_all()
        return True

    def drain(self, max_events: int | None = None) -> int:
        """Dispatch queued events synchronously in FIFO order; return count handled."""
        dispatched = 0
        while max_events is None or dispatched < max_events:
            if not self.dispatch_once(timeout=0.0):
                break
            dispatched += 1
        return dispatched

    def wait_until_empty(self, timeout: float | None = None) -> bool:
        """Block until all published events have been dispatched."""
        with self._pending_cond:
            return self._pending_cond.wait_for(
                lambda: self._unfinished == 0,
                timeout=timeout,
            )

    def start(self) -> None:
        """Start the background event-dispatch worker thread (idempotent)."""
        with self._lock:
            if self._running:
                return
            self._stop_immediate.clear()
            self._running = True
            worker = threading.Thread(
                target=self._run_worker,
                name="pi5-event-bus",
                daemon=True,
            )
            self._worker = worker
            worker.start()

    def stop(self, *, drain: bool = True, timeout: float = 5.0) -> None:
        """Stop the background worker thread cleanly (idempotent)."""
        with self._lock:
            if not self._running:
                return
            self._running = False
            if not drain:
                self._stop_immediate.set()
            worker = self._worker
            self._worker = None

        self._queue.put(_STOP_SENTINEL)
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=timeout)

    def _run_worker(self) -> None:
        while True:
            if self._stop_immediate.is_set():
                return
            item = self._queue.get()
            if item is _STOP_SENTINEL:
                self._queue.task_done()
                return
            assert isinstance(item, BusEvent)
            try:
                if not self._stop_immediate.is_set():
                    self._dispatch_event(item)
            finally:
                self._queue.task_done()
                with self._pending_cond:
                    self._unfinished -= 1
                    if self._unfinished == 0:
                        self._pending_cond.notify_all()

    def _dispatch_event(self, event: BusEvent) -> None:
        with self._lock:
            handlers = list(self._subscribers.get(event.topic, ()))

        for handler in handlers:
            try:
                handler(event)
            except Exception as exc:
                with self._lock:
                    self._handler_error_count += 1
                logger.exception(
                    "Unhandled exception in EventBus handler %r for topic %r (event_id=%s)",
                    handler,
                    event.topic,
                    event.event_id,
                )
                if self._on_handler_error is not None:
                    try:
                        self._on_handler_error(event, handler, exc)
                    except Exception:
                        logger.exception("Error inside EventBus on_handler_error callback")
