"""Search sources (port of `SourcesScreen.kt`).

No preloaded source: channel announcements (read from traffic already
received), packlists from a URL (downloaded only when the user taps Update)
and imported files. Each source shows its last update and last error without
blocking the others. SQLite in `run_blocking`, network on the network loop.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from vela.data.index_repository import Source, SourceKind, now_ms
from vela.data.server_profile import ServerProfile
from vela.i18n import plural, tr
from vela.services import packlist
from vela.services.sources import SyncDone, SyncOutcome
from vela.ui import texts
from vela.ui.context import UiContext
from vela.ui.screens.more import page_header
from vela.ui.widgets import Card, EmptyState, ago_text, button, clear_layout, label, scroll

_KIND_LABEL = {
    SourceKind.CHANNEL_ANNOUNCE: "source_kind_announce",
    SourceKind.PACKLIST_URL: "source_kind_url",
    SourceKind.FILE_IMPORT: "source_kind_file",
}
# Same rules as the Android dialog: RFC 2812 channel (# or &), RFC 2812 §2.3.1 bot nick.
_BOT = re.compile(r"[A-Za-z\[\]\\`_^{|}][A-Za-z0-9\[\]\\`_^{|}\-]{0,63}")
FILE_FILTER = "*.txt *.json *.html *.htm"


def channel_ok(channel: str) -> bool:
    return not channel or (2 <= len(channel) <= 50 and channel[0] in "#&" and not any(c in " ,\u0007" for c in channel))


def bot_ok(bot: str) -> bool:
    return not bot or _BOT.fullmatch(bot) is not None


class AddSourceDialog(QDialog):
    """New source: type, server (profile), channel, bot, URL, name. `created` carries the `Source` to save."""

    def __init__(self, profiles: list[ServerProfile], parent: QWidget | None = None,
                 kind: SourceKind = SourceKind.CHANNEL_ANNOUNCE, on_add_server: Callable[[], None] | None = None,
                 default_label: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("action_add_source"))
        self.setMinimumWidth(420)
        self._profiles = profiles
        self.created: Source | None = None
        box = QVBoxLayout(self)
        box.setSpacing(6)
        self.add_button = button(tr("action_add"), "primary")
        self.add_button.clicked.connect(self.try_create)
        if not profiles:
            box.addWidget(label(tr("source_need_server")))
            if on_add_server is not None:
                go = on_add_server

                def add_server() -> None:
                    self.reject()
                    go()

                box.addWidget(button(tr("action_add_server"), None, add_server))
            box.addLayout(self._actions(with_add=False))
            return

        self.kinds = QButtonGroup(self)
        self.kind_buttons: dict[SourceKind, QRadioButton] = {}
        # User sources only; the global ones are in Settings -> Search.
        for k, label_key in _KIND_LABEL.items():
            rb = QRadioButton(tr(label_key))
            rb.setChecked(k is kind)
            rb.toggled.connect(lambda _on: self._refresh())
            self.kinds.addButton(rb)
            self.kind_buttons[k] = rb
            box.addWidget(rb)
        box.addWidget(label(tr("source_server"), "secondary"))
        self.server = QComboBox()
        self.server.setAccessibleName(tr("source_server"))
        for p in profiles:
            self.server.addItem(p.name, p.id)
        box.addWidget(self.server)
        self.channel_label = label("", "secondary")
        box.addWidget(self.channel_label)
        self.channel = self._edit(box)
        self.bot_label = label(tr("source_bot"), "secondary")
        box.addWidget(self.bot_label)
        self.bot = self._edit(box)
        self.url_label = label(tr("source_url"), "secondary")
        box.addWidget(self.url_label)
        self.url = self._edit(box)
        self.url_note = label(tr("source_url_note"), "secondary")
        box.addWidget(self.url_note)
        box.addWidget(label(tr("source_label"), "secondary"))
        self.label_edit = self._edit(box)
        self.label_edit.setText(default_label)
        box.addLayout(self._actions(with_add=True))
        self._refresh()

    def _edit(self, box: QVBoxLayout) -> QLineEdit:
        w = QLineEdit()
        w.textChanged.connect(lambda _t: self._refresh())
        box.addWidget(w)
        return w

    def _actions(self, with_add: bool) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button(tr("action_cancel"), "text", self.reject))
        if with_add:
            row.addWidget(self.add_button)
        return row

    def kind(self) -> SourceKind:
        return next(k for k, rb in self.kind_buttons.items() if rb.isChecked())

    def is_valid(self) -> bool:
        if not self._profiles:
            return False
        channel, bot, url = self.channel.text().strip(), self.bot.text().strip(), self.url.text().strip()
        if not (channel_ok(channel) and bot_ok(bot)):
            return False
        match self.kind():
            case SourceKind.CHANNEL_ANNOUNCE:
                return bool(channel)
            case SourceKind.PACKLIST_URL:
                return packlist.validate(url) and bool(bot)
            case SourceKind.FILE_IMPORT:
                return bool(bot)
            case _:
                return False  # global index sources are managed in Settings -> Search

    def _set_error(self, w: QLineEdit, error: bool) -> None:
        w.setProperty("error", error)
        w.style().unpolish(w)
        w.style().polish(w)

    def _refresh(self) -> None:
        k = self.kind()
        announce = k is SourceKind.CHANNEL_ANNOUNCE
        self.channel_label.setText(tr("source_channel" if announce else "source_channel_optional"))
        self.channel.setAccessibleName(self.channel_label.text())
        self.bot.setAccessibleName(tr("source_bot"))
        self.url.setAccessibleName(tr("source_url"))
        self.label_edit.setAccessibleName(tr("source_label"))
        for w in (self.bot_label, self.bot):
            w.setVisible(not announce)
        for w in (self.url_label, self.url, self.url_note):
            w.setVisible(k is SourceKind.PACKLIST_URL)
        url = self.url.text().strip()
        self._set_error(self.channel, not channel_ok(self.channel.text().strip()))
        self._set_error(self.bot, not bot_ok(self.bot.text().strip()))
        self._set_error(self.url, bool(url) and not packlist.validate(url))
        self.add_button.setEnabled(self.is_valid())

    def try_create(self) -> bool:
        if not self.is_valid():
            return False
        pid = int(self.server.currentData())
        profile = next(p for p in self._profiles if p.id == pid)
        k = self.kind()
        channel = self.channel.text().strip()
        bot = self.bot.text().strip() if k is not SourceKind.CHANNEL_ANNOUNCE else ""
        url = self.url.text().strip() if k is SourceKind.PACKLIST_URL else ""
        name = self.label_edit.text().strip() or channel or bot or url
        self.created = Source(kind=k, profile_id=pid, network=profile.name, channel=channel, bot=bot, url=url,
                              label=name, enabled=True, created_at=now_ms())
        self.accept()
        return True


class SourcesScreen(QWidget):
    def __init__(self, ctx: UiContext) -> None:
        super().__init__()
        self._ctx = ctx
        self.sources: list[Source] = []
        self.profiles: list[ServerProfile] = []
        self.syncing: frozenset[int] = ctx.services.sync.syncing.value
        self.last: dict[int, SyncOutcome] = dict(ctx.services.sync.last.value)
        self.dialog: AddSourceDialog | None = None
        self.card_widgets: dict[int, dict[str, QWidget]] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(10)
        header = page_header(tr("more_sources"), ctx)
        header.addWidget(button(tr("action_add_source"), "primary", self._add_clicked))
        outer.addLayout(header)
        self._list = QWidget()
        self._list_box = QVBoxLayout(self._list)
        self._list_box.setContentsMargins(0, 0, 0, 0)
        self._list_box.setSpacing(8)
        outer.addWidget(scroll(self._list), 1)

        ctx.bridge.syncing_changed.connect(self._on_syncing)
        ctx.bridge.sync_last_changed.connect(self._on_last)
        ctx.bridge.sources_changed.connect(self._on_sources_changed)
        self.reload()

    # ------------------------------------------------------------ data

    def _on_sources_changed(self, _count: int) -> None:
        self.reload()

    def reload(self, on_done: Callable[[], None] | None = None) -> None:
        services = self._ctx.services

        def load() -> tuple[list[Source], list[ServerProfile]]:
            own = [s for s in services.index.all_sources() if not s.kind.is_global]
            return own, services.servers.list_profiles()

        def loaded(data: tuple[list[Source], list[ServerProfile]]) -> None:
            self.sources, self.profiles = data
            self._render()
            if on_done is not None:
                on_done()

        self._ctx.run_blocking(load, loaded)

    def _changed(self, on_done: Callable[[], None] | None = None) -> None:
        """After every change: list of "announcements" sources of the updated service, then the view."""

        def refreshed(_r: None) -> None:
            self.reload(on_done)

        self._ctx.run(self._ctx.services.refresh_sources(), refreshed)

    def _on_syncing(self, value: object) -> None:
        if isinstance(value, frozenset):
            self.syncing = value
            self._render()

    def _on_last(self, value: object) -> None:
        if isinstance(value, dict):
            self.last = value
            self.reload()  # pack count, date and last error changed by the synchronization

    def _render(self) -> None:
        clear_layout(self._list_box)
        self.card_widgets = {}
        if not self.sources:
            if self.profiles:
                action = button(tr("action_add_source"), "primary", self._add_clicked)
            else:
                action = button(tr("action_add_server"), "primary", lambda: self._ctx.nav.go.emit("servers"))
            self._list_box.addWidget(EmptyState(tr("sources_empty_title"), tr("sources_empty_body"), action))
            return
        now = now_ms()
        for s in self.sources:
            self._list_box.addWidget(self._card(s, now))
        self._list_box.addStretch(1)

    def _card(self, s: Source, now: int) -> Card:
        card = Card()
        syncing = s.id in self.syncing
        head = QHBoxLayout()
        text = QVBoxLayout()
        text.addWidget(label(s.label))
        meta = [tr(_KIND_LABEL[s.kind]), s.network, s.channel or None, s.bot or None]
        text.addWidget(label(" · ".join(x for x in meta if x), "secondary"))
        head.addLayout(text, 1)
        enabled = QCheckBox()
        enabled.setChecked(s.enabled)
        enabled.setAccessibleName(s.label)
        enabled.toggled.connect(lambda on: self.set_enabled(s, on))
        head.addWidget(enabled)
        card.box.addLayout(head)
        if s.kind is SourceKind.PACKLIST_URL:
            card.box.addWidget(label(s.url, "secondary", wrap=False, selectable=True))
        updated = tr("source_updated", ago_text(s.last_success_at, now)) if s.last_success_at else tr("source_never")
        card.box.addWidget(label(f"{plural('source_packs', s.pack_count, s.pack_count)} · {updated}"))
        if s.kind is SourceKind.CHANNEL_ANNOUNCE:
            card.box.addWidget(label(tr("source_announce_note"), "secondary"))
        widgets: dict[str, QWidget] = {"enabled": enabled}
        if s.last_error:
            e = texts.error(s.last_error)
            err = label(f"{e.what} {e.action} ({s.last_error})", "error")
            card.box.addWidget(err)
            widgets["error"] = err
        outcome = self.last.get(s.id)
        if isinstance(outcome, SyncDone):
            done = label(plural("source_sync_done", outcome.packs, outcome.packs, outcome.skipped))
            card.box.addWidget(done)
            widgets["done"] = done
        row = QHBoxLayout()
        row.setSpacing(8)
        action: QPushButton | None = None
        if s.kind is SourceKind.PACKLIST_URL:
            action = button(tr("source_syncing") if syncing else tr("action_update"), None, lambda: self.sync(s.id))
            action.setEnabled(not syncing and s.enabled)
            widgets["update"] = action
        elif s.kind is SourceKind.FILE_IMPORT:
            action = button(tr("source_syncing") if syncing else tr("action_import_file"), None,
                            lambda: self.choose_file_for(s.id))
            action.setEnabled(not syncing)
            widgets["import"] = action
        if action is not None:
            action.setAccessibleDescription(s.label)
            row.addWidget(action)
        delete = button(tr("action_delete"), "text", lambda: self.confirm_delete(s))
        delete.setAccessibleDescription(s.label)
        widgets["delete"] = delete
        row.addWidget(delete)
        row.addStretch(1)
        card.box.addLayout(row)
        self.card_widgets[s.id] = widgets
        return card

    # ------------------------------------------------------------ actions

    def _add_clicked(self) -> None:
        self.open_add_dialog()

    def open_add_dialog(self, kind: SourceKind = SourceKind.CHANNEL_ANNOUNCE,
                        path: str | None = None) -> AddSourceDialog:
        dlg = AddSourceDialog(self.profiles, self, kind, lambda: self._ctx.nav.go.emit("servers"),
                              Path(path).name if path else "")
        dlg.accepted.connect(lambda: self._dialog_accepted(dlg, path))
        self.dialog = dlg
        dlg.open()
        return dlg

    def _dialog_accepted(self, dlg: AddSourceDialog, path: str | None) -> None:
        if dlg.created is not None:
            self.create_source(dlg.created, path)

    def import_path(self, path: str) -> None:
        """Packlist file dropped onto the window: new "imported file" source with that file.

        The dialog opens already filled in (the bot is mandatory: packs without a bot
        are discarded by the index); with a single profile it is already selected.
        """

        def ready() -> None:
            if not self.profiles:
                self._ctx.nav.toast.emit(tr("source_need_server"))
            self.open_add_dialog(SourceKind.FILE_IMPORT, path)

        self.reload(ready)

    def create_source(self, source: Source, path: str | None = None,
                      on_done: Callable[[int], None] | None = None) -> None:
        """Saves the source; URL: first update; file: imports `path` or asks for the file."""
        index = self._ctx.services.index

        def added(source_id: int) -> None:
            def after() -> None:
                if source.kind is SourceKind.PACKLIST_URL:
                    self.sync(source_id)
                elif source.kind is SourceKind.FILE_IMPORT:
                    if path:
                        self.import_file(source_id, path)
                    else:
                        self.choose_file_for(source_id)
                if on_done is not None:
                    on_done(source_id)

            self._changed(after)

        self._ctx.run_blocking(lambda: index.add_source(source), added)

    def sync(self, source_id: int, on_done: Callable[[SyncOutcome], None] | None = None) -> None:
        self._ctx.run(self._ctx.services.sync.sync_url(source_id), on_done)

    def choose_file_for(self, source_id: int) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("win_choose_file"), "", FILE_FILTER)
        if path:
            self.import_file(source_id, path)

    def import_file(self, source_id: int, path: str, on_done: Callable[[SyncOutcome], None] | None = None) -> None:
        self._ctx.run(self._ctx.services.sync.import_file(source_id, Path(path)), on_done)

    def set_enabled(self, source: Source, enabled: bool, on_done: Callable[[], None] | None = None) -> None:
        index = self._ctx.services.index
        updated = replace(source, enabled=enabled)
        self._ctx.run_blocking(lambda: index.update_source(updated), lambda _r: self._changed(on_done))

    def confirm_delete(self, source: Source) -> None:
        answer = QMessageBox.question(
            self, tr("source_delete_title"), plural("source_delete_body", source.pack_count, source.pack_count,
                                                    source.label),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.delete(source.id)

    def delete(self, source_id: int, on_done: Callable[[], None] | None = None) -> None:
        index = self._ctx.services.index
        self._ctx.run_blocking(lambda: index.delete_source(source_id), lambda _r: self._changed(on_done))


__all__ = ["AddSourceDialog", "SourcesScreen", "bot_ok", "channel_ok"]
