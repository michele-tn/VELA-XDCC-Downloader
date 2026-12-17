"""Downloads: list updated by the engine, per-state actions, confirmations, unexpected offers, manual add, SHA-256.

Real engine in a temporary folder. Requests point to the nonexistent profile
"999": the engine does not find the server and opens no connections
(no network). Hand-built records only serve to check how states that cannot
be reached without a real bot are rendered (transfer, completed, resume
refused).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QMessageBox, QPushButton
from pytestqt.qtbot import QtBot

from vela.core_dcc.state_machine import DownloadState
from vela.core_irc.connection_sm import ConnState
from vela.data.server_profile import ServerProfile
from vela.download.model import DownloadProgress, DownloadRecord, DownloadRequest, UnexpectedOffer
from vela.i18n import tr
from vela.services.connections import ConnectionInfo
from vela.ui import texts
from vela.ui.context import UiContext
from vela.ui.screens import downloads as dl
from vela.ui.screens.downloads import (
    DiagnosticsDialog,
    DownloadsScreen,
    ManualAddDialog,
    Sha256Dialog,
    risky_message,
    server_name_for,
    valid_channel,
)
from vela.ui.widgets import duration_text


def _request(pack: int = 5, name: str | None = "Film.2020.mkv") -> DownloadRequest:
    return DownloadRequest("999", "Rete prova", "#canale", "Bot", pack, name, 1000)


def _record(rid: int, state: DownloadState, **kw: object) -> DownloadRecord:
    base: dict[str, object] = dict(
        id=rid, request=_request(rid), state=state, file_name="Film.2020.mkv", size=1000, offset=0,
        queue_position=None, error_code=None, error_detail=None, attempts=0, created_at=rid, updated_at=rid,
    )
    base.update(kw)
    return DownloadRecord(**base)  # type: ignore[arg-type]


def _screen(ctx: UiContext, qtbot: QtBot) -> DownloadsScreen:
    screen = DownloadsScreen(ctx)
    qtbot.addWidget(screen)
    screen.show()
    return screen


def _enqueue(ctx: UiContext, req: DownloadRequest) -> int:
    return ctx.runtime.submit(ctx.services.engine.enqueue(req)).result(5)


def _message_button(box: QMessageBox, text: str) -> QPushButton:
    return next(b for b in box.findChildren(QPushButton) if b.text() == text)


def test_helpers_validate_channel_and_pick_server_name() -> None:
    assert valid_channel("") and valid_channel("#film") and valid_channel("&locale")
    assert not valid_channel("film") and not valid_channel("#a b") and not valid_channel("#a,b")
    conns = {999: ConnectionInfo(999, "Da connessione", ConnState.CONNECTED, None, None)}
    assert server_name_for([], conns, "999") == "Da connessione"
    assert server_name_for([_record(1, DownloadState.CANCELLED)], {}, "999") == "Rete prova"
    assert server_name_for([], {}, "42") == "42"


def test_empty_then_cancel_remove_with_delete_key_and_diagnostics(ctx: UiContext, qtbot: QtBot) -> None:
    screen = _screen(ctx, qtbot)
    assert screen.empty.isVisible()
    assert screen.summary.text() == tr("downloads_summary", 0, 0)
    rid = _enqueue(ctx, _request())
    qtbot.waitUntil(lambda: rid in screen.cards, timeout=15000)
    card = screen.cards[rid]
    assert card.name.text() == "Film.2020.mkv"
    assert not card.record.state.terminal
    qtbot.mouseClick(card.action(tr("action_cancel_download")), Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: screen.records[rid].state is DownloadState.CANCELLED, timeout=15000)
    qtbot.waitUntil(lambda: tr("action_remove") in card.action_texts(), timeout=15000)
    assert tr("action_cancel_download") not in card.action_texts()
    assert screen.clear_button.isVisible()

    screen.show_diagnostics(rid)
    dialog = screen.dialog
    assert isinstance(dialog, DiagnosticsDialog)
    qtbot.waitUntil(lambda: "ENQUEUE" in dialog.text.toPlainText(), timeout=15000)
    assert "USER_CANCEL" in dialog.text.toPlainText()
    dialog.reject()

    qtbot.mouseClick(card, Qt.MouseButton.LeftButton)  # clicking the card selects it
    assert screen.selected == rid
    # Window activation is not guaranteed during tests: the shortcut is verified and then triggered.
    assert screen.delete_shortcut.key() == QKeySequence(QKeySequence.StandardKey.Delete)
    assert screen.delete_shortcut.context() is Qt.ShortcutContext.WidgetWithChildrenShortcut
    screen.delete_shortcut.activated.emit()
    qtbot.waitUntil(lambda: not screen.records, timeout=15000)
    assert screen.empty.isVisible() and not screen.cards


def test_delete_key_ignores_unfinished_and_remove_finished_asks_first(ctx: UiContext, qtbot: QtBot) -> None:
    screen = _screen(ctx, qtbot)
    a = _enqueue(ctx, _request(1))
    b = _enqueue(ctx, _request(2))
    qtbot.waitUntil(lambda: {a, b} <= set(screen.cards), timeout=15000)
    screen.select(a)
    assert not screen.records[a].state.terminal
    screen.remove_selected()
    qtbot.wait(200)
    assert a in screen.records, "Del does not remove an unfinished download"
    ctx.runtime.submit(ctx.services.engine.cancel(a, delete_part=False)).result(5)
    ctx.runtime.submit(ctx.services.engine.cancel(b, delete_part=False)).result(5)
    qtbot.waitUntil(lambda: all(r.state.terminal for r in screen.records.values()), timeout=15000)
    assert len(screen.records) == 2
    qtbot.mouseClick(screen.clear_button, Qt.MouseButton.LeftButton)
    box = screen.dialog
    assert isinstance(box, QMessageBox)
    qtbot.mouseClick(_message_button(box, tr("action_remove")), Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not screen.records, timeout=15000)


def test_cancel_with_partial_file_asks_delete_or_keep(ctx: UiContext, qtbot: QtBot,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    screen = _screen(ctx, qtbot)
    calls: list[tuple[int, bool]] = []
    monkeypatch.setattr(screen, "cancel", lambda rid, delete_part: calls.append((rid, delete_part)))
    screen._on_records({7: _record(7, DownloadState.PAUSED_USER, offset=400)})
    card = screen.cards[7]
    assert tr("action_resume") in card.action_texts()
    screen.ask_cancel(7)
    box = screen.dialog
    assert isinstance(box, QMessageBox)
    assert box.text() == tr("cancel_body", dl.human(400))
    qtbot.mouseClick(_message_button(box, tr("cancel_delete_part")), Qt.MouseButton.LeftButton)
    screen.ask_cancel(7)
    box2 = screen.dialog
    assert isinstance(box2, QMessageBox)
    qtbot.mouseClick(_message_button(box2, tr("cancel_keep_part")), Qt.MouseButton.LeftButton)
    assert calls == [(7, True), (7, False)]


def test_card_renders_progress_speed_queue_and_error(ctx: UiContext, qtbot: QtBot) -> None:
    screen = _screen(ctx, qtbot)
    screen._on_records({
        1: _record(1, DownloadState.TRANSFERRING, offset=100),
        2: _record(2, DownloadState.QUEUED_BOT, queue_position=3),
        3: _record(3, DownloadState.FAILED_RETRYABLE, error_code="DCC-RESUME", offset=200),
    })
    screen._on_progress({1: DownloadProgress(500, 100)})
    transferring = screen.cards[1]
    assert transferring.bar.isVisibleTo(screen) and transferring.bar.value() == 500
    text = transferring.progress_text.text()
    assert "(50 %)" in text and tr("dl_speed", dl.human(100)) in text and tr("dl_eta", duration_text(5)) in text
    assert tr("action_pause") in transferring.action_texts()
    assert screen.cards[2].state.text() == texts.download_state(DownloadState.QUEUED_BOT) + " · " + tr(
        "dl_queue_pos", 3)
    failed = screen.cards[3]
    assert texts.error("DCC-RESUME").what in failed.error.text() and "(DCC-RESUME)" in failed.error.text()
    assert tr("action_restart_zero") in failed.action_texts() and tr("action_retry") not in failed.action_texts()
    assert screen.summary.text() == tr("downloads_summary", 1, 1)
    order = [screen.list_box.itemAt(i).widget() for i in range(3)]  # type: ignore[union-attr]
    assert order == [screen.cards[3], screen.cards[2], screen.cards[1]], "most recent first"


def test_open_asks_before_risky_files_and_never_opens_by_itself(ctx: UiContext, qtbot: QtBot,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(dl.QDesktopServices, "openUrl", lambda url: opened.append(QUrl(url).toLocalFile()) or True)
    screen = _screen(ctx, qtbot)
    screen._on_records({
        1: _record(1, DownloadState.COMPLETED, file_name="film.mkv.exe", result_ref="C:/Download/film.mkv.exe"),
        2: _record(2, DownloadState.COMPLETED, file_name="film.mkv", result_ref="C:/Download/film.mkv"),
    })
    assert opened == [], "no automatic opening"
    for text in (tr("action_open_file"), tr("win_open_folder"), tr("action_copy_path"), tr("action_sha256")):
        assert text in screen.cards[2].action_texts()
    screen.open_file(1)
    box = screen.dialog
    assert isinstance(box, QMessageBox)
    assert "EXE" in box.text() and tr("risky_disguised") in box.text()
    assert opened == []
    qtbot.mouseClick(_message_button(box, tr("action_cancel")), Qt.MouseButton.LeftButton)
    assert opened == []
    screen.open_file(1)
    box2 = screen.dialog
    assert isinstance(box2, QMessageBox)
    qtbot.mouseClick(_message_button(box2, tr("risky_open_anyway")), Qt.MouseButton.LeftButton)
    assert opened == ["C:/Download/film.mkv.exe"]
    screen.open_file(2)
    screen.open_folder(2)
    assert opened[1:] == ["C:/Download/film.mkv", "C:/Download"]


def test_risky_message_plain_risky_file_has_no_disguise_warning(qtbot: QtBot) -> None:
    box, _open = risky_message(None, "setup.msi")
    assert "MSI" in box.text() and tr("risky_disguised") not in box.text()


def test_unexpected_offer_banner_reject(ctx: UiContext, qtbot: QtBot) -> None:
    screen = _screen(ctx, qtbot)
    offer = UnexpectedOffer(1, "999", "Sconosciuto", "regalo.exe", 2048, False, 0, 10**13)
    engine = ctx.services.engine
    ctx.runtime.call(lambda: engine.unexpected_offers.set((offer,)))
    qtbot.waitUntil(lambda: screen.offers.count() == 1, timeout=15000)
    card = screen.offers.itemAt(0).widget()
    assert isinstance(card, dl.UnexpectedOfferCard)
    assert not screen.records, "never accepted automatically"
    qtbot.mouseClick(card.reject_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: screen.offers.count() == 0, timeout=15000)
    assert not screen.records


def test_manual_add_paste_validation_and_enqueue(ctx: UiContext, qtbot: QtBot) -> None:
    screen = _screen(ctx, qtbot)
    screen.open_manual()
    dialog = screen.dialog
    assert isinstance(dialog, ManualAddDialog)
    qtbot.waitUntil(lambda: dialog.no_server.isVisibleTo(dialog), timeout=15000)
    dialog.paste.setText("/msg Bot xdcc batch 3-5")
    assert dialog.bot.text() == "Bot" and dialog.packs.text() == "3,4,5"
    assert not dialog.ok.isEnabled(), "without a server nothing can be downloaded"
    dialog._profiles([ServerProfile(name="Rete prova", host="irc.invalid", id=999)])
    assert dialog.ok.isEnabled()
    dialog.channel.setText("canale")
    assert not dialog.ok.isEnabled()
    dialog.channel.setText("#canale")
    dialog.packs.setText("9-1")
    assert not dialog.ok.isEnabled()
    dialog.packs.setText("3-5")
    assert dialog.ok.isEnabled()
    with qtbot.waitSignal(ctx.nav.toast, timeout=15000):
        qtbot.mouseClick(dialog.ok, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: len(screen.records) == 3, timeout=15000)
    assert sorted(r.request.pack for r in screen.records.values()) == [3, 4, 5]
    assert {(r.request.channel, r.request.network_id, r.request.server_name) for r in screen.records.values()} == {
        ("#canale", "999", "Rete prova")}


def test_sha256_dialog_computes_in_background_and_reports_failure(ctx: UiContext, qtbot: QtBot,
                                                                  tmp_path: Path) -> None:
    data = bytes(range(256)) * (40 * 1024)  # 10 MiB: more progress steps
    f = tmp_path / "file.bin"
    f.write_bytes(data)
    ok = Sha256Dialog(ctx, str(f), "file.bin", len(data))
    qtbot.addWidget(ok)
    ok.open()
    qtbot.waitUntil(lambda: ok.hash is not None, timeout=10000)
    assert ok.hash == hashlib.sha256(data).hexdigest()
    assert ok.digest_label.text() == ok.hash and ok.copy_button.isVisibleTo(ok)

    missing = Sha256Dialog(ctx, str(tmp_path / "assente.bin"), "assente.bin", None)
    qtbot.addWidget(missing)
    missing.open()
    qtbot.waitUntil(lambda: missing.failed, timeout=15000)
    assert missing.status.text() == tr("sha_failed")


def test_sha256_dialog_closed_early_is_cancelled(ctx: UiContext, qtbot: QtBot, tmp_path: Path) -> None:
    f = tmp_path / "grande.bin"
    f.write_bytes(b"\0" * (32 * 1024 * 1024))
    d = Sha256Dialog(ctx, str(f), "grande.bin", 32 * 1024 * 1024)
    qtbot.addWidget(d)
    d.open()
    d.reject()
    assert d.cancelled
    qtbot.wait(500)
    assert d.hash is None, "a result arriving after closing is ignored"
