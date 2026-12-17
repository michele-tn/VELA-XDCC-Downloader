"""Bridge between the network asyncio loop and the Qt GUI thread.

Network and disk run in an asyncio loop on a dedicated thread (never network
or disk operations on the main thread). The GUI sends commands with
`AsyncRuntime.submit` and receives results and events through `UiDispatcher`,
a QObject of the GUI thread: Qt signals emitted from another thread are
queued to the receiver's thread.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar

from PySide6.QtCore import QObject, Signal, Slot

T = TypeVar("T")
log = logging.getLogger(__name__)


class AsyncRuntime:
    """An asyncio loop on a daemon thread, started only once."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="vela-net", daemon=True)

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self._loop

    def start(self) -> None:
        self._thread.start()
        self._ready.wait()

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.call_soon(self._ready.set)
        self._loop.run_forever()

    def submit(self, coro: Coroutine[Any, Any, T]) -> concurrent.futures.Future[T]:
        """Runs a coroutine on the network loop; the Future can be awaited from other threads."""
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def call(self, fn: Callable[[], None]) -> None:
        """Runs a synchronous function on the network thread."""
        self._loop.call_soon_threadsafe(fn)

    def stop(self, timeout: float = 5.0) -> None:
        """Cancels the remaining tasks and stops the loop (app shutdown)."""
        if not self._thread.is_alive():
            return

        async def _shutdown() -> None:
            tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        try:
            self.submit(_shutdown()).result(timeout)
        except concurrent.futures.TimeoutError:
            log.warning("network loop shutdown exceeded %.1f s", timeout)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout)


class UiDispatcher(QObject):
    """Delivers functions to the GUI thread from any thread (queued connection)."""

    _invoke = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._invoke.connect(self._run)

    def post(self, fn: Callable[[], None]) -> None:
        self._invoke.emit(fn)

    @Slot(object)
    def _run(self, fn: Callable[[], None]) -> None:
        fn()

    def deliver(self, future: concurrent.futures.Future[T], on_ok: Callable[[T], None],
                on_error: Callable[[BaseException], None] | None = None) -> None:
        """When the Future completes, calls `on_ok`/`on_error` in the GUI thread."""

        def done(f: concurrent.futures.Future[T]) -> None:
            if f.cancelled():
                return
            exc = f.exception()
            if exc is not None:
                if on_error is not None:
                    self.post(lambda: on_error(exc))
                else:
                    log.error("background operation failed", exc_info=exc)
                return
            result = f.result()
            self.post(lambda: on_ok(result))

        future.add_done_callback(done)
