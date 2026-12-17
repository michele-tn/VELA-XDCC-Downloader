"""Channel directory: known networks and channels, favorites and exclusions from global search (M6_DESIGN.md §4, §5).

Sources: the user's server profiles, replies to ``LIST`` (automatic after
connecting or on request, with confirmation) and global index feeds. Channels
removed from a feed are marked, never silently deleted.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vela.core_irc.connection_sm import ConnState
from vela.data.directory import DirChannel, DirNetwork, Origin
from vela.i18n import plural, tr
from vela.services.channel_lists import ListProgress
from vela.ui.context import UiContext
from vela.ui.screens.more import page_header
from vela.ui.widgets import EmptyState, button, label

MAX_ROWS = 2000
"""Rows shown (sorted by favorites and users); the filter narrows the list."""

_ORIGIN_KEYS = {Origin.USER: "directory_origin_user", Origin.LIST: "directory_origin_list",
                Origin.FEED: "directory_origin_feed"}  # fmt: skip


@dataclass(frozen=True, slots=True)
class _Data:
    networks: list[DirNetwork]
    channels: list[DirChannel]


class DirectoryScreen(QWidget):
    def __init__(self, ctx: UiContext) -> None:
        super().__init__()
        self.ctx = ctx
        self._data = _Data([], [])
        self._network_id: int | None = None
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 20, 24, 20)
        box.setSpacing(10)
        box.addLayout(page_header(tr("directory_title"), ctx))
        box.addWidget(label(tr("directory_desc"), "secondary"))

        top = QHBoxLayout()
        self.network = QComboBox()
        self.network.setAccessibleName(tr("search_scope_network"))
        self.network.activated.connect(self._network_picked)
        top.addWidget(self.network, 1)
        self.exclude_network = QCheckBox(tr("directory_exclude"))
        self.exclude_network.clicked.connect(self._toggle_network)
        top.addWidget(self.exclude_network)
        self.load_list = button(tr("directory_load_list"), None, self._load_list, icon="refresh")
        top.addWidget(self.load_list)
        box.addLayout(top)
        self.status = label("", "secondary")
        box.addWidget(self.status)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText(tr("directory_filter"))
        self.filter.setAccessibleName(tr("directory_filter"))
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(lambda _t: self.reload())
        box.addWidget(self.filter)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([
            tr("directory_favorite"), tr("directory_exclude"), tr("search_scope_channel"), "#",
            tr("directory_topic"), tr("directory_origin"),
        ])  # fmt: skip
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        for col in (0, 1, 3):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.itemChanged.connect(self._item_changed)
        box.addWidget(self.table, 1)
        self.empty = EmptyState(tr("directory_title"), tr("directory_empty"), icon="globe")
        box.addWidget(self.empty)

        ctx.bridge.channel_list_changed.connect(self._on_progress)
        ctx.bridge.connections_changed.connect(lambda _c: self._render_header())
        self.reload()

    # --- data -------------------------------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.reload()

    def reload(self) -> None:
        svc = self.ctx.services
        text = self.filter.text()
        wanted = self._network_id

        def load() -> _Data:
            nets = svc.directory.networks()
            nid = wanted if any(n.id == wanted for n in nets) else (nets[0].id if nets else None)
            chans = svc.directory.channels(nid, text) if nid is not None else []
            return _Data(nets, chans)

        self.ctx.run_blocking(load, self._loaded)

    def _loaded(self, data: _Data) -> None:
        self._data = data
        if self._network_id is None or not any(n.id == self._network_id for n in data.networks):
            self._network_id = data.networks[0].id if data.networks else None
        with QSignalBlocker(self.network):
            self.network.clear()
            for n in data.networks:
                count = plural("directory_channels_n", n.channel_count, n.channel_count)
                self.network.addItem(f"{n.name} ({n.host}) · {count}", n.id)
            if self._network_id is not None:
                self.network.setCurrentIndex(max(0, self.network.findData(self._network_id)))
        self._render_header()
        self._render_table()

    def _current(self) -> DirNetwork | None:
        return next((n for n in self._data.networks if n.id == self._network_id), None)

    def _connected_profile(self, net: DirNetwork | None) -> int | None:
        if net is None or net.profile_id is None:
            return None
        info = self.ctx.services.connections.connections.value.get(net.profile_id)
        return net.profile_id if info is not None and info.state is ConnState.CONNECTED else None

    def _render_header(self) -> None:
        net = self._current()
        has = net is not None
        self.empty.setVisible(not has)
        for w in (self.network, self.exclude_network, self.load_list, self.filter, self.table):
            w.setVisible(has)
        if net is None:
            self.status.setText("")
            return
        with QSignalBlocker(self.exclude_network):
            self.exclude_network.setChecked(net.excluded)
        pid = self._connected_profile(net)
        running = pid is not None and self.ctx.services.channel_lists.running(pid)
        self.load_list.setEnabled(pid is not None and not running)
        if pid is None:
            self.status.setText(tr("directory_need_connection"))
        else:
            prog = self.ctx.services.channel_lists.progress.value.get(pid)
            self.status.setText(self._progress_text(prog) if prog is not None else "")

    @staticmethod
    def _progress_text(p: ListProgress) -> str:
        if p.running:
            return plural("directory_list_running", p.count, p.count)
        return (plural("directory_list_done", p.count, p.count) if p.complete
                else plural("directory_list_partial", p.count, p.count))

    def _render_table(self) -> None:
        rows = self._data.channels[:MAX_ROWS]
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        origins: list[str] = []
        for i, c in enumerate(rows):
            fav = QTableWidgetItem()
            fav.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            fav.setCheckState(Qt.CheckState.Checked if c.favorite else Qt.CheckState.Unchecked)
            fav.setData(Qt.ItemDataRole.UserRole, ("favorite", c.id))
            fav.setData(Qt.ItemDataRole.AccessibleTextRole, f"{tr('directory_favorite')} {c.name}")
            exc = QTableWidgetItem()
            exc.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            exc.setCheckState(Qt.CheckState.Checked if c.excluded else Qt.CheckState.Unchecked)
            exc.setData(Qt.ItemDataRole.UserRole, ("excluded", c.id))
            exc.setData(Qt.ItemDataRole.AccessibleTextRole, f"{tr('directory_exclude')} {c.name}")
            self.table.setItem(i, 0, fav)
            self.table.setItem(i, 1, exc)
            self.table.setItem(i, 2, QTableWidgetItem(c.name))
            self.table.setItem(i, 3, QTableWidgetItem(str(c.users) if c.users is not None else ""))
            self.table.setItem(i, 4, QTableWidgetItem(c.topic))
            origin = tr("directory_removed") if c.removed_at is not None else tr(_ORIGIN_KEYS[c.origin])
            self.table.setItem(i, 5, QTableWidgetItem(origin))
            origins.append(origin)
        self.table.blockSignals(False)
        # The QSS adds padding to cells that sizeHint does not count: the origin width is
        # computed from the longest text plus a margin, so it is not truncated ("Channel ...").
        fm = self.table.fontMetrics()
        widest = max((fm.horizontalAdvance(t) for t in origins), default=0)
        self.table.setColumnWidth(5, widest + 40)

    # --- actions ----------------------------------------------------------------------------

    def _network_picked(self, idx: int) -> None:
        nid = self.network.itemData(idx)
        self._network_id = int(nid) if nid is not None else None
        self.reload()

    def _toggle_network(self, checked: bool) -> None:
        net = self._current()
        if net is None:
            return
        svc = self.ctx.services
        self.ctx.run_blocking(lambda: svc.directory.set_network_excluded(net.id, bool(checked)), self._after_change)

    def _item_changed(self, item: QTableWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, tuple):
            return
        field, cid = data
        on = item.checkState() == Qt.CheckState.Checked
        svc = self.ctx.services
        if field == "favorite":
            self.ctx.run_blocking(lambda: svc.directory.set_channel_flags(cid, favorite=on), self._after_change)
        else:
            self.ctx.run_blocking(lambda: svc.directory.set_channel_flags(cid, excluded=on), self._after_change)

    def _after_change(self, _r: object) -> None:
        self.ctx.run(self.ctx.services.apply_scope())
        self.reload()

    def _load_list(self) -> None:
        pid = self._connected_profile(self._current())
        if pid is None:
            return
        answer = QMessageBox.question(self.window(), tr("directory_load_list"), tr("directory_load_list_confirm"))
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.ctx.run(self.ctx.services.channel_lists.request(pid), lambda _ok: self._render_header())

    def _on_progress(self, _p: object) -> None:
        self._render_header()
        net = self._current()
        pid = self._connected_profile(net)
        prog = self.ctx.services.channel_lists.progress.value.get(pid) if pid is not None else None
        if prog is not None and not prog.running:
            self.reload()


__all__ = ["DirectoryScreen"]
