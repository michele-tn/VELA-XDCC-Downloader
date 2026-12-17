"""Context shared by the screens: services, signal bridge, background execution.

Rule: every network or disk operation goes through `UiContext.run` (network
loop) or `UiContext.run_blocking` (worker thread); the result returns to the
GUI thread via `UiDispatcher`. Screens never touch sockets, SQLite or files
directly.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar

from PySide6.QtCore import QObject, QSettings, Signal

from vela.services.app_services import AppServices
from vela.ui.bridge import ServiceBridge
from vela.ui.runtime import AsyncRuntime, UiDispatcher

T = TypeVar("T")
log = logging.getLogger(__name__)


class Navigator(QObject):
    """Navigation requests between screens (Search/Results/Downloads/More and More subpages)."""

    go = Signal(str)  # "search" | "results" | "downloads" | "more" | "servers" | "sources" | ...
    toast = Signal(str)  # short message in the status bar
    open_panel = Signal()  # opens the IRC command panel
    retranslate = Signal()  # language changed: the window rebuilds the screens
    theme_changed = Signal()  # theme changed: the stylesheet is reapplied
    import_file = Signal(str)  # packlist file dropped onto the window (path)
    console_prefill = Signal(str)  # "Try in console": opens the console with the command already typed
    learn_topic = Signal(object)  # LearnTopic: opens the matching learning card


class UiContext:
    def __init__(self, services: AppServices, runtime: AsyncRuntime) -> None:
        self.services = services
        self.runtime = runtime
        self.ui = UiDispatcher()
        self.bridge = ServiceBridge(services, runtime)
        self.nav = Navigator()
        # Windows-only preferences (e.g. close to tray, off by default) in an .ini in the data folder.
        self.prefs = QSettings(str(services.base_dir / "ui.ini"), QSettings.Format.IniFormat)

    def close_to_tray(self) -> bool:
        return bool(self.prefs.value("close_to_tray", False, type=bool))

    def run(
        self,
        coro: Coroutine[Any, Any, T],
        on_ok: Callable[[T], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
    ) -> None:
        """Runs a coroutine on the network loop; callbacks arrive in the GUI thread."""
        self.ui.deliver(self.runtime.submit(coro), on_ok or (lambda _r: None), on_error or self._report)

    def run_blocking(
        self,
        fn: Callable[[], T],
        on_ok: Callable[[T], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
    ) -> None:
        """Runs a blocking function (SQLite, files, keyring) in a worker thread."""

        async def call() -> T:
            return await asyncio.to_thread(fn)

        self.run(call(), on_ok, on_error)

    def _report(self, exc: BaseException) -> None:
        log.error("operation failed", exc_info=exc)
        self.nav.toast.emit(f"{type(exc).__name__}: {exc}")
