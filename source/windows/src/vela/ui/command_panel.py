"""IRC command panel (port of `ui/panel/CommandPanel.kt`).

Fed by the `CommandLog` registry (typed core_irc events, already masked): a
compact list of the latest lines with filters (All, Sent, Received, XDCC/DCC,
Errors), search and scroll pause; below it, the detail of the selected line
with explanation, split fields, Copy, "Try in console" and a link to the
learning card.
"""

from __future__ import annotations

import time
from enum import Enum

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from vela.core_irc.explainer import Direction
from vela.i18n import tr
from vela.services.connections import PanelEntry
from vela.ui import texts, theme
from vela.ui.context import UiContext
from vela.ui.widgets import button, clear_layout, label, scroll


class PanelFilter(Enum):
    ALL = "panel_filter_all"
    SENT = "panel_filter_sent"
    RECEIVED = "panel_filter_received"
    XDCC = "panel_filter_xdcc"
    ERRORS = "panel_filter_errors"


def filtered(entries: tuple[PanelEntry, ...], flt: PanelFilter, query: str) -> list[PanelEntry]:
    q = query.strip().lower()
    out: list[PanelEntry] = []
    for e in entries:
        keep = {
            PanelFilter.ALL: True,
            PanelFilter.SENT: e.direction is Direction.OUT,
            PanelFilter.RECEIVED: e.direction is Direction.IN,
            PanelFilter.XDCC: e.is_xdcc_or_dcc,
            PanelFilter.ERRORS: e.is_error,
        }[flt]
        if keep and (not q or q in e.wire_text.lower() or q in e.server_name.lower()):
            out.append(e)
    return out


def _arrow(e: PanelEntry) -> str:
    if e.is_error:
        return "⚠"
    return "→" if e.direction is Direction.OUT else "←"


class CommandPanel(QWidget):
    def __init__(self, ctx: UiContext) -> None:
        super().__init__()
        self._ctx = ctx
        self._entries: tuple[PanelEntry, ...] = ()
        self._filter = PanelFilter.ALL
        self._paused = False
        self._selected_id: int | None = None
        self.setMinimumWidth(320)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        chips = QHBoxLayout()
        chips.setSpacing(4)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for f in PanelFilter:
            b = button(tr(f.value), "chip")
            b.setCheckable(True)
            b.setChecked(f is PanelFilter.ALL)
            b.clicked.connect(lambda _c=False, ff=f: self._set_filter(ff))
            self._group.addButton(b)
            chips.addWidget(b)
        chips.addStretch(1)
        root.addLayout(chips)

        row = QHBoxLayout()
        self._search = QLineEdit()
        self._search.setPlaceholderText(tr("panel_search"))
        self._search.setAccessibleName(tr("panel_search"))
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda _t: self._refresh())
        self._pause = button(tr("panel_pause"), "text", self._toggle_pause)
        row.addWidget(self._search, 1)
        row.addWidget(self._pause)
        root.addLayout(row)

        split = QSplitter(Qt.Orientation.Vertical)
        self._list = QListWidget()
        self._list.setUniformItemSizes(True)
        self._list.setProperty("role", "mono")
        self._list.setAccessibleName(tr("panel_title"))
        self._list.currentItemChanged.connect(self._on_select)
        split.addWidget(self._list)
        self._detail_host = QWidget()
        self._detail = QVBoxLayout(self._detail_host)
        self._detail.setContentsMargins(4, 4, 4, 4)
        split.addWidget(scroll(self._detail_host))
        split.setSizes([360, 260])
        root.addWidget(split, 1)

        self._empty = label(tr("panel_empty"), "secondary")
        root.addWidget(self._empty)
        ctx.bridge.panel_changed.connect(self._on_entries)

    # ------------------------------------------------------------ data

    def _on_entries(self, entries: tuple[PanelEntry, ...]) -> None:
        self._entries = entries
        if not self._paused:
            self._refresh()

    def _set_filter(self, f: PanelFilter) -> None:
        self._filter = f
        self._refresh()

    def _toggle_pause(self) -> None:
        self._paused = not self._paused
        self._pause.setText(tr("panel_resume" if self._paused else "panel_pause"))
        if not self._paused:
            self._refresh()

    def visible_entries(self) -> list[PanelEntry]:
        return filtered(self._entries, self._filter, self._search.text())

    def _refresh(self) -> None:
        visible = self.visible_entries()
        self._empty.setVisible(not self._entries)
        at_bottom = self._list.verticalScrollBar().value() >= self._list.verticalScrollBar().maximum() - 2
        self._list.blockSignals(True)
        self._list.clear()
        for e in visible:
            stamp = time.strftime("%H:%M:%S", time.localtime(e.at_ms / 1000))
            item = QListWidgetItem(f"{_arrow(e)} {stamp}  {e.wire_text}")
            item.setData(Qt.ItemDataRole.UserRole, e.id)
            way = tr("panel_sent_cd" if e.direction is Direction.OUT else "panel_received_cd")
            item.setToolTip(f"{e.server_name} · {way}")
            if e.is_error:
                item.setForeground(theme.color("error"))
            elif e.direction is Direction.OUT:
                item.setForeground(theme.color("primary"))
            self._list.addItem(item)
            if e.id == self._selected_id:
                self._list.setCurrentItem(item)
        self._list.blockSignals(False)
        if at_bottom and self._selected_id is None:
            self._list.scrollToBottom()

    # ------------------------------------------------------------ detail

    def _on_select(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        clear_layout(self._detail)
        if current is None:
            self._selected_id = None
            return
        entry_id = int(current.data(Qt.ItemDataRole.UserRole))
        self._selected_id = entry_id
        e = next((x for x in self._entries if x.id == entry_id), None)
        if e is not None:
            self.show_entry(e)

    def show_entry(self, e: PanelEntry) -> None:
        clear_layout(self._detail)
        d = self._detail
        d.addWidget(label(e.wire_text, "mono", selectable=True))
        d.addWidget(label(f"{e.server_name} · {time.strftime('%H:%M:%S', time.localtime(e.at_ms / 1000))}",
                          "secondary"))
        if self._ctx.services.settings.detailed_explanations:
            d.addWidget(label(texts.explanation(e.explanation)))
            origin = texts.origin_label(e.origin)
            if origin:
                d.addWidget(label(tr("panel_origin", origin), "secondary"))
        if e.explanation.fields:
            d.addWidget(label(tr("panel_fields"), "secondary"))
            for f in e.explanation.fields:
                d.addWidget(label(f"{texts.field_label(f.label_id)}: {f.value}", "mono", selectable=True))
        actions = QHBoxLayout()
        actions.addWidget(button(tr("action_copy"), "text", lambda: self._copy(e.wire_text)))
        if e.direction is Direction.OUT and e.origin != "security":
            actions.addWidget(button(tr("panel_try_console"), "text",
                                     lambda: self._ctx.nav.console_prefill.emit(e.wire_text)))
        topic = e.explanation.topic
        if topic is not None:
            actions.addWidget(button(tr("panel_learn"), "text", lambda: self._ctx.nav.learn_topic.emit(topic)))
        actions.addStretch(1)
        d.addLayout(actions)
        d.addStretch(1)

    def _copy(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)
        self._ctx.nav.toast.emit(tr("copied"))
