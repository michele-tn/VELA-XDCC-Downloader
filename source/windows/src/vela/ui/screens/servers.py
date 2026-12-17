"""Server profiles: list with connection state and editor (port of `ServerScreens.kt`).

No preloaded profile. Secrets (server password, SASL, connect commands,
channel keys) go into the Credential Manager via `ServerRepository`; in
password fields the text is never shown and never written to the logs.
SQLite and keyring run in `run_blocking`.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QRegularExpression, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vela.core_irc.connection_sm import ConnState
from vela.data.server_profile import FieldError, ProfileSecrets, ServerProfile, validate
from vela.i18n import tr
from vela.services.connections import ConnectionInfo
from vela.ui import texts
from vela.ui.context import UiContext
from vela.ui.screens.more import page_header
from vela.ui.widgets import Card, EmptyState, button, clear_layout, label, scroll

TLS_PORT = "6697"
PLAIN_PORT = "6667"


def _lines(text: str) -> tuple[str, ...]:
    return tuple(x.strip() for x in text.splitlines() if x.strip())


class ProfileEditor(QDialog):
    """Profile form with inline validation and collapsible advanced options.

    `saved` carries the validated profile; `delete_requested` the id to delete
    (after user confirmation). Persistence is the screen's job.
    """

    saved = Signal(object)  # ServerProfile
    delete_requested = Signal(int)

    def __init__(self, profile: ServerProfile | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        p = profile or ServerProfile(name="", host="")
        self._id = p.id
        # Channel keys: Android keeps them from the profile but does not edit them in the form; same here.
        self._channel_keys = dict(p.secrets.channel_keys)
        self._touched = False
        self.setWindowTitle(tr("server_new_title" if p.id == 0 else "server_edit_title"))
        self.setMinimumWidth(460)
        self.errors: dict[str, QLabel] = {}

        content = QWidget()
        box = QVBoxLayout(content)
        box.setSpacing(6)
        if p.secrets_missing:
            # Secrets removed from the Credential Manager outside the app: they must be re-entered (D-040).
            box.addWidget(label(tr("win_secrets_missing"), "warning"))

        self.name = self._line(box, "field_label_name", "name", p.name)
        self.host = self._line(box, "field_label_host", "host", p.host)
        self.port = self._line(box, "field_label_port", "port", str(p.port))
        self.port.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,5}"), self.port))
        self.tls = QCheckBox(tr("field_label_tls"))
        self.tls.setChecked(p.tls)
        self.tls_note = label("", None)
        self.tls.toggled.connect(self._tls_toggled)
        box.addWidget(self.tls)
        box.addWidget(self.tls_note)
        self._update_tls_note()
        self.nick = self._line(box, "field_label_nick", "nick", p.nick or "")
        self.alt_nick = self._line(box, "field_label_alt_nick", "altNick", p.alt_nick or "")
        self.auto_join = self._text(box, "field_label_autojoin", "autoJoin", "\n".join(p.auto_join))

        s = p.secrets
        self.advanced_button = button(tr("section_advanced"), "text", self._toggle_advanced)
        box.addWidget(self.advanced_button)
        self.advanced = QWidget()
        adv = QVBoxLayout(self.advanced)
        adv.setContentsMargins(0, 0, 0, 0)
        adv.setSpacing(6)
        self.username = self._line(adv, "field_label_username", "username", p.username)
        self.realname = self._line(adv, "field_label_realname", "realname", p.realname)
        self.server_password = self._line(adv, "field_label_server_password", None, s.server_password or "", True)
        self.sasl_account = self._line(adv, "field_label_sasl_account", None, p.sasl_account or "")
        self.sasl_password = self._line(adv, "field_label_sasl_password", None, s.sasl_password or "", True)
        self.perform = self._text(adv, "field_label_perform", None, "\n".join(s.perform_commands))
        adv.addWidget(label(tr("field_label_secrets_note"), "secondary"))
        box.addWidget(self.advanced)
        self.advanced.setVisible(bool(s.server_password or p.sasl_account or s.perform_commands))
        box.addStretch(1)

        self.save_button = button(tr("action_save"), "primary")
        self.save_button.clicked.connect(self.try_save)
        self.save_button.setDefault(True)
        actions = QHBoxLayout()
        if p.id != 0:
            actions.addWidget(button(tr("action_delete"), "danger", self._confirm_delete))
        actions.addStretch(1)
        actions.addWidget(button(tr("action_cancel"), "text", self.reject))
        actions.addWidget(self.save_button)

        outer = QVBoxLayout(self)
        outer.addWidget(scroll(content), 1)
        outer.addLayout(actions)

    # ------------------------------------------------------------ fields

    def _field_error(self, box: QVBoxLayout, field: str | None) -> None:
        if field is None:
            return
        err = label("", "error")
        err.setVisible(False)
        self.errors[field] = err
        box.addWidget(err)

    def _line(self, box: QVBoxLayout, label_key: str, field: str | None, value: str,
              secret: bool = False) -> QLineEdit:
        box.addWidget(label(tr(label_key), "secondary"))
        w = QLineEdit(value)
        w.setAccessibleName(tr(label_key))
        if secret:
            w.setEchoMode(QLineEdit.EchoMode.Password)
        w.textEdited.connect(lambda _t: self._edited())
        box.addWidget(w)
        self._field_error(box, field)
        return w

    def _text(self, box: QVBoxLayout, label_key: str, field: str | None, value: str) -> QPlainTextEdit:
        box.addWidget(label(tr(label_key), "secondary"))
        w = QPlainTextEdit(value)
        w.setAccessibleName(tr(label_key))
        w.setTabChangesFocus(True)
        w.setFixedHeight(72)
        w.textChanged.connect(self._edited)
        box.addWidget(w)
        self._field_error(box, field)
        return w

    def _tls_toggled(self, on: bool) -> None:
        if on and self.port.text() == PLAIN_PORT:
            self.port.setText(TLS_PORT)
        elif not on and self.port.text() == TLS_PORT:
            self.port.setText(PLAIN_PORT)
        self._update_tls_note()

    def _update_tls_note(self) -> None:
        on = self.tls.isChecked()
        self.tls_note.setText(tr("field_label_tls_desc" if on else "field_label_tls_off_warning"))
        self.tls_note.setProperty("role", "secondary" if on else "warning")
        self.tls_note.style().unpolish(self.tls_note)
        self.tls_note.style().polish(self.tls_note)

    def _toggle_advanced(self) -> None:
        self.advanced.setVisible(not self.advanced.isVisible())

    def _edited(self) -> None:
        if self._touched:
            self.show_errors(validate(self.model()))

    # ------------------------------------------------------------ model

    def model(self) -> ServerProfile:
        port = self.port.text()
        return ServerProfile(
            id=self._id, name=self.name.text(), host=self.host.text().strip(),
            port=int(port) if port.isdigit() else -1, tls=self.tls.isChecked(),
            nick=self.nick.text().strip() or None, alt_nick=self.alt_nick.text().strip() or None,
            username=self.username.text(), realname=self.realname.text(),
            sasl_account=self.sasl_account.text().strip() or None,
            auto_join=_lines(self.auto_join.toPlainText()),
            secrets=ProfileSecrets.of(
                self.server_password.text() or None, self.sasl_password.text() or None,
                list(_lines(self.perform.toPlainText())), self._channel_keys,
            ),
        )

    def show_errors(self, errors: list[FieldError]) -> None:
        by_field = {e.field: e.message_id for e in errors}
        for field, w in self.errors.items():
            msg = by_field.get(field)
            w.setText(tr(msg) if msg else "")
            w.setVisible(msg is not None)
        if {"username", "realname"} & by_field.keys():
            self.advanced.setVisible(True)

    def try_save(self) -> bool:
        """Validates; if valid emits `saved` and closes. Returns the outcome (also used by tests)."""
        self._touched = True
        m = self.model()
        errors = validate(m)
        self.show_errors(errors)
        if errors:
            return False
        self.saved.emit(m)
        self.accept()
        return True

    def _confirm_delete(self) -> None:
        answer = QMessageBox.question(
            self, tr("server_delete_confirm_title"), tr("server_delete_confirm_body"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.delete_requested.emit(self._id)
            self.accept()


class ServersScreen(QWidget):
    def __init__(self, ctx: UiContext) -> None:
        super().__init__()
        self._ctx = ctx
        self.profiles: list[ServerProfile] = []
        self.connections: dict[int, ConnectionInfo] = dict(ctx.services.connections.connections.value)
        self.editor: ProfileEditor | None = None
        self.card_buttons: dict[int, dict[str, QPushButton]] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(10)
        header = page_header(tr("servers_title"), ctx)
        header.addWidget(button(tr("action_add_server"), "primary", self._add_clicked))
        outer.addLayout(header)
        self._list = QWidget()
        self._list_box = QVBoxLayout(self._list)
        self._list_box.setContentsMargins(0, 0, 0, 0)
        self._list_box.setSpacing(12)
        outer.addWidget(scroll(self._list), 1)

        ctx.bridge.connections_changed.connect(self._on_connections)
        self.reload()

    # ------------------------------------------------------------ data

    def reload(self, on_done: Callable[[], None] | None = None) -> None:
        def loaded(profiles: list[ServerProfile]) -> None:
            self.profiles = profiles
            self._render()
            if on_done is not None:
                on_done()

        self._ctx.run_blocking(self._ctx.services.servers.list_profiles, loaded)

    def _on_connections(self, value: object) -> None:
        if isinstance(value, dict):
            self.connections = value
            self._render()

    def _render(self) -> None:
        clear_layout(self._list_box)
        self.card_buttons = {}
        if not self.profiles:
            self._list_box.addWidget(EmptyState(
                tr("servers_empty_title"), tr("servers_empty_body"),
                button(tr("action_add_server"), "primary", self._add_clicked),
            ))
            return
        for p in self.profiles:
            self._list_box.addWidget(self._card(p))
        self._list_box.addStretch(1)

    def _card(self, p: ServerProfile) -> Card:
        info = self.connections.get(p.id)
        state = info.state if info is not None else ConnState.DISCONNECTED
        card = Card()
        card.box.addWidget(label(p.name))
        card.box.addWidget(label(f"{p.host}:{p.port}", "secondary"))
        status = texts.conn_state(state) + (f" · {info.nick}" if info is not None and info.nick else "")
        role = "ok" if state is ConnState.CONNECTED else ("error" if state is ConnState.FAILED_FINAL else None)
        card.box.addWidget(label(status, role))
        if info is not None and info.last_error is not None and state in (ConnState.FAILED_FINAL,
                                                                           ConnState.RECONNECT_WAIT):
            t = texts.error(info.last_error.code)
            card.box.addWidget(label(t.what, "error"))
            card.box.addWidget(label(f"{t.cause} {t.action}".strip()))
            card.box.addWidget(label(tr("err_code_label", t.code), "secondary"))
        row = QHBoxLayout()
        row.setSpacing(8)
        buttons: dict[str, QPushButton] = {}
        if state not in (ConnState.DISCONNECTED, ConnState.FAILED_FINAL):
            buttons["disconnect"] = button(tr("action_disconnect"), None, lambda: self.disconnect_profile(p.id))
        else:
            buttons["connect"] = button(tr("action_connect"), "primary", lambda: self.connect_profile(p.id))
        buttons["console"] = button(tr("more_console"), "text", lambda: self._ctx.nav.go.emit("console"))
        buttons["edit"] = button(tr("action_edit"), "text", lambda: self.edit(p.id))
        for b in buttons.values():
            b.setAccessibleDescription(p.name)
            row.addWidget(b)
        row.addStretch(1)
        card.box.addLayout(row)
        self.card_buttons[p.id] = buttons
        return card

    # ------------------------------------------------------------ actions

    def connect_profile(self, profile_id: int) -> None:
        """Full profile (with secrets) read in a worker thread, then connection on the network loop."""

        def got(profile: ServerProfile | None) -> None:
            if profile is not None:
                self._ctx.run(self._ctx.services.connections.connect(profile))

        self._ctx.run_blocking(lambda: self._ctx.services.servers.get(profile_id), got)

    def disconnect_profile(self, profile_id: int) -> None:
        self._ctx.run(self._ctx.services.connections.disconnect(profile_id))

    def edit(self, profile_id: int) -> None:
        def got(profile: ServerProfile | None) -> None:
            if profile is not None:
                self.open_editor(profile)

        self._ctx.run_blocking(lambda: self._ctx.services.servers.get(profile_id), got)

    def _add_clicked(self) -> None:
        self.open_editor(None)

    def open_editor(self, profile: ServerProfile | None) -> ProfileEditor:
        editor = ProfileEditor(profile, self)
        editor.saved.connect(self.save_profile)
        editor.delete_requested.connect(self.delete_profile)
        self.editor = editor
        editor.open()
        return editor

    def save_profile(self, profile: ServerProfile, on_done: Callable[[int], None] | None = None) -> None:
        """Saves profile and secrets, then rebuilds the log masker with the updated secrets."""
        services = self._ctx.services

        def work() -> int:
            pid = services.servers.save(profile)
            services.rebuild_masker()
            return pid

        def saved(pid: int) -> None:
            self.reload(lambda: on_done(pid) if on_done is not None else None)

        self._ctx.run_blocking(work, saved)

    def delete_profile(self, profile_id: int, on_done: Callable[[], None] | None = None) -> None:
        services = self._ctx.services

        def work() -> None:
            services.servers.delete(profile_id)
            services.rebuild_masker()

        def removed(_r: None) -> None:
            self.reload(on_done)

        def disconnected(_r: None) -> None:
            self._ctx.run_blocking(work, removed)

        self._ctx.run(services.connections.disconnect(profile_id), disconnected)


__all__ = ["ProfileEditor", "ServersScreen"]
