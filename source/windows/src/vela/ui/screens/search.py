"""Search and Results (port of `SearchScreens.kt`, CONTRACTS §12 and §16).

Search: instant search in the user's sources while typing, recognition of a
pasted XDCC command, search mode selector ("My sources" / "Global index",
see `global_search`).

Results: compact bar <=56 px (Filters with badge, removable chips for the
active filters, short sort), popover panel with the full sections and a
"Show N results" preview, paginated list (blocks of 100, "load more" at the
end of scrolling) with "same file, N sources" groups.
Every access to index and engine goes through the network loop
(`UiContext.run`) or a worker thread (`UiContext.run_blocking`).
"""

from __future__ import annotations

import html
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import (
    QFont,
    QGuiApplication,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPixmap,
    QShortcut,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFormLayout,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from vela.core_irc.connection_sm import ConnState
from vela.core_irc.xdcc import XdccCommand, parse_xdcc_command
from vela.data.index_repository import SearchFilter, SearchHit, SizeRange, SortOrder, Source, group, now_ms
from vela.data.search import query_parser
from vela.data.search.file_classifier import FileType, Quality
from vela.data.server_profile import ServerProfile
from vela.data.settings import SearchMode
from vela.download.model import DownloadRequest
from vela.i18n import plural, tr
from vela.services.connections import ConnectionInfo
from vela.services.search import SearchUi
from vela.ui import icons, texts, theme
from vela.ui.context import UiContext
from vela.ui.icons import glyph
from vela.ui.live_status import SearchStatusBar, Spinner
from vela.ui.screens.global_search import GlobalEmptyState, ModeScopeBar, NoResultsHelp, source_badge
from vela.ui.widgets import (
    Card,
    ClickableCard,
    EmptyState,
    ago_text,
    button,
    clear_layout,
    label,
    scroll,
    size_text,
    title,
)

FILTER_LANGUAGES: tuple[str, ...] = ("IT", "EN", "DE", "FR", "ES", "JA", "MULTI")
"""Languages offered in the filter: only codes the classifier can recognize."""

FILTER_BAR_HEIGHT = 52
"""Height of the compact bar (CONTRACTS §16: <=56 px)."""

_LOAD_MORE_MARGIN = 240
"""Distance in px from the bottom of the list that triggers loading the next block."""


def type_label(t: FileType) -> str:
    return tr({
        FileType.VIDEO: "type_video", FileType.AUDIO: "type_audio", FileType.DOCUMENT: "type_document",
        FileType.ARCHIVE: "type_archive", FileType.OTHER: "type_other",
    }[t])  # fmt: skip


def quality_label(q: Quality) -> str:
    # Technical abbreviations identical in all languages (as on Android).
    return {Quality.SD: "SD", Quality.HD720: "720p", Quality.HD1080: "1080p", Quality.UHD4K: "4K"}[q]


def size_label(r: SizeRange) -> str:
    return tr({
        SizeRange.UNDER_100M: "size_under_100m", SizeRange.FROM_100M_TO_1G: "size_100m_1g",
        SizeRange.FROM_1G_TO_5G: "size_1g_5g", SizeRange.OVER_5G: "size_over_5g",
    }[r])  # fmt: skip


def sort_label(s: SortOrder) -> str:
    return tr({
        SortOrder.RELEVANCE: "sort_relevance", SortOrder.SIZE_DESC: "sort_size_desc",
        SortOrder.SIZE_ASC: "sort_size_asc", SortOrder.RECENT: "sort_recent",
    }[s])  # fmt: skip


def to_request(h: SearchHit) -> DownloadRequest:
    """Download request from the indexed pack: network = the user's server profile."""
    r = h.row
    return DownloadRequest(
        network_id=str(r.profile_id), server_name=r.network, channel=r.channel or None, bot=r.bot,
        pack=r.pack_number, listed_name=r.name, listed_size=r.size_bytes,
    )


def xdcc_command(h: SearchHit) -> str:
    return f"/msg {h.row.bot} xdcc send #{h.row.pack_number}"


def highlight(name: str, terms: list[str]) -> str:
    """Rich-text name with the searched terms in bold (text always escaped)."""
    lower = name.lower()
    marks = [False] * len(name)
    for t in terms:
        if not t:
            continue
        i = lower.find(t)
        while i >= 0:
            for k in range(i, min(len(name), i + len(t))):
                marks[k] = True
            i = lower.find(t, i + len(t))
    out: list[str] = []
    i = 0
    while i < len(name):
        bold = marks[i]
        j = i
        while j < len(name) and marks[j] == bold:
            j += 1
        chunk = html.escape(name[i:j])
        out.append(f"<b>{chunk}</b>" if bold else chunk)
        i = j
    return "".join(out)


def query_terms(query: str) -> list[str]:
    return [t.text for t in query_parser.parse(query).include]


def _tag(text: str, warn: bool = False) -> QLabel:
    """Type/quality/language label (8 px badge); old data in warning."""
    return label(text, "tagWarn" if warn else "tag", wrap=False)


def _field(flt: SearchFilter, name: str) -> frozenset[object]:
    values: frozenset[object] = getattr(flt, name)
    return values


def _toggled(flt: SearchFilter, name: str, value: object) -> SearchFilter:
    """Draft with `value` added to or removed from the `name` set (types/sizes/qualities/languages)."""
    values = _field(flt, name)
    changed: dict[str, Any] = {name: values - {value} if value in values else values | {value}}
    return replace(flt, **changed)


# ------------------------------------------------------------------ result card


def dim_previous(widget: QWidget, dim: bool) -> None:
    """Previous results stay visible but attenuated while the new ones load (never an empty screen)."""
    if dim:
        if not isinstance(widget.graphicsEffect(), QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(0.55)
            widget.setGraphicsEffect(effect)
    elif widget.graphicsEffect() is not None:
        widget.setGraphicsEffect(None)  # type: ignore[arg-type]

class _Details(QWidget):
    """Metadata, "Why this order", command and alternatives of a group (expandable section)."""

    def __init__(self, group_hits: list[SearchHit], on_download: Callable[[SearchHit], None]) -> None:
        super().__init__()
        self._group = group_hits
        self._selected = group_hits[0]
        self._on_download = on_download
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 6, 0, 0)
        box.setSpacing(6)
        self._meta = QWidget()
        self._meta_box = QVBoxLayout(self._meta)
        self._meta_box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self._meta)
        if len(group_hits) > 1:
            box.addWidget(label(plural("result_alternatives", len(group_hits), len(group_hits))))
            self._alts = QButtonGroup(self)
            now = now_ms()
            for i, alt in enumerate(group_hits):
                seen = ago_text(alt.row.last_seen_at, now)
                text = f"{alt.row.bot} #{alt.row.pack_number} · {alt.row.network} · {seen}"
                if i == 0:
                    text += " · " + tr("result_recommended")
                rb = QRadioButton(text)
                rb.setChecked(i == 0)
                self._alts.addButton(rb, i)
                box.addWidget(rb)
            self._alts.idToggled.connect(self._alt_toggled)
        row = QHBoxLayout()
        row.addWidget(button(tr("action_download"), "primary", lambda: self._on_download(self._selected),
                             icon="download"))
        row.addWidget(button(tr("action_copy_command"), None, self._copy))
        row.addStretch(1)
        box.addLayout(row)
        self._render()

    def _alt_toggled(self, idx: int, checked: bool) -> None:
        if checked:
            self._selected = self._group[idx]
            self._render()

    def _render(self) -> None:
        clear_layout(self._meta_box)
        h = self._selected
        r = h.row
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        name = label(r.name, selectable=True)
        self._meta_box.addWidget(name)
        size = f"{size_text(r.size_bytes)} ({r.size_bytes} B)" if r.size_bytes is not None else tr("meta_unknown")
        rows: list[tuple[str, str]] = [
            (tr("meta_bot"), r.bot),
            (tr("meta_pack"), f"#{r.pack_number}"),
            (tr("meta_size"), size),
            (tr("meta_network"), r.network),
            (tr("meta_channel"), r.channel or tr("meta_none")),
        ]
        if r.gets is not None:
            rows.append((tr("meta_gets"), str(r.gets)))
        rows.append((tr("meta_seen"), ago_text(r.last_seen_at, now_ms())))
        for k, v in rows:
            form.addRow(label(k, "secondary", wrap=False), label(v, selectable=True))
        holder = QWidget()
        holder.setLayout(form)
        self._meta_box.addWidget(holder)
        if h.stale:
            self._meta_box.addWidget(label(tr("result_stale_explain"), "error"))
        self._meta_box.addWidget(label(tr("meta_why_order")))
        why = [tr("why_terms")]
        if h.name_starts_with_query:
            why.append(tr("why_starts"))
        why.append(tr("why_fresh") if h.fresh else tr("why_not_fresh"))
        self._meta_box.addWidget(label(" · ".join(why), "secondary"))
        self._meta_box.addWidget(label(tr("meta_command")))
        self._meta_box.addWidget(label(xdcc_command(h), "mono", selectable=True))

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(xdcc_command(self._selected))

    # Clicks inside the details must not collapse the card.
    def mousePressEvent(self, event: QMouseEvent) -> None:
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        event.accept()


class ResultCard(ClickableCard):
    """Card of a "same file" group: highlighted name, bot/pack/size/network, labels.

    With `on_download` it shows the Download button and, on click, expands the
    details; without it (preview in Search) a click calls `on_open`.
    """

    def __init__(self, group_hits: list[SearchHit], terms: list[str],
                 on_download: Callable[[SearchHit], None] | None = None,
                 on_open: Callable[[], None] | None = None) -> None:
        super().__init__()
        self.group = group_hits
        self._on_download = on_download
        self._details: _Details | None = None
        h = group_hits[0]
        r = h.row
        top = QHBoxLayout()
        name = QLabel(highlight(r.name, terms))
        name.setTextFormat(Qt.TextFormat.RichText)
        name.setWordWrap(True)
        name.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        top.addWidget(name, 1)
        self.download_button: QPushButton | None = None
        if on_download is not None:
            dl = on_download
            self.download_button = button(tr("action_download"), "primary", lambda: dl(h), icon="download",
                                          tooltip=tr("action_download_cd", r.name))
            self.download_button.setAccessibleName(tr("action_download_cd", r.name))
            top.addWidget(self.download_button, 0, Qt.AlignmentFlag.AlignTop)
        self.box.addLayout(top)
        place = r.network + (f" {r.channel}" if r.channel else "")
        parts = [r.bot, f"#{r.pack_number}"]
        if r.size_bytes is not None:
            parts.append(size_text(r.size_bytes))
        parts.append(place)
        self.box.addWidget(label(" · ".join(parts), "secondary"))
        tags = QHBoxLayout()
        tags.setSpacing(6)
        tags.addWidget(_tag(type_label(r.type)))
        if r.quality is not None:
            tags.addWidget(_tag(quality_label(r.quality)))
        for lang in sorted(r.languages):
            tags.addWidget(_tag(lang))
        if len(group_hits) > 1:
            tags.addWidget(_tag(plural("result_sources_n", len(group_hits), len(group_hits))))
        badge_text = source_badge(r)
        if badge_text:
            tags.addWidget(_tag(badge_text))
        if h.stale:
            tags.addWidget(_tag(tr("result_stale"), warn=True))
        tags.addStretch(1)
        self.box.addLayout(tags)
        self.setAccessibleName(r.name)
        if on_open is not None:
            self.clicked.connect(on_open)
        elif on_download is not None:
            self.clicked.connect(self.toggle_details)

    @property
    def expanded(self) -> bool:
        return self._details is not None and not self._details.isHidden()

    def toggle_details(self) -> None:
        if self._on_download is None:
            return
        if self._details is None:  # built only on first open: closed cards stay lightweight
            self._details = _Details(self.group, self._on_download)
            self.box.addWidget(self._details)
            self._details.show()
            return
        self._details.setVisible(self._details.isHidden())


# ------------------------------------------------------------------ Search


class SearchScreen(QWidget):
    """Search: field with instant search, mode, empty states, pasted command."""

    def __init__(self, ctx: UiContext) -> None:
        super().__init__()
        self.ctx = ctx
        self._sources: list[Source] = []
        self._total = 0
        self._profiles: list[ServerProfile] = []
        self._ui = SearchUi()
        self._loaded = False
        self._pending_loads = 0
        self._load_gen = 0
        self._pasted: XdccCommand | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        outer.addWidget(scroll(content))
        box = QVBoxLayout(content)
        box.setContentsMargins(24, 20, 24, 24)
        box.setSpacing(12)

        # Header with primary->secondary gradient (the only gradient allowed besides the active progress bar).
        hero = QFrame()
        hero.setObjectName("hero")
        hrow = QHBoxLayout(hero)
        hrow.setContentsMargins(28, 22, 28, 22)
        hb = QVBoxLayout()
        hb.setSpacing(4)
        name = label(tr("app_name"), "headline", wrap=False)
        hb.addWidget(name)
        hb.addWidget(label(tr("tagline"), "strong"))
        hb.addSpacing(6)
        self.status = label(tr("conn_none"), "heroPill", wrap=False)
        hb.addWidget(self.status, 0, Qt.AlignmentFlag.AlignLeft)
        hrow.addLayout(hb, 1)
        sail = QLabel()
        sail.setPixmap(QPixmap.fromImage(icons.render(160, background=False)).scaled(
            84, 84, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        hrow.addWidget(sail, 0, Qt.AlignmentFlag.AlignVCenter)
        box.addWidget(hero)

        # Modes and scopes (CONTRACTS §12, §14): default "My sources", global index with consent.
        self.mode_bar = ModeScopeBar(ctx, self._refresh)
        box.addWidget(self.mode_bar)
        QShortcut(QKeySequence("Ctrl+M"), self, self.mode_bar.toggle_mode)

        self.field = QLineEdit()
        self.field.setPlaceholderText(tr("search_field_label"))
        self.field.setAccessibleName(tr("search_field_label"))
        self.field.setClearButtonEnabled(True)
        self.field.setProperty("search", True)
        self.field.setMinimumHeight(52)
        self.field.addAction(glyph("search", theme.color("onSurfaceVariant"), 20),
                             QLineEdit.ActionPosition.LeadingPosition)
        self.field.setText(ctx.services.search.query)
        self.field.textChanged.connect(self._on_text)
        self.field.returnPressed.connect(self._go_results)
        frow = QHBoxLayout()
        frow.setSpacing(8)
        frow.addWidget(self.field, 1)
        self.field_spinner = Spinner(22)  # immediate feedback next to the field (< 100 ms)
        frow.addWidget(self.field_spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        box.addLayout(frow)
        # Search status for every provider right under the field (D-052; proximity: the feedback sits
        # where the action happened): spinner, states, elapsed time, errors, Stop/Retry.
        self.live = SearchStatusBar(self._stop_live, self._retry_live, lambda: ctx.nav.go.emit("settings"),
                                    spinner=False)
        box.addWidget(self.live)
        self.no_results = NoResultsHelp(ctx, self._after_help)
        box.addWidget(self.no_results)
        self.hint = label("", "secondary")
        box.addWidget(self.hint)

        self.pasted_card = Card()
        self.pasted_card.box.addWidget(label(tr("pasted_title")))
        self.pasted_body = label("")
        self.pasted_card.box.addWidget(self.pasted_body)
        self.pasted_no_server = label(tr("pasted_no_server"), "secondary")
        self.pasted_card.box.addWidget(self.pasted_no_server)
        self.pasted_server = QComboBox()
        self.pasted_server.setAccessibleName(tr("pasted_choose_server"))
        self.pasted_server.currentIndexChanged.connect(lambda _i: self._update_pasted_button())
        self.pasted_card.box.addWidget(self.pasted_server)
        self.pasted_note = label(tr("pasted_channel_note"), "secondary")
        self.pasted_card.box.addWidget(self.pasted_note)
        self.pasted_download = button(tr("action_download"), "primary", self._download_pasted, icon="download")
        self.pasted_card.box.addWidget(self.pasted_download, 0, Qt.AlignmentFlag.AlignLeft)
        self.pasted_card.hide()
        box.addWidget(self.pasted_card)

        # Empty state without sources: actions to Sources and Servers.
        self.empty = QWidget()
        eb = QVBoxLayout(self.empty)
        eb.setContentsMargins(0, 0, 0, 0)
        eb.addWidget(EmptyState(tr("search_empty_title"), tr("search_empty_body"), icon="search"))
        self.add_source = button(tr("action_add_source"), "primary", lambda: ctx.nav.go.emit("sources"),
                                 icon="folder")
        self.add_server = button(tr("action_add_server"), None, lambda: ctx.nav.go.emit("servers"), icon="server")
        eb.addWidget(self.add_source)
        eb.addWidget(self.add_server)
        self.empty.hide()
        box.addWidget(self.empty)
        self.global_empty = GlobalEmptyState(ctx, lambda: self.mode_bar.set_mode(SearchMode.LOCAL_SOURCES))
        self.global_empty.hide()
        box.addWidget(self.global_empty)
        self.stale = label(tr("search_global_stale"), "warning")
        self.stale.hide()
        box.addWidget(self.stale)

        self.show_results = button("", "primary", self._go_results, icon="results")
        self.show_results.hide()
        box.addWidget(self.show_results)
        self.preview = QWidget()
        self.preview_box = QVBoxLayout(self.preview)
        self.preview_box.setContentsMargins(0, 0, 0, 0)
        self.preview_box.setSpacing(8)
        box.addWidget(self.preview)

        box.addStretch(1)
        box.addWidget(label(tr("legal_notice"), "secondary"))

        ctx.bridge.search_changed.connect(self._on_search)
        ctx.bridge.connections_changed.connect(self._on_connections)
        ctx.bridge.sync_last_changed.connect(self._on_sync)  # bound method: disconnected on destruction
        ctx.bridge.sources_changed.connect(self._on_sources_changed)
        self._on_search(ctx.services.search.ui.value)
        self._on_connections(ctx.services.connections.connections.value)
        self._on_text(self.field.text(), send=False)
        self.reload()

    # --- public API

    def _on_sources_changed(self, _count: int) -> None:
        self.reload()

    def focus_search(self) -> None:
        """Ctrl+F: moves the cursor to the search field and selects the text."""
        self.field.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.field.selectAll()

    def reload(self) -> None:
        """Re-reads sources, pack total and server profiles (worker thread)."""
        s = self.ctx.services

        def load() -> tuple[list[Source], int, list[ServerProfile]]:
            return s.index.all_sources(), s.index.total_packs(), s.servers.list_profiles()

        self._pending_loads += 1
        self._load_gen += 1
        gen = self._load_gen
        self.ctx.run_blocking(load, lambda data: self._loaded_data(data, gen), self._load_failed)

    @property
    def loading(self) -> bool:
        """True while a re-read of sources/profiles is in progress."""
        return self._pending_loads > 0

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._loaded:
            self.reload()

    # --- internals

    def _on_sync(self, _last: object) -> None:
        self.reload()

    def _load_failed(self, exc: BaseException) -> None:
        self._pending_loads -= 1
        self.ctx.nav.toast.emit(f"{type(exc).__name__}: {exc}")

    def _loaded_data(self, data: tuple[list[Source], int, list[ServerProfile]], gen: int) -> None:
        self._pending_loads -= 1
        if gen != self._load_gen:  # superseded by a more recent re-read
            return
        self._sources, self._total, self._profiles = data
        self._loaded = True
        current = self.pasted_server.currentData()
        self.pasted_server.blockSignals(True)
        self.pasted_server.clear()
        for p in self._profiles:
            self.pasted_server.addItem(p.name, p.id)
        if len(self._profiles) == 1:
            self.pasted_server.setCurrentIndex(0)
        else:
            idx = self.pasted_server.findData(current) if current is not None else -1
            self.pasted_server.setCurrentIndex(idx)
        self.pasted_server.blockSignals(False)
        self._refresh()

    def _on_text(self, text: str, send: bool = True) -> None:
        if send:
            search = self.ctx.services.search
            self.ctx.runtime.call(lambda: search.set_query(text))
        self._pasted = parse_xdcc_command(text)
        self._refresh()

    def _on_search(self, ui: SearchUi) -> None:
        live_done = self._ui.live_running and not ui.live_running
        self._ui = ui
        if live_done:  # the live search changed the index: pack count, sources and badges
            self.reload()
            self.mode_bar.reload()
        self._refresh()

    def _on_connections(self, conns: dict[int, ConnectionInfo]) -> None:
        values = list(conns.values())
        info = next((c for c in values if c.state is ConnState.CONNECTED), values[0] if values else None)
        text = f"{info.server_name} · {texts.conn_state(info.state)}" if info is not None else tr("conn_none")
        self.status.setText(text)
        self.status.setAccessibleName(tr("conn_status_cd", text))

    def _refresh(self) -> None:
        global_on = self.ctx.services.settings.search_mode is SearchMode.GLOBAL_INDEX and (
            self.ctx.services.settings.has_global_consent
        )
        has_sources = bool(self._sources) or global_on
        query = self.field.text()
        self.field.setEnabled(has_sources or bool(query) or not self._loaded)
        self.hint.setText(
            plural("search_field_hint", self._total, self._total, len(self._sources)) if has_sources
            else tr("search_field_no_sources")
        )
        cmd = self._pasted
        self.pasted_card.setVisible(cmd is not None)
        if cmd is not None:
            self.pasted_body.setText(tr("pasted_body", cmd.bot, ", ".join(f"#{p}" for p in cmd.packs)))
            has_profiles = bool(self._profiles)
            self.pasted_no_server.setVisible(not has_profiles)
            for w in (self.pasted_server, self.pasted_note, self.pasted_download):
                w.setVisible(has_profiles)
            self._update_pasted_button()
        self.empty.setVisible(self._loaded and not has_sources)
        self.add_server.setVisible(not self._profiles)
        ui = self._ui
        # While a live search runs the index may be about to appear: "searching" is shown, not "missing".
        self.global_empty.show_outcome(ui.outcome if global_on and not ui.live_running else "OK")
        self.stale.setVisible(global_on and ui.outcome == "INDEX_STALE")
        busy = bool(query.strip()) and (ui.loading or ui.live_running)
        if busy:
            self.field_spinner.start()
        else:
            self.field_spinner.stop()
        self.live.update_ui(ui, global_on and bool(query.strip()))
        self.no_results.update_ui(ui, global_on and bool(query.strip()))
        dim_previous(self.preview, ui.loading and ui.queried)
        queried = has_sources and ui.queried and ui.outcome not in ("INDEX_MISSING", "INDEX_UNAUTHORIZED")
        self.show_results.setVisible(queried and ui.total > 0)  # "Show 0 results" would be a dead end
        clear_layout(self.preview_box)
        if queried:
            self.show_results.setText(plural("search_show_results", ui.total, ui.total))
            terms = query_terms(query)
            for h in ui.hits[:3]:
                self.preview_box.addWidget(ResultCard([h], terms, on_open=self._go_results))

    def _stop_live(self) -> None:
        search = self.ctx.services.search
        self.ctx.runtime.call(search.cancel_live)

    def _retry_live(self) -> None:
        search = self.ctx.services.search

        def again() -> None:
            search.forget_live()
            search.refresh()

        self.ctx.runtime.call(again)

    def _after_help(self) -> None:
        self.mode_bar.reload()
        self._refresh()

    def _update_pasted_button(self) -> None:
        self.pasted_download.setEnabled(self.pasted_server.currentIndex() >= 0)

    def _go_results(self) -> None:
        if self._ui.queried:
            self.ctx.nav.go.emit("results")

    def _download_pasted(self) -> None:
        cmd = self._pasted
        idx = self.pasted_server.currentIndex()
        if cmd is None or idx < 0:
            return
        profile_id = int(self.pasted_server.itemData(idx))
        name = self.pasted_server.itemText(idx)
        engine = self.ctx.services.engine

        async def enqueue_all() -> None:
            for p in cmd.packs:
                await engine.enqueue(DownloadRequest(str(profile_id), name, None, cmd.bot, p, None, None))

        self.ctx.run(enqueue_all(), lambda _r: self._queued())

    def _queued(self) -> None:
        self.ctx.nav.toast.emit(tr("download_queued"))
        self.ctx.nav.go.emit("downloads")


# ------------------------------------------------------------------ filter bar and panel


class BadgeButton(QPushButton):
    """Filters button with the number of active groups drawn as a badge (colors from the token palette)."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.count = 0
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_count(self, n: int) -> None:
        self.count = n
        self.setAccessibleName(plural("filters_cd", n, n))
        self.setToolTip(plural("filters_cd", n, n))
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self.count <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        d = 16
        rect = QRect(self.width() - d - 2, 2, d, d)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.color("secondary"))
        p.drawEllipse(rect)
        f = QFont(self.font())
        f.setPointSizeF(max(6.0, f.pointSizeF() * 0.75))
        f.setBold(True)
        p.setFont(f)
        p.setPen(theme.color("onSecondary"))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(self.count))
        p.end()


class FilterPanel(QFrame):
    """Filter popover panel (Windows: popover instead of the bottom sheet, CONTRACTS §16).

    Closes by itself on an outside click or Esc (automatic collapse) and after
    "Show N results". The count preview uses the current draft.
    """

    applied = Signal(object)  # SearchFilter

    def __init__(self, ctx: UiContext, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.ctx = ctx
        self.setObjectName("card")
        self.draft = SearchFilter(query_parser.parse(""))
        self.preview = -1
        self._generation = 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        inner = QWidget()
        area = scroll(inner)
        area.setMaximumHeight(560)
        outer.addWidget(area)
        box = QVBoxLayout(inner)
        box.setContentsMargins(16, 12, 16, 12)
        box.setSpacing(10)
        box.addWidget(title(tr("filters")))
        # Each chip: (button, filter field, value); the field is one of the four SearchFilter sets.
        self._chips: list[tuple[QPushButton, str, object]] = []

        def section(name: str, field_name: str, items: list[tuple[str, object]]) -> None:
            box.addWidget(label(name))
            row = QHBoxLayout()
            row.setSpacing(6)
            for text, value in items:
                b = button(text, "chip")
                b.setCheckable(True)
                b.clicked.connect(lambda _c=False, f=field_name, v=value: self._set_draft(_toggled(self.draft, f, v)))
                self._chips.append((b, field_name, value))
                row.addWidget(b)
            row.addStretch(1)
            box.addLayout(row)

        section(tr("filter_type"), "types", [(type_label(t), t) for t in FileType])
        section(tr("filter_size"), "sizes", [(size_label(s), s) for s in SizeRange])
        section(tr("filter_quality"), "qualities", [(quality_label(q), q) for q in Quality])
        section(tr("filter_language"), "languages", [(lang, lang) for lang in FILTER_LANGUAGES])
        box.addWidget(label(tr("filter_heuristic_note"), "secondary"))
        box.addWidget(label(tr("filter_sort")))
        self._sorts = QButtonGroup(self)
        self._sort_buttons: dict[SortOrder, QRadioButton] = {}
        for i, s in enumerate(SortOrder):
            rb = QRadioButton(sort_label(s))
            self._sorts.addButton(rb, i)
            self._sort_buttons[s] = rb
            box.addWidget(rb)
        orders = list(SortOrder)
        self._sorts.idClicked.connect(lambda i: self._set_draft(replace(self.draft, sort=orders[i])))
        row = QHBoxLayout()
        self.reset_button = button(tr("filter_reset"), None, lambda: self._set_draft(SearchFilter(self.draft.query)))
        self.show_button = button(tr("filter_show"), "primary", self._apply)
        row.addWidget(self.reset_button, 1)
        row.addWidget(self.show_button, 1)
        box.addLayout(row)
        self.setMinimumWidth(520)

    def open_for(self, flt: SearchFilter, anchor: QWidget | None = None) -> None:
        self._set_draft(flt)
        if anchor is not None:
            self.move(anchor.mapToGlobal(QPoint(0, anchor.height() + 4)))
        self.show()

    def _set_draft(self, flt: SearchFilter) -> None:
        self.draft = flt
        for b, field_name, value in self._chips:
            b.setChecked(value in _field(flt, field_name))
        self._sort_buttons[flt.sort].setChecked(True)
        self._request_preview()

    def _request_preview(self) -> None:
        self._generation += 1
        gen = self._generation
        self._set_preview(-1)
        self.ctx.run(self.ctx.services.search.preview_count(self.draft),
                     lambda n: self._set_preview(n) if gen == self._generation else None)

    def _set_preview(self, n: int) -> None:
        self.preview = n
        self.show_button.setText(plural("filter_show_n", n, n) if n >= 0 else tr("filter_show"))

    def _apply(self) -> None:
        self.applied.emit(self.draft)
        self.hide()


class FilterBar(QWidget):
    """Compact bar <=56 px: Filters with badge, removable chips, short sort."""

    open_requested = Signal()
    changed = Signal(object)  # SearchFilter

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(FILTER_BAR_HEIGHT)
        self.flt = SearchFilter(query_parser.parse(""))
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 4, 8, 4)
        row.setSpacing(8)
        self.filters_button = BadgeButton(tr("filters"))
        self.filters_button.setMinimumWidth(96)
        self.filters_button.clicked.connect(lambda _c=False: self.open_requested.emit())
        row.addWidget(self.filters_button)
        chips_holder = QWidget()
        self.chips = QHBoxLayout(chips_holder)
        self.chips.setContentsMargins(0, 0, 0, 0)
        self.chips.setSpacing(6)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setWidget(chips_holder)
        row.addWidget(area, 1)
        self.sort_button = button("", "text")
        self.sort_menu = QMenu(self.sort_button)
        for s in SortOrder:
            act = self.sort_menu.addAction(sort_label(s))
            act.triggered.connect(lambda _c=False, s=s: self.changed.emit(replace(self.flt, sort=s)))
        self.sort_button.setMenu(self.sort_menu)
        row.addWidget(self.sort_button)
        self.set_filter(self.flt)

    def set_filter(self, flt: SearchFilter) -> None:
        self.flt = flt
        self.filters_button.set_count(flt.active_count)
        self.sort_button.setText(sort_label(flt.sort))
        self.sort_button.setAccessibleName(tr("filter_sort") + ": " + sort_label(flt.sort))
        clear_layout(self.chips)
        items: list[tuple[str, SearchFilter]] = []
        items += [(type_label(t), replace(flt, types=flt.types - {t})) for t in FileType if t in flt.types]
        items += [(size_label(s), replace(flt, sizes=flt.sizes - {s})) for s in SizeRange if s in flt.sizes]
        items += [(quality_label(q), replace(flt, qualities=flt.qualities - {q}))
                  for q in Quality if q in flt.qualities]
        items += [(lang, replace(flt, languages=flt.languages - {lang})) for lang in sorted(flt.languages)]
        for text, without in items:
            cd = f"{tr('filter_remove_cd')} {text}"
            chip = button(f"{text}  ✕", "chip", tooltip=cd)
            chip.setAccessibleName(cd)
            chip.clicked.connect(lambda _c=False, w=without: self.changed.emit(w))
            self.chips.addWidget(chip)
        self.chips.addStretch(1)

    def chip_texts(self) -> list[str]:
        out: list[str] = []
        for i in range(self.chips.count()):
            item = self.chips.itemAt(i)
            w = item.widget() if item is not None else None
            if isinstance(w, QPushButton):
                out.append(w.text())
        return out


# ------------------------------------------------------------------ Results


class ResultsScreen(QWidget):
    """Results: compact filter bar, count, paginated list of groups with expandable details."""

    def __init__(self, ctx: UiContext) -> None:
        super().__init__()
        self.ctx = ctx
        self._filter = ctx.services.search.filter
        self._ui = SearchUi()
        self._keys: list[tuple[int, int]] = []
        self._terms: list[str] = []
        self._cards: list[ResultCard] = []
        self._more_pending = False

        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        self.bar = FilterBar()
        self.bar.open_requested.connect(self.open_filters)
        self.bar.changed.connect(self.apply_filter)
        box.addWidget(self.bar)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        box.addWidget(line)
        self.panel = FilterPanel(ctx, self)
        self.panel.applied.connect(self.apply_filter)

        self.not_queried = QWidget()
        nb = QVBoxLayout(self.not_queried)
        nb.addWidget(EmptyState(tr("results_empty_title"), tr("results_empty_body"), icon="results",
                                action=button(tr("action_go_search"), "text", lambda: ctx.nav.go.emit("search"))))
        box.addWidget(self.not_queried, 1)

        self.header = label("", None)
        self.header.setContentsMargins(16, 8, 16, 8)
        box.addWidget(self.header)
        self.live = SearchStatusBar(self._stop_live, self._retry_live, lambda: ctx.nav.go.emit("settings"))
        self.live.setContentsMargins(16, 0, 16, 8)
        box.addWidget(self.live)
        self.no_results = NoResultsHelp(ctx, lambda: None)
        self.no_results.setContentsMargins(16, 0, 16, 8)
        box.addWidget(self.no_results)
        self.none = EmptyState(tr("results_none_title"), tr("results_none_body"), icon="filter")
        box.addWidget(self.none)
        self.list_content = QWidget()
        self.list_box = QVBoxLayout(self.list_content)
        self.list_box.setContentsMargins(16, 0, 16, 16)
        self.list_box.setSpacing(8)
        self.list_box.addStretch(1)
        self.area = scroll(self.list_content)
        self.area.verticalScrollBar().valueChanged.connect(lambda _v: self._maybe_load_more())
        self.area.verticalScrollBar().rangeChanged.connect(lambda _a, _b: self._maybe_load_more())
        box.addWidget(self.area, 1)

        self.bar.set_filter(self._filter)
        ctx.bridge.search_changed.connect(self._on_search)
        self._on_search(ctx.services.search.ui.value)

    # --- public API

    @property
    def cards(self) -> list[ResultCard]:
        return list(self._cards)

    def open_filters(self) -> None:
        self.panel.open_for(self._filter, self.bar.filters_button)

    def apply_filter(self, flt: SearchFilter) -> None:
        self._filter = flt
        self.bar.set_filter(flt)
        search = self.ctx.services.search
        self.ctx.runtime.call(lambda: search.set_filter(flt))

    def download(self, h: SearchHit) -> None:
        def queued(result: tuple[int, str | None]) -> None:
            created = result[1]
            self.ctx.nav.toast.emit(tr("profile_created_from_directory", created) if created else tr("download_queued"))

        self.ctx.run(self.ctx.services.download_hit(h), queued)

    # --- internals

    def _on_search(self, ui: SearchUi) -> None:
        self._ui = ui
        if not ui.loading:
            self._more_pending = False
        queried = ui.queried
        self.not_queried.setVisible(not queried)
        self.header.setVisible(queried)
        self.area.setVisible(queried and ui.total > 0)
        self.none.setVisible(queried and ui.total == 0)
        query = self.ctx.services.search.query
        self.header.setText(plural("results_count", ui.total, ui.total, query))
        s = self.ctx.services.settings
        global_on = s.search_mode is SearchMode.GLOBAL_INDEX and s.has_global_consent
        self.live.update_ui(ui, global_on and bool(query.strip()))
        self.no_results.update_ui(ui, global_on and bool(query.strip()))
        dim_previous(self.list_content, ui.loading and queried and not self._more_pending)
        self._sync_cards(group(list(ui.hits)) if queried else [], query_terms(query))

    def _stop_live(self) -> None:
        search = self.ctx.services.search
        self.ctx.runtime.call(search.cancel_live)

    def _retry_live(self) -> None:
        search = self.ctx.services.search

        def again() -> None:
            search.forget_live()
            search.refresh()

        self.ctx.runtime.call(again)

    def _sync_cards(self, groups: list[list[SearchHit]], terms: list[str]) -> None:
        """Updates the list reusing unchanged initial cards (after "load more" only the new ones are added)."""
        keys = [(g[0].row.id, len(g)) for g in groups]
        same = 0
        if terms != self._terms:  # different highlighting: everything is rebuilt
            self._keys = []
            self._terms = terms
        while same < min(len(keys), len(self._keys)) and keys[same] == self._keys[same]:
            same += 1
        for card in self._cards[same:]:
            self.list_box.removeWidget(card)
            card.deleteLater()
        self._cards = self._cards[:same]
        for g in groups[same:]:
            card = ResultCard(g, terms, on_download=self.download)
            self.list_box.insertWidget(self.list_box.count() - 1, card)
            self._cards.append(card)
        self._keys = keys

    def _maybe_load_more(self) -> None:
        ui = self._ui
        if self._more_pending or ui.loading or not ui.has_more or not self.area.isVisible():
            return
        bar = self.area.verticalScrollBar()
        if bar.maximum() - bar.value() > _LOAD_MORE_MARGIN:
            return
        self._more_pending = True
        self.ctx.run(self.ctx.services.search.load_more(), lambda _r: self._load_done())

    def _load_done(self) -> None:
        self._more_pending = False
