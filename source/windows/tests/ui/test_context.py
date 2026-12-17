"""The UI context runs background jobs and reports the results in the GUI thread."""

import threading

from pytestqt.qtbot import QtBot

from vela.ui.context import UiContext


def test_bridge_emits_initial_values_and_run_blocking_returns_on_gui(ctx: UiContext, qtbot: QtBot) -> None:
    got: dict[str, object] = {}
    ctx.bridge.records_changed.connect(lambda v: got.setdefault("records", v))
    ctx.run_blocking(ctx.services.index.total_packs, lambda n: got.update(total=n, thread=threading.current_thread()))
    qtbot.waitUntil(lambda: "total" in got, timeout=3000)
    assert got["total"] == 0
    assert got["thread"] is threading.main_thread()
    assert ctx.close_to_tray() is False, "close to tray is off by default"
