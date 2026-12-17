"""Main window: navigation, command panel, drag and drop, notifications, closing."""

from dataclasses import replace

from pytestqt.qtbot import QtBot

from vela.core_dcc.state_machine import DownloadState
from vela.core_irc.explainer import LearnTopic
from vela.download.model import DownloadRecord, DownloadRequest
from vela.ui.command_panel import CommandPanel, PanelFilter, filtered
from vela.ui.context import UiContext
from vela.ui.main_window import MainWindow
from vela.ui.screens.learn import LearnScreen


def _window(ctx: UiContext, qtbot: QtBot) -> tuple[MainWindow, list[str]]:
    quits: list[str] = []
    w = MainWindow(ctx, lambda: quits.append("quit"))
    qtbot.addWidget(w)
    return w, quits


def test_navigation_shortcut_targets_and_learn_link(ctx: UiContext, qtbot: QtBot) -> None:
    w, _ = _window(ctx, qtbot)
    assert w.current_page() == "search"
    for page in ("results", "downloads", "more", "servers", "sources", "console", "learn", "settings", "search"):
        ctx.nav.go.emit(page)
        assert w.current_page() == page
    ctx.nav.learn_topic.emit(LearnTopic.JOIN)
    assert w.current_page() == "learn"
    learn = w.page("learn")
    assert isinstance(learn, LearnScreen)
    assert learn.current_topic is LearnTopic.JOIN
    ctx.nav.console_prefill.emit("JOIN #prova")
    assert w.current_page() == "console"


def test_panel_toggle_and_filters(ctx: UiContext, qtbot: QtBot) -> None:
    w, _ = _window(ctx, qtbot)
    w.show()
    dock_visible = w._dock.isVisible()
    w._toggle_panel()
    assert w._dock.isVisible() is not dock_visible
    assert isinstance(w._dock.widget(), CommandPanel)
    assert filtered((), PanelFilter.ERRORS, "x") == []


def test_droppable_extensions_and_notifications(ctx: UiContext, qtbot: QtBot) -> None:
    w, _ = _window(ctx, qtbot)
    assert MainWindow.droppable("C:/liste/bot.TXT")
    assert MainWindow.droppable("lista.json")
    assert not MainWindow.droppable("setup.exe")
    req = DownloadRequest("1", "Rete", None, "Bot", 3, "film.mkv", 10)
    rec = DownloadRecord(1, req, DownloadState.TRANSFERRING, "film.mkv", 10, 0, None, None, None, 0, 1, 1)
    w._on_records({1: rec})
    w._on_records({1: replace(rec, state=DownloadState.COMPLETED)})
    assert "film.mkv" in w.statusBar().currentMessage()


def test_close_quits_by_default_and_language_rebuild(ctx: UiContext, qtbot: QtBot) -> None:
    w, quits = _window(ctx, qtbot)
    w.show()
    ctx.nav.go.emit("settings")
    ctx.nav.retranslate.emit()
    assert w.current_page() == "settings"
    w.close()
    qtbot.waitUntil(lambda: quits == ["quit"], timeout=2000)
