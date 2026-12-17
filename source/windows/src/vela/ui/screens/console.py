"""Raw log per server, manual sending of IRC commands and log export (port of
`ConsoleScreen.kt` and `diagnostics/LogExporter.kt`).

Masked preview before sending and explicit confirmation ("Try in console":
never an automatic send). Export is manual only, to the file chosen by the
user, with every line masked; nothing is sent over the network.
"""

from __future__ import annotations

import logging
import platform
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from vela import __version__
from vela.brand import NAME
from vela.core_irc import masker, parser
from vela.core_irc.connection_sm import ConnState
from vela.core_irc.explainer import Direction
from vela.core_irc.log_masker import LogMasker
from vela.download.model import DownloadRecord, TransitionLog
from vela.i18n import tr
from vela.services.app_logging import BACKUPS, FILE_NAME
from vela.services.connections import ConnectionInfo, PanelEntry
from vela.ui.context import UiContext
from vela.ui.screens.more import page_header
from vela.ui.widgets import button, label

EXPORT_FILE_NAME = "vela-log.txt"
log = logging.getLogger(__name__)


def _fmt(at_ms: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at_ms / 1000))


def app_log_lines(log_dir: Path) -> list[str]:
    """Rotating log lines from oldest to newest (`vela.log.3` ... `vela.log`)."""
    files = [log_dir / f"{FILE_NAME}.{i}" for i in range(BACKUPS, 0, -1)] + [log_dir / FILE_NAME]
    lines: list[str] = []
    for f in files:
        if f.is_file():
            lines += f.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines


def build_export(
    entries: Iterable[PanelEntry],
    downloads: Iterable[DownloadRecord],
    transitions: Iterable[TransitionLog],
    app_log: Iterable[str],
    *,
    now_ms: int,
    mask_secrets: Callable[[str], str],
) -> str:
    """Export text, same format as `LogExporter.build` plus the app log (Windows only).

    Every line first goes through `mask_secrets` (profile secrets, `AppServices.mask`) and then through a
    dedicated `LogMasker` that replaces nicks, channels, file names, hosts and IPs with stable placeholders.
    """
    entries = list(entries)
    records = sorted(downloads, key=lambda r: r.created_at)
    log_lines = list(app_log)
    m = LogMasker()
    for r in records:
        m.known_nick(r.request.bot)
        if r.file_name:
            m.known_file(r.file_name)
        if r.request.listed_name:
            m.known_file(r.request.listed_name)
        m.known_server(r.request.server_name)
    for e in entries:
        m.known_server(e.server_name)
        m.learn(mask_secrets(e.wire_text))

    def mask(s: str) -> str:
        return m.mask(mask_secrets(s))

    out: list[str] = [
        f"{NAME} {__version__} · Windows {platform.release()} · {_fmt(now_ms)}",
        "# Masked data: nicks, channels, file names, hosts, IPs and credentials are replaced by placeholders.",
        "",
        f"## Command panel ({len(entries)})",
    ]
    for e in entries:
        arrow = ">> " if e.direction is Direction.OUT else "<< "
        origin = f"  [{e.origin}]" if e.origin else ""
        out.append(f"{_fmt(e.at_ms)} {mask(e.server_name)} {arrow}{mask(e.wire_text)}{origin}")
    out += ["", f"## Downloads ({len(records)})"]
    by_id: dict[int, list[TransitionLog]] = {}
    for t in transitions:
        by_id.setdefault(t.download_id, []).append(t)
    for r in records:
        size = f"/{r.size}" if r.size is not None else ""
        err = f" · {r.error_code}" if r.error_code else ""
        name = mask(r.file_name or r.request.listed_name or "?")
        out.append(f"#{r.id} {name} · {r.state.name} · offset {r.offset}{size}{err}")
        for t in by_id.get(r.id, []):
            to = t.to_state.name if t.to_state is not None else "·"
            note = f"  {mask(t.note)}" if t.note else ""
            out.append(f"   {_fmt(t.at_ms)} {t.from_state.name} —{t.event}→ {to}{note}")
    out += ["", f"## App log ({len(log_lines)})"]
    out += [mask(line) for line in log_lines]
    return "\n".join(out) + "\n"


class ConsoleScreen(QWidget):
    def __init__(self, ctx: UiContext) -> None:
        super().__init__()
        self._ctx = ctx
        self.entries: tuple[PanelEntry, ...] = ctx.services.command_log.entries.value
        self.connections: dict[int, ConnectionInfo] = dict(ctx.services.connections.connections.value)
        self.records: Mapping[int, DownloadRecord] = ctx.services.engine.records.value
        self.selected: int | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(8)
        header = page_header(tr("console_title"), ctx)
        self.export_button = button(tr("export_logs"), None, self.request_export)
        header.addWidget(self.export_button)
        outer.addLayout(header)

        self.no_server = label(tr("console_no_server"))
        outer.addWidget(self.no_server)
        self.server = QComboBox()
        self.server.setAccessibleName(tr("more_servers"))
        self.server.currentIndexChanged.connect(self._server_chosen)
        outer.addWidget(self.server)

        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(mono)
        self.log_view.setAccessibleName(tr("console_title"))
        self.log_view.setPlaceholderText(tr("console_empty"))
        outer.addWidget(self.log_view, 1)

        self.preview = label("", "mono")
        outer.addWidget(self.preview)
        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setFont(mono)
        self.input.setPlaceholderText(tr("console_input_label"))
        self.input.setAccessibleName(tr("console_input_label"))
        self.input.textChanged.connect(lambda _t: self._update_preview())
        self.input.returnPressed.connect(self.request_send)
        row.addWidget(self.input, 1)
        self.send_button = button(tr("action_send"), "primary", self.request_send)
        row.addWidget(self.send_button)
        outer.addLayout(row)

        ctx.bridge.connections_changed.connect(self._on_connections)
        ctx.bridge.panel_changed.connect(self._on_panel)
        ctx.bridge.records_changed.connect(self._on_records)
        ctx.nav.console_prefill.connect(self.prefill)
        self._refresh_servers()
        self._update_preview()

    # ------------------------------------------------------------ state

    def active(self) -> list[ConnectionInfo]:
        return [c for c in self.connections.values() if c.state is not ConnState.DISCONNECTED]

    def current(self) -> ConnectionInfo | None:
        active = self.active()
        return next((c for c in active if c.profile_id == self.selected), active[0] if active else None)

    def _on_connections(self, value: object) -> None:
        if isinstance(value, dict):
            self.connections = value
            self._refresh_servers()

    def _on_panel(self, value: object) -> None:
        if isinstance(value, tuple):
            self.entries = value
            self._render_log()

    def _on_records(self, value: object) -> None:
        if isinstance(value, dict):
            self.records = value

    def _refresh_servers(self) -> None:
        active = self.active()
        cur = self.current()
        self.server.blockSignals(True)
        self.server.clear()
        for c in active:
            self.server.addItem(c.server_name, c.profile_id)
        if cur is not None:
            self.server.setCurrentIndex(self.server.findData(cur.profile_id))
        self.server.blockSignals(False)
        has = cur is not None
        self.no_server.setVisible(not has)
        self.server.setVisible(len(active) > 1)
        for w in (self.log_view, self.preview, self.input):
            w.setVisible(has)
        self._render_log()
        self._update_preview()

    def _server_chosen(self, index: int) -> None:
        if index >= 0:
            self.selected = int(self.server.itemData(index))
            self._render_log()

    def lines(self) -> list[str]:
        cur = self.current()
        if cur is None:
            return []
        nid = str(cur.profile_id)
        return [("→ " if e.direction is Direction.OUT else "← ") + e.wire_text
                for e in self.entries if e.network_id == nid]

    def _render_log(self) -> None:
        bar = self.log_view.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4
        self.log_view.setPlainText("\n".join(self.lines()))
        if at_end:
            bar.setValue(bar.maximum())

    # ------------------------------------------------------------ sending

    def prefill(self, text: str) -> None:
        """"Try in console" from the command panel: the command is only typed, sending still needs confirmation."""
        self.input.setText(text.replace("\r", "").replace("\n", ""))
        self.input.setFocus()

    def preview_text(self) -> str | None:
        """Masked command that will be sent, `None` if the line is empty or invalid."""
        line = self.input.text().strip()
        msg = parser.parse(line) if line else None
        return masker.mask_line(msg) if msg is not None else None

    def _update_preview(self) -> None:
        pv = self.preview_text()
        if pv is not None:
            self.preview.setText(tr("console_preview", pv))
            self.preview.setProperty("role", "mono")
        elif self.input.text().strip():
            self.preview.setText(tr("console_invalid"))
            self.preview.setProperty("role", "error")
        else:
            self.preview.setText("")
        self.preview.style().unpolish(self.preview)
        self.preview.style().polish(self.preview)
        self.send_button.setEnabled(pv is not None and self.current() is not None)

    def request_send(self) -> None:
        pv = self.preview_text()
        if pv is None or self.current() is None:
            return
        box = QMessageBox(QMessageBox.Icon.Question, tr("console_confirm_title"),
                          f"{tr('console_confirm_body')}\n\n{pv}", parent=self)
        send = box.addButton(tr("action_send"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("action_cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is send:
            self.send_confirmed()

    def send_confirmed(self, on_done: Callable[[bool], None] | None = None) -> None:
        """Send after confirmation; if the connection closed in the meantime the command goes back into the field."""
        cur = self.current()
        line = self.input.text().strip()
        if cur is None or parser.parse(line) is None:
            return
        self.input.clear()

        def ok(_r: None) -> None:
            if on_done is not None:
                on_done(True)

        def failed(exc: BaseException) -> None:
            log.info("console command not sent: %s", type(exc).__name__)
            self.input.setText(line)
            self._ctx.nav.toast.emit(tr("console_no_server"))
            if on_done is not None:
                on_done(False)

        self._ctx.run(self._ctx.services.connections.send_raw(cur.profile_id, line), ok, failed)

    # ------------------------------------------------------------ export

    def request_export(self) -> None:
        box = QMessageBox(QMessageBox.Icon.Information, tr("export_logs"), tr("export_warning"), parent=self)
        choose = box.addButton(tr("export_choose"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("action_cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not choose:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("export_logs"), EXPORT_FILE_NAME, "*.txt")
        if path:
            self.export_to(path)

    def export_to(self, path: str, on_done: Callable[[bool], None] | None = None) -> None:
        """Builds and writes the export in a worker thread; result in the status bar."""
        services = self._ctx.services
        entries = self.entries
        records = list(self.records.values())

        def work() -> None:
            text = build_export(entries, records, services.download_store.all_log(),
                                app_log_lines(services.log_dir), now_ms=int(time.time() * 1000),
                                mask_secrets=services.mask)
            Path(path).write_text(text, encoding="utf-8")

        def ok(_r: None) -> None:
            self._ctx.nav.toast.emit(tr("export_done"))
            if on_done is not None:
                on_done(True)

        def failed(exc: BaseException) -> None:
            log.warning("log export failed", exc_info=exc)
            self._ctx.nav.toast.emit(tr("export_failed"))
            if on_done is not None:
                on_done(False)

        self._ctx.run_blocking(work, ok, failed)
