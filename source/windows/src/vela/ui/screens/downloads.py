"""Downloads (port of `DownloadsScreen.kt` and `DownloadExtras.kt`, CONTRACTS §1 and §15).

State, progress (updated by the engine at most twice per second), speed,
estimated time, queue position, `AREA-NNN` error with localized text; actions
follow the allowed transitions. Cancelling with a partial file asks whether to
delete it (never silently). Unsolicited DCC offers are never accepted
automatically. "Open" only on explicit click, with a warning for risky files;
VELA never executes files by itself. Commands go to the engine on the network
loop; SQLite and files in a worker thread.
"""

from __future__ import annotations

import html
import logging
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFocusEvent, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vela.core_dcc import content_safety
from vela.core_dcc.state_machine import DownloadState
from vela.core_irc.xdcc import MAX_PACKS, parse_range, parse_xdcc_command
from vela.data.server_profile import ServerProfile
from vela.download.model import DownloadProgress, DownloadRecord, DownloadRequest, TransitionLog, UnexpectedOffer
from vela.i18n import plural, tr
from vela.services.connections import ConnectionInfo
from vela.ui import texts, theme
from vela.ui.context import UiContext
from vela.ui.icons import glyph
from vela.ui.widgets import (
    Card,
    ClickableCard,
    EmptyState,
    StatTile,
    button,
    clear_layout,
    duration_text,
    label,
    scroll,
    size_text,
    title,
)

log = logging.getLogger(__name__)

ACTIVE = frozenset({
    DownloadState.CONNECTING, DownloadState.JOINING, DownloadState.REQUEST_SENT, DownloadState.OFFER_RECEIVED,
    DownloadState.TRANSFERRING, DownloadState.WAITING_RESUME,
})  # fmt: skip
QUEUED = frozenset({DownloadState.QUEUED_LOCAL, DownloadState.QUEUED_BOT})
RESUME_REJECTED = "DCC-RESUME"
_SHA_STEP = 4 * 1024 * 1024
"""SHA-256 progress reaches the GUI at most every 4 MiB read."""

_GLYPH_STATE = {"active": "download", "queued": "queue", "done": "check", "error": "error", "paused": "pause"}


def state_kind(state: DownloadState) -> str:
    """Visual family of the state (in progress primary, queued warning, completed tertiary...)."""
    if state is DownloadState.COMPLETED:
        return "done"
    if state in (DownloadState.FAILED_FINAL, DownloadState.FAILED_RETRYABLE, DownloadState.CANCELLED):
        return "error" if state is not DownloadState.CANCELLED else "paused"
    if state in (DownloadState.PAUSED_USER, DownloadState.PAUSED_NETWORK):
        return "paused"
    if state in QUEUED:
        return "queued"
    return "active"


def _repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


def display_name(r: DownloadRecord) -> str:
    return r.file_name or r.request.listed_name or f"#{r.request.pack}"


def human(n: int) -> str:
    return size_text(n)


def valid_channel(channel: str) -> bool:
    """Optional channel: empty, or `#`/`&` + 1..49 characters without space, comma, BEL (RFC 2812 §1.3)."""
    return not channel or (
        2 <= len(channel) <= 50 and channel[0] in "#&" and not any(c in " ,\u0007" for c in channel)
    )


def valid_bot(bot: str) -> bool:
    return parse_xdcc_command(f"{bot} xdcc send 1") is not None


def server_name_for(records: list[DownloadRecord], conns: dict[int, ConnectionInfo], network_id: str) -> str:
    """Server name for an accepted offer: active connection, then existing downloads, otherwise the id."""
    if network_id.isdigit():
        info = conns.get(int(network_id))
        if info is not None:
            return info.server_name
    return next((r.request.server_name for r in records if r.request.network_id == network_id), network_id)


def _clipboard(text: str) -> None:
    QGuiApplication.clipboard().setText(text)


# ------------------------------------------------------------------ download card


class DownloadCard(ClickableCard):
    """Download card updated in place (no rebuild on every progress tick)."""

    def __init__(self, screen: DownloadsScreen, r: DownloadRecord) -> None:
        super().__init__()
        self.owner = screen
        self.record = r
        self.progress: DownloadProgress | None = None
        self._actions_key: tuple[object, ...] | None = None
        self.name = label("", "strong", wrap=True)
        self.meta = label("", "secondary")
        self.state = QLabel("")
        self.state_icon = QLabel()
        self.state_icon.setFixedSize(18, 18)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.progress_text = label("", "secondary")
        self.error = label("", "error")
        self.saved = label(tr("dl_saved"), "caption")
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(self.name, 1)
        chip = QHBoxLayout()
        chip.setSpacing(6)
        chip.addWidget(self.state_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        chip.addWidget(self.state, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addLayout(chip)
        self.box.addLayout(head)
        for w in (self.meta, self.bar, self.progress_text, self.error, self.saved):
            self.box.addWidget(w)
        self.action_row = QHBoxLayout()
        self.action_row.setSpacing(6)
        self.box.addSpacing(2)
        self.box.addLayout(self.action_row)
        self.more_menu = QMenu(self)
        self.clicked.connect(lambda: screen.select(self.record.id))
        self.set_record(r)

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.owner.select(self.record.id)

    def set_selected(self, on: bool) -> None:
        self.setProperty("selected", "true" if on else "false")
        _repolish(self)

    def set_record(self, r: DownloadRecord) -> None:
        self.record = r
        name = display_name(r)
        self.name.setText(name)
        self.setAccessibleName(name)
        self.meta.setText(" · ".join(x for x in (r.request.bot, f"#{r.request.pack}", r.request.server_name,
                                                 r.request.channel) if x))
        state_text = texts.download_state(r.state)
        if r.state is DownloadState.QUEUED_BOT and r.queue_position is not None:
            state_text += " · " + tr("dl_queue_pos", r.queue_position)
        self.state.setText(state_text)
        self.state.setAccessibleName(state_text)
        kind = state_kind(r.state)
        self.state.setProperty("state", kind)
        self.bar.setProperty("state", kind)
        role = {"active": "primary", "queued": "warning", "done": "tertiary", "error": "error"}.get(
            kind, "onSurfaceVariant")
        self.state_icon.setPixmap(glyph(_GLYPH_STATE[kind], theme.color(role), 18).pixmap(18, 18))
        _repolish(self.state)
        _repolish(self.bar)
        if r.error_code:
            e = texts.error(r.error_code)
            self.error.setText(" ".join(x for x in (e.what, e.action) if x) + f" ({r.error_code})")
            self.error.setProperty("role", "secondary" if r.state is DownloadState.COMPLETED else "error")
            self.error.style().unpolish(self.error)
            self.error.style().polish(self.error)
        self.error.setVisible(bool(r.error_code))
        self.saved.setVisible(r.state is DownloadState.COMPLETED)
        key = (r.state, r.error_code, r.result_ref)
        if key != self._actions_key:
            self._actions_key = key
            self._build_actions()
        self._render_progress()

    def set_progress(self, p: DownloadProgress | None) -> None:
        if p != self.progress:
            self.progress = p
            self._render_progress()

    def _render_progress(self) -> None:
        r, p = self.record, self.progress
        position = p.position if p is not None else r.offset
        size = r.size
        show = size is not None and size > 0 and (position > 0 or r.state is DownloadState.TRANSFERRING)
        self.bar.setVisible(show)
        self.progress_text.setVisible(show)
        if not show or size is None:
            return
        f = min(1.0, max(0.0, position / size))
        self.bar.setValue(int(f * 1000))
        parts = [f"{human(position)} / {human(size)} ({int(f * 100)} %)"]
        speed = p.bytes_per_second if p is not None and r.state is DownloadState.TRANSFERRING else 0
        if speed > 0:
            parts.append(tr("dl_speed", human(speed)))
            parts.append(tr("dl_eta", duration_text(max(0, size - position) // speed)))
        self.progress_text.setText(" · ".join(parts))

    def _build_actions(self) -> None:
        clear_layout(self.action_row)
        r = self.record
        s = self.owner
        rid = r.id
        add = self.action_row.addWidget
        # Main actions visible (icon + text); service ones in the "More" menu (Hick's law).
        if r.state is DownloadState.TRANSFERRING:
            add(button(tr("action_pause"), None, lambda: s.pause(rid), icon="pause"))
        elif r.state in (DownloadState.PAUSED_USER, DownloadState.PAUSED_NETWORK):
            add(button(tr("action_resume"), "primary", lambda: s.resume(rid), icon="play"))
        elif r.state is DownloadState.FAILED_RETRYABLE:
            if r.error_code == RESUME_REJECTED:
                add(button(tr("action_restart_zero"), "primary", lambda: s.restart_from_zero(rid), icon="refresh"))
            else:
                add(button(tr("action_retry"), "primary", lambda: s.retry(rid), icon="refresh"))
        if not r.state.terminal:
            add(button(tr("action_cancel_download"), "text", lambda: s.ask_cancel(rid), icon="close"))
        if r.state is DownloadState.COMPLETED and r.result_ref:
            add(button(tr("action_open_file"), "primary", lambda: s.open_file(rid), icon="open"))
            add(button(tr("win_open_folder"), None, lambda: s.open_folder(rid), icon="folder"))
        if r.state.terminal:
            add(button(tr("action_remove"), "text", lambda: s.remove(rid), icon="delete"))
        self.action_row.addStretch(1)
        self.more_menu.clear()
        menu_items: list[tuple[str, str, Callable[[], None]]] = []
        if r.state is DownloadState.COMPLETED and r.result_ref:
            menu_items += [(tr("action_copy_path"), "copy", lambda: s.copy_path(rid)),
                           (tr("action_sha256"), "shield", lambda: s.show_sha(rid))]
        menu_items += [(tr("action_copy_name"), "copy", lambda: s.copy_name(rid)),
                       (tr("action_diagnostics"), "info", lambda: s.show_diagnostics(rid))]
        for text, icon_name, fn in menu_items:
            act = self.more_menu.addAction(glyph(icon_name, theme.color("onSurfaceVariant"), 16), text)
            act.triggered.connect(lambda _c=False, f=fn: f())
        more = button("", "icon", tooltip=tr("nav_more"), icon="more")
        more.setMenu(self.more_menu)
        more.setStyleSheet("QPushButton::menu-indicator { image: none; width: 0; }")
        add(more)

    def action_texts(self) -> list[str]:
        """Texts of all available actions: visible buttons and "More" menu entries."""
        out: list[str] = []
        for i in range(self.action_row.count()):
            item = self.action_row.itemAt(i)
            w = item.widget() if item is not None else None
            if isinstance(w, QPushButton) and w.text():
                out.append(w.text())
        out += [a.text() for a in self.more_menu.actions()]
        return out

    def action(self, text: str) -> QPushButton:
        for i in range(self.action_row.count()):
            item = self.action_row.itemAt(i)
            w = item.widget() if item is not None else None
            if isinstance(w, QPushButton) and w.text() == text:
                return w
        raise KeyError(text)


class UnexpectedOfferCard(Card):
    """Unsolicited DCC offer (CONTRACTS §15): the user decides; if accepted it still goes through validation."""

    def __init__(self, o: UnexpectedOffer, on_accept: Callable[[], None], on_reject: Callable[[], None]) -> None:
        super().__init__()
        self.offer = o
        self.box.addWidget(label(tr("unexpected_title"), "warning"))
        size = human(o.size) if o.size is not None else "?"
        self.box.addWidget(label(tr("unexpected_body", o.nick, o.file_name, size)))
        row = QHBoxLayout()
        self.accept_button = button(tr("unexpected_accept"), None, on_accept)
        self.reject_button = button(tr("unexpected_reject"), "text", on_reject)
        row.addWidget(self.accept_button)
        row.addWidget(self.reject_button)
        row.addStretch(1)
        self.box.addLayout(row)


# ------------------------------------------------------------------ dialogs


class Sha256Dialog(QDialog):
    """SHA-256 of the published file, computed in a worker thread with progress; closing cancels it."""

    class Cancelled(Exception):
        """Computation interrupted by the user."""

    def __init__(self, ctx: UiContext, path: str, file_name: str, size: int | None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle(tr("sha_title"))
        self.setMinimumWidth(480)
        self.hash: str | None = None
        self.failed = False
        self._cancel = threading.Event()
        box = QVBoxLayout(self)
        box.addWidget(label(file_name, "secondary", selectable=True))
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        if size is not None and size > 0:
            self.bar.setRange(0, 1000)
        else:
            self.bar.setRange(0, 0)  # indeterminate
        self._size = size
        box.addWidget(self.bar)
        self.status = label(tr("sha_computing"), "secondary")
        box.addWidget(self.status)
        self.digest_label = label("", "mono", selectable=True)
        self.digest_label.hide()
        box.addWidget(self.digest_label)
        buttons = QDialogButtonBox()
        self.copy_button = buttons.addButton(tr("action_copy"), QDialogButtonBox.ButtonRole.ActionRole)
        self.copy_button.clicked.connect(self._copy)
        self.copy_button.hide()
        close = buttons.addButton(tr("action_close"), QDialogButtonBox.ButtonRole.RejectRole)
        close.clicked.connect(self.reject)
        box.addWidget(buttons)
        self.finished.connect(lambda _r: self._cancel.set())
        self.ctx.run_blocking(lambda: self._compute(Path(path)), self._done, self._error)

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def _compute(self, path: Path) -> str:  # worker thread
        last = [0]

        def on_progress(n: int) -> None:
            if self._cancel.is_set():
                raise Sha256Dialog.Cancelled
            if n - last[0] >= _SHA_STEP:
                last[0] = n
                self.ctx.ui.post(lambda: self._progress(n))

        with path.open("rb") as f:
            return content_safety.sha256(f, on_progress)

    def _progress(self, n: int) -> None:
        if self._size and not self.cancelled:
            self.bar.setValue(min(1000, int(n * 1000 / self._size)))

    def _done(self, digest: str) -> None:
        if self.cancelled:
            return
        self.hash = digest
        self.bar.hide()
        self.status.hide()
        self.digest_label.setText(digest)
        self.digest_label.show()
        self.copy_button.show()

    def _error(self, exc: BaseException) -> None:
        if isinstance(exc, Sha256Dialog.Cancelled) or self.cancelled:
            return
        log.warning("SHA-256 not computed: %s", type(exc).__name__)
        self.failed = True
        self.bar.hide()
        self.status.setText(tr("sha_failed"))
        self.status.setProperty("role", "error")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _copy(self) -> None:
        if self.hash:
            _clipboard(self.hash)
            self.ctx.nav.toast.emit(tr("copied"))


class DiagnosticsDialog(QDialog):
    """Recorded transitions of the download (CONTRACTS §1), most recent first; read in a worker thread."""

    def __init__(self, ctx: UiContext, r: DownloadRecord, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("diag_title"))
        self.resize(640, 420)
        box = QVBoxLayout(self)
        box.addWidget(label(tr("diag_header", r.request.bot, r.request.pack, r.attempts, human(r.offset),
                               r.error_code or "—"), "secondary", selectable=True))
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setProperty("role", "mono")
        self.text.setPlainText(tr("diag_loading"))
        box.addWidget(self.text, 1)
        buttons = QDialogButtonBox()
        buttons.addButton(tr("action_close"), QDialogButtonBox.ButtonRole.RejectRole).clicked.connect(self.reject)
        box.addWidget(buttons)
        store = ctx.services.download_store
        ctx.run_blocking(lambda: store.log_for(r.id), self._show)

    def _show(self, entries: list[TransitionLog]) -> None:
        if not entries:
            self.text.setPlainText(tr("diag_empty"))
            return
        lines: list[str] = []
        for e in entries:  # already most recent first
            when = datetime.fromtimestamp(e.at_ms / 1000).strftime("%d/%m %H:%M:%S")
            to = e.to_state.name if e.to_state is not None else "·"
            line = f"{when}  {e.from_state.name} —{e.event}→ {to}"
            if e.note:
                line += f"\n  {e.note}"
            lines.append(line)
        self.text.setPlainText("\n".join(lines))


class ManualAddDialog(QDialog):
    """Manual add: pasted command or fields; nothing starts until Download is pressed."""

    def __init__(self, ctx: UiContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle(tr("manual_title"))
        self.setMinimumWidth(460)
        box = QVBoxLayout(self)
        form = QFormLayout()
        self.paste = QLineEdit()
        self.paste.setAccessibleName(tr("manual_paste"))
        self.paste.textChanged.connect(self._pasted)
        form.addRow(tr("manual_paste"), self.paste)
        form.addRow("", label(tr("manual_paste_hint"), "secondary"))
        self.server = QComboBox()
        self.server.setAccessibleName(tr("pasted_choose_server"))
        self.server.setPlaceholderText(tr("pasted_choose_server"))
        self.server.currentIndexChanged.connect(lambda _i: self._validate())
        form.addRow(tr("meta_network"), self.server)
        self.no_server = label(tr("pasted_no_server"), "error")
        self.no_server.hide()
        form.addRow("", self.no_server)
        self.channel = QLineEdit()
        self.channel.setAccessibleName(tr("manual_channel"))
        form.addRow(tr("manual_channel"), self.channel)
        self.bot = QLineEdit()
        self.bot.setAccessibleName(tr("manual_bot"))
        form.addRow(tr("manual_bot"), self.bot)
        self.packs = QLineEdit()
        self.packs.setAccessibleName(tr("manual_packs"))
        form.addRow(tr("manual_packs"), self.packs)
        form.addRow("", label(tr("manual_packs_hint", MAX_PACKS), "secondary"))
        for f in (self.channel, self.bot, self.packs):
            f.textChanged.connect(lambda _t: self._validate())
        box.addLayout(form)
        buttons = QDialogButtonBox()
        self.ok = buttons.addButton(tr("action_download"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.ok.setProperty("kind", "primary")
        self.ok.clicked.connect(self._submit)
        buttons.addButton(tr("action_cancel"), QDialogButtonBox.ButtonRole.RejectRole).clicked.connect(self.reject)
        box.addWidget(buttons)
        self._validate()
        servers = ctx.services.servers
        ctx.run_blocking(servers.list_profiles, self._profiles)

    def _profiles(self, profiles: list[ServerProfile]) -> None:
        self.server.clear()
        for p in profiles:
            self.server.addItem(p.name, p.id)
        self.server.setCurrentIndex(0 if len(profiles) == 1 else -1)
        self.no_server.setVisible(not profiles)
        self.server.setEnabled(bool(profiles))
        self._validate()

    def _pasted(self, text: str) -> None:
        cmd = parse_xdcc_command(text)
        if cmd is not None:
            self.bot.setText(cmd.bot)
            self.packs.setText(",".join(str(p) for p in cmd.packs))

    def _mark(self, field: QLineEdit, bad: bool) -> None:
        field.setProperty("invalid", "true" if bad else "false")
        field.style().unpolish(field)
        field.style().polish(field)

    def _validate(self) -> bool:
        bot = self.bot.text().strip()
        packs = self.packs.text().strip()
        channel = self.channel.text().strip()
        bot_ok = valid_bot(bot)
        pack_list = parse_range(packs) if packs else None
        chan_ok = valid_channel(channel)
        self._mark(self.bot, bool(bot) and not bot_ok)
        self._mark(self.packs, bool(packs) and pack_list is None)
        self._mark(self.channel, not chan_ok)
        ok = self.server.currentIndex() >= 0 and bot_ok and pack_list is not None and chan_ok
        self.ok.setEnabled(ok)
        return ok

    def _submit(self) -> None:
        if not self._validate():
            return
        idx = self.server.currentIndex()
        profile_id = int(self.server.itemData(idx))
        server_name = self.server.itemText(idx)
        bot = self.bot.text().strip()
        channel = self.channel.text().strip() or None
        pack_list = parse_range(self.packs.text().strip()) or ()
        engine = self.ctx.services.engine

        async def enqueue_all() -> None:
            for n in pack_list:
                await engine.enqueue(DownloadRequest(str(profile_id), server_name, channel, bot, n, None, None))

        self.ctx.run(enqueue_all(), lambda _r: self.ctx.nav.toast.emit(tr("download_queued")))
        self.accept()


def risky_message(parent: QWidget | None, file_name: str) -> tuple[QMessageBox, QAbstractButton]:
    """Warning before opening executables, scripts, packages or documents with macros (real extension highlighted)."""
    a = content_safety.assess(file_name)
    ext = a.extension
    base = file_name[: len(file_name) - len(ext)] if ext else file_name
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(tr("risky_title"))
    box.setTextFormat(Qt.TextFormat.RichText)
    body = [f"<p><tt>{_esc(base)}<b>{_esc(ext.upper())}</b></tt></p>", f"<p>{_esc(tr('risky_body', ext.upper()))}</p>"]
    if a.disguised:
        body.append(f"<p><b>{_esc(tr('risky_disguised'))}</b></p>")
    box.setText("".join(body))
    open_anyway = box.addButton(tr("risky_open_anyway"), QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(box.addButton(tr("action_cancel"), QMessageBox.ButtonRole.RejectRole))
    return box, open_anyway


def _esc(s: str) -> str:
    return html.escape(s)


# ------------------------------------------------------------------ screen


class DownloadsScreen(QWidget):
    """List of downloads with per-state actions, unexpected offers, manual add, Del to remove."""

    def __init__(self, ctx: UiContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.records: dict[int, DownloadRecord] = {}
        self.progress: dict[int, DownloadProgress] = {}
        self.conns: dict[int, ConnectionInfo] = {}
        self.cards: dict[int, DownloadCard] = {}
        self._order: list[int] = []
        self.selected: int | None = None
        self.dialog: QDialog | None = None
        """Most recently opened dialog (non-blocking: `open()`), also useful to tests."""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        head.setContentsMargins(24, 16, 24, 4)
        head.addWidget(title(tr("nav_downloads")))
        head.addStretch(1)
        self.clear_button = button(tr("action_remove_finished"), "text", self.ask_remove_finished, icon="delete")
        self.add_button = button(tr("manual_title"), "primary", self.open_manual, icon="add")
        head.addWidget(self.clear_button)
        head.addWidget(self.add_button)
        outer.addLayout(head)
        # Always-visible summary: active, queued, total speed.
        self.summary = label("")
        self.summary.hide()  # equivalent text for assistive technologies, shown as tiles
        tiles = QHBoxLayout()
        tiles.setContentsMargins(24, 8, 24, 8)
        tiles.setSpacing(12)
        self.tile_active = StatTile(tr("win_stat_active"), "0", "download", "primary")
        self.tile_queued = StatTile(tr("win_stat_queued"), "0", "queue", "warning")
        self.tile_speed = StatTile(tr("win_stat_speed"), "–", "speed", "secondary")
        for t in (self.tile_active, self.tile_queued, self.tile_speed):
            tiles.addWidget(t, 1)
        outer.addLayout(tiles)
        self.offers = QVBoxLayout()
        self.offers.setContentsMargins(24, 0, 24, 0)
        outer.addLayout(self.offers)
        self.empty = EmptyState(tr("downloads_empty_title"), tr("downloads_empty_body"), icon="download")
        outer.addWidget(self.empty, 1)
        content = QWidget()
        self.list_box = QVBoxLayout(content)
        self.list_box.setContentsMargins(24, 8, 24, 24)
        self.list_box.setSpacing(8)
        self.list_box.addStretch(1)
        self.area = scroll(content)
        outer.addWidget(self.area, 1)

        self.delete_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self)
        self.delete_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.delete_shortcut.activated.connect(self.remove_selected)

        ctx.bridge.records_changed.connect(self._on_records)
        ctx.bridge.progress_changed.connect(self._on_progress)
        ctx.bridge.unexpected_changed.connect(self._on_unexpected)
        ctx.bridge.connections_changed.connect(self._on_conns)
        e = ctx.services.engine
        self._on_records(e.records.value)
        self._on_progress(e.progress.value)
        self._on_unexpected(e.unexpected_offers.value)

    # --- updates from the engine

    def _on_records(self, records: dict[int, DownloadRecord]) -> None:
        self.records = dict(records)
        order = [r.id for r in sorted(records.values(), key=lambda r: (r.created_at, r.id), reverse=True)]
        for rid in [k for k in self.cards if k not in records]:
            gone = self.cards.pop(rid)
            self.list_box.removeWidget(gone)
            gone.deleteLater()
            if self.selected == rid:
                self.selected = None
        for rid in order:
            r = records[rid]
            card = self.cards.get(rid)
            if card is None:
                card = DownloadCard(self, r)
                card.set_progress(self.progress.get(rid))
                self.cards[rid] = card
            elif card.record != r:
                card.set_record(r)
        if order != self._order:
            for rid in order:
                self.list_box.removeWidget(self.cards[rid])
            for i, rid in enumerate(order):
                self.list_box.insertWidget(i, self.cards[rid])
            self._order = order
        values = list(records.values())
        active = sum(1 for r in values if r.state in ACTIVE)
        queued = sum(1 for r in values if r.state in QUEUED)
        self.summary.setText(tr("downloads_summary", active, queued))
        self.tile_active.set_value(str(active))
        self.tile_queued.set_value(str(queued))
        self.tile_active.setAccessibleName(self.summary.text())
        self.clear_button.setVisible(any(r.state.terminal for r in values))
        self.empty.setVisible(not values)
        self.area.setVisible(bool(values))

    def _on_progress(self, progress: dict[int, DownloadProgress]) -> None:
        self.progress = dict(progress)
        for rid, card in self.cards.items():
            card.set_progress(progress.get(rid))
        total = sum(p.bytes_per_second for rid, p in progress.items()
                    if (r := self.records.get(rid)) is not None and r.state is DownloadState.TRANSFERRING)
        self.tile_speed.set_value(tr("dl_speed", human(total)) if total > 0 else "–")

    def _on_conns(self, conns: dict[int, ConnectionInfo]) -> None:
        self.conns = dict(conns)

    def _on_unexpected(self, offers: tuple[UnexpectedOffer, ...]) -> None:
        clear_layout(self.offers)
        for o in offers:
            self.offers.addWidget(UnexpectedOfferCard(o, self._accepter(o), self._rejecter(o)))

    def _accepter(self, o: UnexpectedOffer) -> Callable[[], None]:
        return lambda: self.accept_offer(o.id, o.network_id)

    def _rejecter(self, o: UnexpectedOffer) -> Callable[[], None]:
        return lambda: self.reject_offer(o.id)

    # --- selection and keyboard

    def select(self, rid: int) -> None:
        if self.selected == rid:
            return
        old = self.cards.get(self.selected) if self.selected is not None else None
        if old is not None:
            old.set_selected(False)
        self.selected = rid
        card = self.cards.get(rid)
        if card is not None:
            card.set_selected(True)

    def remove_selected(self) -> None:
        """Del: removes the selected download if it is finished (the others must be cancelled first)."""
        r = self.records.get(self.selected) if self.selected is not None else None
        if r is not None and r.state.terminal:
            self.remove(r.id)

    # --- commands to the engine (network loop)

    def pause(self, rid: int) -> None:
        self.ctx.run(self.ctx.services.engine.pause(rid))

    def resume(self, rid: int) -> None:
        self.ctx.run(self.ctx.services.engine.resume(rid))

    def retry(self, rid: int) -> None:
        self.ctx.run(self.ctx.services.engine.retry(rid))

    def restart_from_zero(self, rid: int) -> None:
        self.ctx.run(self.ctx.services.engine.restart_from_zero(rid))

    def remove(self, rid: int) -> None:
        self.ctx.run(self.ctx.services.engine.remove(rid))

    def cancel(self, rid: int, delete_part: bool) -> None:
        self.ctx.run(self.ctx.services.engine.cancel(rid, delete_part))

    def accept_offer(self, offer_id: int, network_id: str) -> None:
        name = server_name_for(list(self.records.values()), self.conns, network_id)
        self.ctx.run(self.ctx.services.engine.accept_unexpected(offer_id, name))

    def reject_offer(self, offer_id: int) -> None:
        engine = self.ctx.services.engine
        self.ctx.runtime.call(lambda: engine.reject_unexpected(offer_id))

    # --- actions with confirmation

    def _open_dialog(self, dlg: QDialog) -> None:
        self.dialog = dlg
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.open()

    def ask_cancel(self, rid: int) -> None:
        """With a partial file asks whether to delete or keep it; without one, cancels immediately."""
        r = self.records.get(rid)
        if r is None:
            return
        if r.offset <= 0:
            self.cancel(rid, delete_part=False)
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(tr("cancel_title"))
        box.setText(tr("cancel_body", human(r.offset)))
        delete = box.addButton(tr("cancel_delete_part"), QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton(tr("cancel_keep_part"), QMessageBox.ButtonRole.AcceptRole)
        back = box.addButton(tr("action_close"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(back)

        def chosen(b: QAbstractButton) -> None:
            if b is delete:
                self.cancel(rid, delete_part=True)
            elif b is keep:
                self.cancel(rid, delete_part=False)

        box.buttonClicked.connect(chosen)
        self._open_dialog(box)

    def ask_remove_finished(self) -> None:
        done = [r.id for r in self.records.values() if r.state.terminal]
        if not done:
            return
        box = QMessageBox(self)
        box.setWindowTitle(tr("action_remove_finished"))
        box.setText(plural("remove_finished_body", len(done), len(done)))
        ok = box.addButton(tr("action_remove"), QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(box.addButton(tr("action_cancel"), QMessageBox.ButtonRole.RejectRole))

        def chosen(b: QAbstractButton) -> None:
            if b is ok:
                for rid in done:
                    self.remove(rid)

        box.buttonClicked.connect(chosen)
        self._open_dialog(box)

    def open_manual(self) -> None:
        self._open_dialog(ManualAddDialog(self.ctx, self))

    def show_diagnostics(self, rid: int) -> None:
        r = self.records.get(rid)
        if r is not None:
            self._open_dialog(DiagnosticsDialog(self.ctx, r, self))

    def show_sha(self, rid: int) -> None:
        r = self.records.get(rid)
        if r is not None and r.result_ref:
            self._open_dialog(Sha256Dialog(self.ctx, r.result_ref, display_name(r), r.size, self))

    def copy_name(self, rid: int) -> None:
        r = self.records.get(rid)
        if r is not None:
            _clipboard(display_name(r))
            self.ctx.nav.toast.emit(tr("copied"))

    def copy_path(self, rid: int) -> None:
        r = self.records.get(rid)
        if r is not None and r.result_ref:
            _clipboard(r.result_ref)
            self.ctx.nav.toast.emit(tr("copied"))

    def open_file(self, rid: int) -> None:
        """"Open": only on explicit click; for risky files the warning first (never automatic execution)."""
        r = self.records.get(rid)
        if r is None or r.state is not DownloadState.COMPLETED or not r.result_ref:
            return
        path = r.result_ref
        if content_safety.assess(r.file_name or Path(path).name).risky:
            box, open_anyway = risky_message(self, r.file_name or Path(path).name)
            box.buttonClicked.connect(lambda b: self._launch(path) if b is open_anyway else None)
            self._open_dialog(box)
            return
        self._launch(path)

    def open_folder(self, rid: int) -> None:
        r = self.records.get(rid)
        if r is not None and r.result_ref:
            self._launch(str(Path(r.result_ref).parent))

    def _launch(self, path: str) -> None:
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            self.ctx.nav.toast.emit(tr("open_no_app"))


__all__ = [
    "DiagnosticsDialog",
    "DownloadCard",
    "DownloadsScreen",
    "ManualAddDialog",
    "Sha256Dialog",
    "UnexpectedOfferCard",
    "display_name",
    "risky_message",
    "server_name_for",
    "valid_bot",
    "valid_channel",
]
