"""More hub and Servers screen: navigation, editor with validation, secrets, connection to a local fake server."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit
from pytestqt.qtbot import QtBot

from fake_irc import FakeIrcServer
from vela.core_irc.connection_sm import ConnState
from vela.data.server_profile import ProfileSecrets, ServerProfile
from vela.i18n import tr
from vela.ui.context import UiContext
from vela.ui.screens.more import ITEMS, MoreScreen
from vela.ui.screens.servers import ProfileEditor, ServersScreen

SECRET = "s3greto-server"
SASL = "s3greto-sasl"


@pytest.fixture
def fake_server(ctx: UiContext) -> Iterator[FakeIrcServer]:
    server = FakeIrcServer()
    ctx.runtime.submit(server.__aenter__()).result(5)
    yield server
    ctx.runtime.submit(server.__aexit__(None, None, None)).result(5)


def test_more_hub_navigates_to_each_page(ctx: UiContext, qtbot: QtBot) -> None:
    screen = MoreScreen(ctx)
    qtbot.addWidget(screen)
    routes: list[str] = []
    ctx.nav.go.connect(routes.append)
    assert list(screen.cards) == ["servers", "sources", "directory", "console", "learn", "settings"]
    for route, title_key, _desc in ITEMS:
        assert screen.cards[route].accessibleName() == tr(title_key)
        qtbot.mouseClick(screen.cards[route], Qt.MouseButton.LeftButton)
    assert routes == ["servers", "sources", "directory", "console", "learn", "settings"]


def test_empty_state_without_profiles(ctx: UiContext, qtbot: QtBot) -> None:
    screen = ServersScreen(ctx)
    qtbot.addWidget(screen)
    qtbot.waitUntil(lambda: screen._list_box.count() > 0)
    assert screen.profiles == []
    assert screen.card_buttons == {}


def test_editor_inline_validation_and_tls_warning(qtbot: QtBot) -> None:
    editor = ProfileEditor(None)
    qtbot.addWidget(editor)
    assert editor.server_password.echoMode() is QLineEdit.EchoMode.Password
    assert editor.sasl_password.echoMode() is QLineEdit.EchoMode.Password
    editor.host.setText("non valido")
    editor.port.setText("0")
    assert editor.try_save() is False
    assert editor.errors["name"].text() == tr("error_field_required")
    assert editor.errors["host"].text() == tr("error_host_invalid")
    assert editor.errors["port"].text() == tr("error_port_invalid")
    assert not editor.errors["nick"].isVisibleTo(editor)
    # TLS off: standard plaintext port and visible warning.
    editor.port.setText("6697")
    editor.tls.setChecked(False)
    assert editor.port.text() == "6667"
    assert editor.tls_note.text() == tr("field_label_tls_off_warning")
    editor.tls.setChecked(True)
    assert editor.port.text() == "6697"
    assert editor.tls_note.text() == tr("field_label_tls_desc")


def test_editor_model_empty_nick_means_random_identity(qtbot: QtBot) -> None:
    editor = ProfileEditor(None)
    qtbot.addWidget(editor)
    editor.name.setText("Rete")
    editor.host.setText("irc.example.net")
    editor.auto_join.setPlainText("#uno\n\n  #due  \n")
    editor.perform.setPlainText("MODE x +i\n")
    saved: list[ServerProfile] = []
    editor.saved.connect(saved.append)
    assert editor.try_save() is True
    p = saved[0]
    assert p.nick is None and p.alt_nick is None
    assert p.auto_join == ("#uno", "#due")
    assert p.secrets.perform_commands == ("MODE x +i",)


def _save(ctx: UiContext, qtbot: QtBot, screen: ServersScreen, profile: ServerProfile) -> int:
    ids: list[int] = []
    screen.save_profile(profile, ids.append)
    qtbot.waitUntil(lambda: bool(ids), timeout=5000)
    return ids[0]


def test_save_edit_delete_keeps_secrets_out_of_sqlite(ctx: UiContext, qtbot: QtBot) -> None:
    screen = ServersScreen(ctx)
    qtbot.addWidget(screen)
    profile = ServerProfile(
        name="Rete", host="irc.example.net", sasl_account="acct",
        secrets=ProfileSecrets.of(SECRET, SASL, ["PRIVMSG NickServ :IDENTIFY x"], {"#chiuso": "chiave1"}),
    )
    pid = _save(ctx, qtbot, screen, profile)
    assert [p.name for p in screen.profiles] == ["Rete"]
    assert set(screen.card_buttons[pid]) == {"connect", "console", "edit"}
    # Secrets only in the secret store; masked in the logs.
    db_dump = "\n".join(ctx.services.db.connection().iterdump())
    assert SECRET not in db_dump and SASL not in db_dump
    assert ctx.services.mask(f"testo {SECRET} libero") == "testo *** libero"

    full = ctx.services.servers.get(pid)
    assert full is not None
    editor = screen.open_editor(full)
    assert editor.server_password.text() == SECRET
    assert editor.advanced.isVisibleTo(editor)
    editor.name.setText("Rete 2")
    editor.try_save()
    qtbot.waitUntil(lambda: [p.name for p in screen.profiles] == ["Rete 2"], timeout=5000)
    again = ctx.services.servers.get(pid)
    assert again is not None
    assert dict(again.secrets.channel_keys) == {"#chiuso": "chiave1"}  # kept as on Android

    done: list[bool] = []
    screen.delete_profile(pid, lambda: done.append(True))
    qtbot.waitUntil(lambda: bool(done), timeout=5000)
    assert screen.profiles == []
    assert ctx.services.servers.get(pid) is None
    # Masker rebuilt: the deleted profile's secret is no longer among the known ones.
    assert ctx.services.mask(f"testo {SECRET} libero") == f"testo {SECRET} libero"


def test_connect_and_disconnect_against_local_fake_server(
    ctx: UiContext, qtbot: QtBot, fake_server: FakeIrcServer
) -> None:
    screen = ServersScreen(ctx)
    qtbot.addWidget(screen)
    pid = _save(ctx, qtbot, screen, ServerProfile(name="Locale", host="127.0.0.1", port=fake_server.port, tls=False,
                                                  nick="tester"))
    qtbot.mouseClick(screen.card_buttons[pid]["connect"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "disconnect" in screen.card_buttons.get(pid, {}), timeout=10000)
    qtbot.waitUntil(lambda: screen.connections[pid].state is ConnState.CONNECTED, timeout=10000)
    assert any(line.startswith("NICK tester") for line in fake_server.received)
    qtbot.mouseClick(screen.card_buttons[pid]["disconnect"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "connect" in screen.card_buttons.get(pid, {}), timeout=10000)
    assert screen.connections[pid].state is ConnState.DISCONNECTED
