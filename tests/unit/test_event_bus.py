from __future__ import annotations

import threading
import time

import pytest

from pi5_core.runtime import (
    BusEvent,
    InMemoryEventBus,
    TOPIC_COMMAND,
    TOPIC_SHUTDOWN,
    TOPIC_TIMER,
    TOPIC_WAKE,
)


def test_canonical_topics_are_distinct_non_empty_strings() -> None:
    topics = (TOPIC_WAKE, TOPIC_SHUTDOWN, TOPIC_TIMER, TOPIC_COMMAND)
    assert all(isinstance(t, str) and t.strip() for t in topics)
    assert len(set(topics)) == 4


def test_queued_publish_is_non_blocking_and_drains_in_fifo_order() -> None:
    bus = InMemoryEventBus()
    received: list[tuple[str, int]] = []

    def handler(event: BusEvent) -> None:
        received.append((event.topic, event.payload["seq"]))

    bus.subscribe(TOPIC_WAKE, handler)
    bus.subscribe(TOPIC_WAKE, handler)  # idempotent duplicate registration
    bus.subscribe(TOPIC_TIMER, handler)

    bus.publish(BusEvent(topic=TOPIC_WAKE, payload={"seq": 1}))
    bus.publish(BusEvent(topic=TOPIC_TIMER, payload={"seq": 2}))
    bus.publish(BusEvent(topic=TOPIC_COMMAND, payload={"seq": 3}))  # no subscribers

    # Queued bus does not execute synchronously on publish.
    assert received == []
    assert bus.pending_count == 3

    assert bus.dispatch_once() is True
    assert received == [(TOPIC_WAKE, 1)]
    assert bus.pending_count == 2

    count = bus.drain()
    assert count == 2
    assert received == [(TOPIC_WAKE, 1), (TOPIC_TIMER, 2)]
    assert bus.pending_count == 0
    assert bus.dispatch_once() is False


def test_unsubscribe_is_idempotent_and_stops_delivery() -> None:
    bus = InMemoryEventBus()
    received: list[BusEvent] = []

    def handler(event: BusEvent) -> None:
        received.append(event)

    bus.subscribe(TOPIC_COMMAND, handler)
    bus.publish(BusEvent(topic=TOPIC_COMMAND, payload={"cmd": "a"}))
    bus.drain()

    bus.unsubscribe(TOPIC_COMMAND, handler)
    bus.unsubscribe(TOPIC_COMMAND, handler)  # idempotent
    bus.unsubscribe("unregistered_topic", handler)

    bus.publish(BusEvent(topic=TOPIC_COMMAND, payload={"cmd": "b"}))
    bus.drain()

    assert [e.payload["cmd"] for e in received] == ["a"]


def test_handler_exceptions_are_isolated_across_handlers_and_events() -> None:
    errors: list[tuple[str, str]] = []
    received: list[str] = []

    def on_error(event: BusEvent, _handler: object, exc: Exception) -> None:
        errors.append((event.topic, str(exc)))

    bus = InMemoryEventBus(on_handler_error=on_error)

    def bad_handler(_event: BusEvent) -> None:
        raise RuntimeError("boom in handler")

    def good_handler(event: BusEvent) -> None:
        received.append(event.payload["id"])

    bus.subscribe(TOPIC_WAKE, bad_handler)
    bus.subscribe(TOPIC_WAKE, good_handler)

    bus.publish(BusEvent(topic=TOPIC_WAKE, payload={"id": "e1"}))
    bus.publish(BusEvent(topic=TOPIC_WAKE, payload={"id": "e2"}))
    bus.drain()

    assert received == ["e1", "e2"]
    assert bus.handler_error_count == 2
    assert errors == [(TOPIC_WAKE, "boom in handler"), (TOPIC_WAKE, "boom in handler")]


def test_background_worker_handles_concurrent_multi_thread_publishers() -> None:
    bus = InMemoryEventBus()
    bus.start()
    bus.start()  # idempotent

    received: list[int] = []
    lock = threading.Lock()

    def handler(event: BusEvent) -> None:
        with lock:
            received.append(event.payload["value"])

    bus.subscribe(TOPIC_WAKE, handler)

    def producer(start: int, count: int) -> None:
        for idx in range(start, start + count):
            bus.publish(BusEvent(topic=TOPIC_WAKE, payload={"value": idx}))

    threads = [
        threading.Thread(target=producer, args=(i * 50, 50))
        for i in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert bus.wait_until_empty(timeout=5.0) is True
    bus.stop(drain=True)
    bus.stop(drain=True)  # idempotent
    assert bus.is_running is False
    assert sorted(received) == list(range(200))


def test_handler_can_republish_and_unsubscribe_without_deadlock() -> None:
    bus = InMemoryEventBus()
    events_seen: list[str] = []

    def first_handler(event: BusEvent) -> None:
        events_seen.append(f"first:{event.topic}")
        bus.unsubscribe(TOPIC_WAKE, first_handler)
        bus.publish(BusEvent(topic=TOPIC_SHUTDOWN, payload={"reason": "done"}))

    def shutdown_handler(event: BusEvent) -> None:
        events_seen.append(f"shutdown:{event.payload['reason']}")

    bus.subscribe(TOPIC_WAKE, first_handler)
    bus.subscribe(TOPIC_SHUTDOWN, shutdown_handler)

    bus.publish(BusEvent(topic=TOPIC_WAKE))
    bus.drain()

    assert events_seen == ["first:wake", "shutdown:done"]


def test_publish_returns_immediately_even_when_worker_handler_is_slow() -> None:
    bus = InMemoryEventBus(auto_start=True)
    started = threading.Event()
    release = threading.Event()

    def slow_handler(_event: BusEvent) -> None:
        started.set()
        release.wait(timeout=2.0)

    bus.subscribe(TOPIC_TIMER, slow_handler)

    t0 = time.monotonic()
    bus.publish(BusEvent(topic=TOPIC_TIMER))
    bus.publish(BusEvent(topic=TOPIC_TIMER))
    elapsed = time.monotonic() - t0

    assert elapsed < 0.2
    assert started.wait(timeout=1.0) is True
    release.set()
    bus.stop(drain=True)


def test_empty_topic_rejected() -> None:
    bus = InMemoryEventBus()
    with pytest.raises(ValueError, match="topic"):
        bus.subscribe("   ", lambda _e: None)
