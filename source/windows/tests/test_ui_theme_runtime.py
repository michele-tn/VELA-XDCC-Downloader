"""Theme from the shared tokens and asyncio ↔ Qt bridge."""

import asyncio

from pytestqt.qtbot import QtBot

from vela.ui import theme
from vela.ui.runtime import AsyncRuntime, UiDispatcher


def test_both_schemes_resolve_every_token() -> None:
    tokens = theme.load_tokens()
    assert set(tokens["dark"]) == set(tokens["light"])
    for scheme in ("dark", "light"):
        qss = theme.stylesheet(scheme, tokens)
        assert "@" not in qss
        assert tokens[scheme]["primary"] in qss


def test_runtime_runs_coroutines_off_gui_thread_and_delivers_on_gui(qtbot: QtBot) -> None:
    import threading

    rt = AsyncRuntime()
    rt.start()
    ui = UiDispatcher()
    gui_thread = threading.current_thread()
    seen: dict[str, object] = {}

    async def work() -> str:
        seen["worker"] = threading.current_thread()
        await asyncio.sleep(0.01)
        return "ok"

    def on_ok(v: str) -> None:
        seen["value"] = v
        seen["delivered"] = threading.current_thread()

    ui.deliver(rt.submit(work()), on_ok)
    qtbot.waitUntil(lambda: "value" in seen, timeout=3000)
    assert seen["value"] == "ok"
    assert seen["worker"] is not gui_thread
    assert seen["delivered"] is gui_thread
    rt.stop()
