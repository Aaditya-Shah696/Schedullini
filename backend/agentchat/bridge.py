"""Async/sync bridge between the agent worker thread and the SSE view.

The sync worker thread pushes SSEEvents; the async view drains them into
the StreamingHttpResponse. Client disconnect sets `cancelled`; the worker
checks it between iterations. Worker threads are bounded by a semaphore.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator

from core.sse import SSEEvent

MAX_CONCURRENT_TURNS = 8
_turn_slots = threading.Semaphore(MAX_CONCURRENT_TURNS)


class EventBridge:
    _SENTINEL = object()

    def __init__(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop
        self._queue: asyncio.Queue = asyncio.Queue()
        self._cancelled = threading.Event()
        self._closed = threading.Event()

    # -- worker-thread side ----------------------------------------------------

    def emit(self, event: SSEEvent) -> None:
        if self._closed.is_set():
            return
        try:
            self._loop.call_soon_threadsafe(self._queue.put_nowait, event)
        except RuntimeError:
            # Loop already closed — treat as already-closed rather than raising.
            self._closed.set()

    def emit_type(self, type: str, data: dict) -> None:
        self.emit(SSEEvent(type=type, data=data))

    def close(self) -> None:
        if not self._closed.is_set():
            self._closed.set()
            try:
                self._loop.call_soon_threadsafe(self._queue.put_nowait, self._SENTINEL)
            except RuntimeError:
                pass  # loop already closed

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    # -- async view side -------------------------------------------------------

    def cancel(self) -> None:
        self._cancelled.set()

    async def drain(self, heartbeat_seconds: float = 20.0) -> AsyncIterator[SSEEvent]:
        """Yield events until the worker closes the bridge. Emits SSE comments
        as heartbeats so proxies don't kill quiet streams."""
        while True:
            try:
                item = await asyncio.wait_for(self._queue.get(), timeout=heartbeat_seconds)
            except asyncio.TimeoutError:
                yield None  # caller writes a `: ping` comment
                continue
            if item is self._SENTINEL:
                return
            yield item


def acquire_turn_slot(timeout: float = 0.1) -> bool:
    return _turn_slots.acquire(timeout=timeout)


def release_turn_slot() -> None:
    _turn_slots.release()


def run_in_worker(bridge: EventBridge, fn, *args) -> asyncio.Future:
    """Run `fn(*args)` in a thread; always close the bridge afterwards."""

    def _target() -> None:
        try:
            fn(*args)
        finally:
            bridge.close()

    return asyncio.get_running_loop().run_in_executor(None, _target)
