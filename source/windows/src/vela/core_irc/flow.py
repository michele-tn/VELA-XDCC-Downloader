"""Observable primitives for `asyncio`, equivalent to Kotlin's StateFlow/SharedFlow.

- `StateValue`: observable current value; values equal to the previous one
  are not notified (like StateFlow).
- `EventStream`: event stream without replay, with synchronous listeners and
  bounded-queue subscriptions that drop the oldest event on overflow
  (like `BufferOverflow.DROP_OLDEST`).

Listeners and subscriptions must be used from the thread of the asyncio loop
that owns the client; the bridge to the GUI (Qt signals) is the
responsibility of the UI layer. Listeners are called synchronously inside the
engine: they must be short and must not raise exceptions (an exception
propagates to the caller, it is not hidden).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable


class StateValue[T]:
    def __init__(self, initial: T) -> None:
        self._value = initial
        self._listeners: list[Callable[[T], None]] = []
        self._waiters: list[tuple[Callable[[T], bool], asyncio.Future[T]]] = []

    @property
    def value(self) -> T:
        return self._value

    def set(self, value: T) -> None:
        """Updates the value (owner only, e.g. the IRC client)."""
        if value == self._value:
            return
        self._value = value
        for listener in list(self._listeners):
            listener(value)
        for predicate, fut in list(self._waiters):
            if not fut.done() and predicate(value):
                fut.set_result(value)

    def add_listener(self, listener: Callable[[T], None]) -> Callable[[], None]:
        """Registers a value-change listener; returns the function that removes it."""
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    async def wait_for(self, predicate: Callable[[T], bool]) -> T:
        """Waits for the first value (current included) that satisfies `predicate`; cancellable."""
        if predicate(self._value):
            return self._value
        fut: asyncio.Future[T] = asyncio.get_running_loop().create_future()
        entry = (predicate, fut)
        self._waiters.append(entry)
        try:
            return await fut
        finally:
            self._waiters.remove(entry)


class Subscription[T]:
    """Event queue of a single consumer; iterable with `async for`."""

    def __init__(self, stream: EventStream[T], maxsize: int) -> None:
        self._stream = stream
        self._queue: asyncio.Queue[T] = asyncio.Queue(maxsize)

    def _offer(self, event: T) -> None:
        if self._queue.full():
            self._queue.get_nowait()  # DROP_OLDEST: the oldest event is discarded
        self._queue.put_nowait(event)

    async def get(self) -> T:
        return await self._queue.get()

    def get_nowait(self) -> T | None:
        """Queued event, or None if the queue is empty."""
        if self._queue.empty():
            return None
        return self._queue.get_nowait()

    def close(self) -> None:
        self._stream._unsubscribe(self)

    def __aiter__(self) -> Subscription[T]:
        return self

    async def __anext__(self) -> T:
        return await self._queue.get()


class EventStream[T]:
    def __init__(self) -> None:
        self._listeners: list[Callable[[T], None]] = []
        self._subscriptions: list[Subscription[T]] = []

    def emit(self, event: T) -> None:
        """Delivers the event to active listeners and subscriptions (no replay)."""
        for listener in list(self._listeners):
            listener(event)
        for sub in list(self._subscriptions):
            sub._offer(event)

    def add_listener(self, listener: Callable[[T], None]) -> Callable[[], None]:
        """Synchronous listener called for every event; returns the function that removes it."""
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def subscribe(self, maxsize: int = 2048) -> Subscription[T]:
        sub = Subscription(self, maxsize)
        self._subscriptions.append(sub)
        return sub

    def _unsubscribe(self, sub: Subscription[T]) -> None:
        if sub in self._subscriptions:
            self._subscriptions.remove(sub)
