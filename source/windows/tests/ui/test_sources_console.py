"""Sources and Console screens: add dialog, import from dropped file, confirmed send, export."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton
from pytestqt.qtbot import QtBot

from fake_irc import FakeIrcServer
from vela.core_dcc.state_machine import DownloadState
from vela.core_irc.connection_sm import ConnState
from vela.core_irc.explainer import Direction, Explanation, Severity
from vela.data.index_repository import Source, SourceKind
from vela.data.server_profile import ProfileSecrets, ServerProfile
from vela.download.model import DownloadRecord, DownloadRequest, TransitionLog
from vela.i18n import tr
from vela.services.connections import ConnectionInfo, PanelEntry
from vela.services.sources import SyncOutcome
from vela.ui.context import UiContext
from vela.ui.screens.console import ConsoleScreen, app_log_lines, build_export
from vela.ui.screens.sources import AddSourceDialog, SourcesScreen, bot_ok, channel_ok

SECRET = "chiave-segreta-1"


@pytest.fixture
def fake_server(ctx: UiContext) -> Iterator[FakeIrcServer]:
    server = FakeIrcServer()
    ctx.runtime.submit(server.__aenter__()).result(5)
    yield server
    ctx.runtime.submit(server.__aexit__(None, None, None)).result(5)


def _profile(ctx: UiContext, name: str = "Rete", **kw: object) -> int:
    pid = ctx.services.servers.save(ServerProfile(name=name, host=str(kw.pop("host", "irc.example.net")), **kw))  # type: ignore[arg-type]
    ctx.services.rebuild_masker()
    return pid


# ------------------------------------------------------------------ sources


def test_validators_match_android_rules() -> None:
    assert channel_ok("") and channel_ok("#xdcc") and channel_ok("&locale")
    assert not channel_ok("#a b") and not channel_ok("x") and not channel_ok("+mode")
    assert bot_ok("") and bot_ok("[Bot]-01")
    assert not bot_ok("1bot") and not bot_ok("bot nick")


def test_empty_state_without_servers_offers_add_server(ctx: UiContext, qtbot: QtBot) -> None:
    screen = SourcesScreen(ctx)
    qtbot.addWidget(screen)
    routes: list[str] = []
    ctx.nav.go.connect(routes.append)
    qtbot.waitUntil(lambda: screen._list_box.count() > 0)
    add_server = [b for b in screen.findChildren(QPushButton) if b.text() == tr("action_add_server")]
    assert len(add_server) == 1
    qtbot.mouseClick(add_server[0], Qt.MouseButton.LeftButton)
    assert routes == ["servers"]
    dlg = screen.open_add_dialog()
    qtbot.addWidget(dlg)
    assert not dlg.is_valid()
    dlg.close()


def test_add_dialog_validation_per_kind(ctx: UiContext, qtbot: QtBot) -> None:
    pid = _profile(ctx)
    profiles = ctx.services.servers.list_profiles()
    dlg = AddSourceDialog(profiles)
    qtbot.addWidget(dlg)
    assert not dlg.add_button.isEnabled()  # announcements: channel required
    dlg.channel.setText("#xdcc")
    assert dlg.add_button.isEnabled()
    dlg.kind_buttons[SourceKind.PACKLIST_URL].setChecked(True)
    assert not dlg.add_button.isEnabled()  # URL and bot required
    dlg.bot.setText("Bot01")
    dlg.url.setText("ftp://example.net/list.txt")
    assert not dlg.add_button.isEnabled()
    dlg.url.setText("https://example.net/list.txt")
    assert dlg.add_button.isEnabled()
    assert dlg.try_create()
    created = dlg.created
    assert created is not None
    assert (created.kind, created.profile_id, created.network, created.bot) == (SourceKind.PACKLIST_URL, pid, "Rete",
                                                                               "Bot01")
    assert created.label == "#xdcc"


def test_create_toggle_delete_announce_source(ctx: UiContext, qtbot: QtBot) -> None:
    pid = _profile(ctx)
    screen = SourcesScreen(ctx)
    qtbot.addWidget(screen)
    qtbot.waitUntil(lambda: bool(screen.profiles))
    src = Source(kind=SourceKind.CHANNEL_ANNOUNCE, profile_id=pid, network="Rete", channel="#xdcc", bot="", url="",
                 label="#xdcc", enabled=True, created_at=1)
    ids: list[int] = []
    screen.create_source(src, on_done=ids.append)
    qtbot.waitUntil(lambda: bool(ids) and bool(screen.sources), timeout=5000)
    sid = ids[0]
    assert set(screen.card_widgets[sid]) == {"enabled", "delete"}
    done: list[bool] = []
    screen.set_enabled(screen.sources[0], False, lambda: done.append(True))
    qtbot.waitUntil(lambda: bool(done), timeout=5000)
    assert screen.sources[0].enabled is False
    stored = ctx.services.index.source(sid)
    assert stored is not None and stored.enabled is False
    done.clear()
    screen.delete(sid, lambda: done.append(True))
    qtbot.waitUntil(lambda: bool(done), timeout=5000)
    assert screen.sources == [] and ctx.services.index.source(sid) is None


def test_dropped_file_creates_file_import_source(ctx: UiContext, qtbot: QtBot, tmp_path: Path) -> None:
    _profile(ctx)
    f = tmp_path / "lista.txt"
    f.write_text("#1 2x [700M] Film.Importato.avi\n#2 1x [1.2G] Altro.File.mkv\n", encoding="utf-8")
    screen = SourcesScreen(ctx)
    qtbot.addWidget(screen)
    screen.import_path(str(f))
    qtbot.waitUntil(lambda: screen.dialog is not None, timeout=5000)
    dlg = screen.dialog
    assert dlg is not None
    assert dlg.kind() is SourceKind.FILE_IMPORT
    assert dlg.label_edit.text() == "lista.txt"
    assert not dlg.add_button.isEnabled()  # the bot is required
    dlg.bot.setText("Bot01")
    assert dlg.try_create()
    qtbot.waitUntil(lambda: bool(screen.sources) and screen.sources[0].pack_count == 2, timeout=10000)
    sid = screen.sources[0].id
    qtbot.waitUntil(lambda: "done" in screen.card_widgets.get(sid, {}), timeout=5000)
    assert "import" in screen.card_widgets[sid]


def test_failed_url_sync_shows_error_code(ctx: UiContext, qtbot: QtBot) -> None:
    pid = _profile(ctx)
    screen = SourcesScreen(ctx)
    qtbot.addWidget(screen)
    # Port 1 on loopback: immediate refusal, no external host contacted.
    src = Source(kind=SourceKind.PACKLIST_URL, profile_id=pid, network="Rete", channel="", bot="Bot01",
                 url="http://127.0.0.1:1/lista.txt", label="lista", enabled=True, created_at=1)
    sid = ctx.services.index.add_source(src)
    outcomes: list[SyncOutcome] = []
    screen.sync(sid, outcomes.append)
    qtbot.waitUntil(lambda: bool(outcomes), timeout=20000)
    qtbot.waitUntil(lambda: "error" in screen.card_widgets.get(sid, {}), timeout=5000)
    err = screen.card_widgets[sid]["error"]
    assert "NET-" in err.text()  # type: ignore[attr-defined]


# ------------------------------------------------------------------ console


def test_console_without_connection_and_prefill(ctx: UiContext, qtbot: QtBot) -> None:
    screen = ConsoleScreen(ctx)
    qtbot.addWidget(screen)
    assert screen.current() is None
    assert screen.no_server.text() == tr("console_no_server")
    ctx.nav.console_prefill.emit("PRIVMSG Bot :xdcc send #1")
    assert screen.input.text() == "PRIVMSG Bot :xdcc send #1"
    assert screen.preview.text() == tr("console_preview", "PRIVMSG Bot :xdcc send #1")
    assert not screen.send_button.isEnabled()  # no server connected: no sending
    screen.prefill("   ")
    assert screen.preview_text() is None


def test_console_invalid_line(ctx: UiContext, qtbot: QtBot) -> None:
    screen = ConsoleScreen(ctx)
    qtbot.addWidget(screen)
    screen.input.setText(":soloprefisso")
    assert screen.preview_text() is None
    assert screen.preview.text() == tr("console_invalid")


def test_console_sends_after_confirmation_and_exports(
    ctx: UiContext, qtbot: QtBot, fake_server: FakeIrcServer, tmp_path: Path
) -> None:
    pid = _profile(ctx, "Locale", host="127.0.0.1", port=fake_server.port, tls=False, nick="tester",
                   secrets=ProfileSecrets.of(server_password=SECRET))
    profile = ctx.services.servers.get(pid)
    assert profile is not None
    screen = ConsoleScreen(ctx)
    qtbot.addWidget(screen)
    ctx.runtime.submit(ctx.services.connections.connect(profile)).result(5)
    qtbot.waitUntil(lambda: screen.current() is not None and screen.current().state is ConnState.CONNECTED,  # type: ignore[union-attr]
                    timeout=10000)
    qtbot.waitUntil(lambda: any("001" in line for line in screen.lines()), timeout=5000)
    screen.prefill("PRIVMSG Bot :xdcc list")
    assert screen.send_button.isEnabled()
    results: list[bool] = []
    screen.send_confirmed(results.append)
    qtbot.waitUntil(lambda: bool(results), timeout=5000)
    assert results == [True]
    assert screen.input.text() == ""
    qtbot.waitUntil(lambda: "PRIVMSG Bot :xdcc list" in fake_server.received, timeout=5000)
    qtbot.waitUntil(lambda: any(line == "→ PRIVMSG Bot :xdcc list" for line in screen.lines()), timeout=5000)

    log_dir = ctx.services.log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "vela.log").write_text(f"riga app con {SECRET}\n", encoding="utf-8")
    out = tmp_path / "export.txt"
    exported: list[bool] = []
    screen.export_to(str(out), exported.append)
    qtbot.waitUntil(lambda: bool(exported), timeout=5000)
    assert exported == [True]
    text = out.read_text(encoding="utf-8")
    assert SECRET not in text
    assert "## Command panel (" in text and "## Downloads (0)" in text and "## App log (1)" in text
    assert "tester" not in text  # user nick replaced by a placeholder
    assert "127.0.0.1" not in text
    ctx.runtime.submit(ctx.services.connections.disconnect(pid)).result(5)


def test_send_failure_restores_the_command(ctx: UiContext, qtbot: QtBot) -> None:
    screen = ConsoleScreen(ctx)
    qtbot.addWidget(screen)
    screen.connections = {7: ConnectionInfo(7, "Finto", ConnState.CONNECTED, "n", None)}
    screen.prefill("JOIN #canale")
    toasts: list[str] = []
    ctx.nav.toast.connect(toasts.append)
    results: list[bool] = []
    screen.send_confirmed(results.append)
    qtbot.waitUntil(lambda: bool(results), timeout=5000)
    assert results == [False]
    assert screen.input.text() == "JOIN #canale"
    assert toasts == [tr("console_no_server")]


def test_build_export_format_and_masking(tmp_path: Path) -> None:
    explanation = Explanation("explain.privmsg", {}, None, Severity.INFO, "")
    entries = [PanelEntry(1, 0, "1", "irc.example.net", Direction.OUT, "PRIVMSG",
                          "PRIVMSG BotX :xdcc send #3", explanation, "console")]
    req = DownloadRequest("1", "irc.example.net", "#canale", "BotX", 3, "Film.Segreto.mkv", 100)
    rec = DownloadRecord(5, req, DownloadState.COMPLETED, "Film.Segreto.mkv", 100, 100, None, None, None, 1, 0, 0)
    logs = [TransitionLog(5, DownloadState.QUEUED_LOCAL, "start", DownloadState.CONNECTING, 0, "nota BotX")]
    text = build_export(entries, [rec], logs, ["linea con pw123456"], now_ms=0,
                        mask_secrets=lambda s: s.replace("pw123456", "***"))
    assert "## Command panel (1)" in text and "## Downloads (1)" in text and "## App log (1)" in text
    assert ">> PRIVMSG <nick1> :xdcc send #3  [console]" in text
    assert "#5 <file1> · COMPLETED · offset 100/100" in text
    assert "QUEUED_LOCAL —start→ CONNECTING  nota <nick1>" in text
    for leaked in ("BotX", "Film.Segreto", "irc.example.net", "pw123456"):
        assert leaked not in text
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "vela.log.1").write_text("vecchia\n", encoding="utf-8")
    (log_dir / "vela.log").write_text("nuova\n", encoding="utf-8")
    assert app_log_lines(log_dir) == ["vecchia", "nuova"]
