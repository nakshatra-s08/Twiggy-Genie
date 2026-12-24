"""Thread-safe in-process SSE event bus for real-time order & delivery tracking updates."""

from __future__ import annotations

import asyncio
import itertools
import threading
import uuid
from dataclasses import dataclass
from typing import Any


@dataclass(eq=False)
class _Subscription:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[dict[str, Any]]


class TrackingEventBus:
    """Lightweight per-order pub/sub broker for authenticated SSE streams.

    NOTE: Designed for a single-worker modular monolith by default. When running
    multiple workers, ``stream_order_events`` also falls back to periodic DB polling
    controlled by ``SSE_DB_POLL_SECONDS`` so cross-worker updates are still delivered
    without requiring Redis. For large horizontal scale, swap this broker behind the
    same interface for Redis Pub/Sub or PostgreSQL LISTEN/NOTIFY.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[uuid.UUID, set[_Subscription]] = {}
        self._seq = itertools.count(1)

    def subscribe(self, order_id: uuid.UUID) -> tuple[asyncio.Queue[dict[str, Any]], _Subscription]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        sub = _Subscription(loop=loop, queue=queue)
        with self._lock:
            self._subscribers.setdefault(order_id, set()).add(sub)
        return queue, sub

    def unsubscribe(self, order_id: uuid.UUID, sub: _Subscription) -> None:
        with self._lock:
            bucket = self._subscribers.get(order_id)
            if bucket is not None:
                bucket.discard(sub)
                if not bucket:
                    self._subscribers.pop(order_id, None)

    def subscriber_count(self, order_id: uuid.UUID) -> int:
        with self._lock:
            return len(self._subscribers.get(order_id, ()))

    def publish(self, order_id: uuid.UUID, event_type: str = "tracking_update") -> str:
        """Emit a sanitized wake-up/event notice; SSE route re-reads authoritative DB state."""
        event_id = str(next(self._seq))
        payload = {"event_id": event_id, "order_id": str(order_id), "event_type": event_type}

        with self._lock:
            subs = list(self._subscribers.get(order_id, ()))

        def _enqueue(q: asyncio.Queue[dict[str, Any]], item: dict[str, Any]) -> None:
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(item)
            except asyncio.QueueFull:
                pass

        for sub in subs:
            if not sub.loop.is_closed():
                try:
                    sub.loop.call_soon_threadsafe(_enqueue, sub.queue, payload)
                except RuntimeError:
                    pass
        return event_id


tracking_bus = TrackingEventBus()
