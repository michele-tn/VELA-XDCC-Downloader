"""Search modes and scopes in the Search screen (CONTRACTS §12, §14; M6_DESIGN.md §1, §5).

- "My sources" / "Global index" selector (Ctrl+M toggles). The default mode
  is "My sources", applied automatically (D-048); switching to the global
  index requires explicit consent, recorded with time and notice version.
- In global mode: scope (Single channel / Global / GlobalNet), network and
  channel, "N channels on M networks" count, index state.
- Typed empty states with actions (never fake results).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vela.data.directory import DirChannel, DirNetwork, ScopeSelection, SearchScope
from vela.data.global_store import GlobalSourceState
from vela.data.index_repository import PackRow, Source
from vela.data.settings import CONSENT_VERSION, SearchMode, SearchScopeSetting
from vela.i18n import plural, tr
from vela.services.search import SearchUi
from vela.ui.context import UiContext
from vela.ui.widgets import EmptyState, ago_text, button, label

_SCOPE_KEYS = {
    SearchScopeSetting.SINGLE_CHANNEL: "search_scope_single",
    SearchScopeSetting.GLOBAL_CHANNELS: "search_scope_global",
    SearchScopeSetting.GLOBALNET: "search_scope_globalnet",
}

_source_labels: dict[int, str] = {}


def source_badge(row: PackRow) -> str | None:
    """Provenance badge (CONTRACTS §12): global index the pack comes from, ``None`` for own sources."""
    if row.profile_id >= 0:
        return None
    name = _source_labels.get(row.source_id)
    return tr("result_source_badge", name) if name else None


def ask_consent(parent: QWidget) -> bool:
    """Notice and explicit consent for global mode (CONTRACTS §12)."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle(tr("global_consent_title"))
    box.setText(tr("global_consent_title"))
    box.setInformativeText(tr("global_consent_body"))
    accept = box.addButton(tr("global_consent_accept"), QMessageBox.ButtonRole.AcceptRole)
    box.addButton(tr("action_cancel"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(accept)
    box.exec()
    return box.clickedButton() is accept


def ask_xdcceu_consent(parent: QWidget) -> bool:
    """Separate consent for xdcc.eu (D-052): what is sent, where, what is stored, how to undo it.

    "Turn on" stays disabled until the user declares their right of use (error prevention,
    Nielsen heuristic 5): no consent by a single distracted click.
    """
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle(tr("xdcceu_consent_title"))
    box.setText(tr("xdcceu_consent_title"))
    box.setInformativeText(tr("xdcceu_consent_body"))
    rights = QCheckBox(tr("xdcceu_consent_rights"))
    box.setCheckBox(rights)
    accept = box.addButton(tr("xdcceu_consent_accept"), QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(tr("action_cancel"), QMessageBox.ButtonRole.RejectRole)
    accept.setEnabled(False)
    rights.toggled.connect(accept.setEnabled)
    box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() is accept and rights.isChecked()


class NoResultsHelp(QWidget):
    """Honest empty state of the global search (D-054): why nothing is shown and what to do next.

    Recognition rather than recall (Nielsen 6) and help users recover (Nielsen 9): the reason is
    stated in plain words next to the one action that fixes it (widen the scope, turn on xdcc.eu,
    use fewer words); no action is offered that would not change the outcome.
    """

    def __init__(self, ctx: UiContext, on_changed: Callable[[], None]) -> None:
        super().__init__()
        self.ctx = ctx
        self._on_changed = on_changed
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        self.scope_text = label("", "warning")
        self.scope_button = button(tr("action_search_globalnet"), None, self.search_globalnet, icon="globe")
        self.xdcceu_text = label(tr("search_hint_xdcceu_off"), "secondary")
        self.xdcceu_button = button(tr("action_enable_xdcceu"), None, self.enable_xdcceu, icon="globe")
        self.unmatched_text = label(tr("search_hint_unmatched"), "secondary")
        for w in (self.scope_text, self.scope_button, self.xdcceu_text, self.xdcceu_button, self.unmatched_text):
            if isinstance(w, QLabel):
                w.setWordWrap(True)
                box.addWidget(w)  # full width, so the sentence wraps instead of being cut
            else:
                box.addWidget(w, 0, Qt.AlignmentFlag.AlignLeft)
        self.hide()

    def update_ui(self, ui: SearchUi, global_on: bool) -> None:
        s = self.ctx.services.settings
        empty = global_on and ui.queried and ui.total == 0 and not ui.loading and not ui.live_running
        narrowed = empty and ui.wider_total > 0
        xdcceu_off = empty and not s.xdcceu_enabled
        unmatched = empty and ui.received_unmatched and not narrowed
        if narrowed:
            self.scope_text.setText(plural("search_none_in_scope", ui.wider_total, ui.wider_total))
        for w, v in ((self.scope_text, narrowed), (self.scope_button, narrowed), (self.xdcceu_text, xdcceu_off),
                     (self.xdcceu_button, xdcceu_off), (self.unmatched_text, unmatched)):  # fmt: skip
            w.setVisible(v)
        self.setVisible(narrowed or xdcceu_off or unmatched)

    def search_globalnet(self) -> None:
        svc = self.ctx.services

        def saved(_s: object) -> None:
            self.ctx.run(svc.apply_scope())
            self._on_changed()

        self.ctx.run_blocking(lambda: svc.update_settings(search_scope=SearchScopeSetting.GLOBALNET), saved)

    def enable_xdcceu(self) -> None:
        """Turns xdcc.eu on from where the need appears (consent first, once) and searches again."""
        svc = self.ctx.services
        changes: dict[str, object] = {"xdcceu_live": True}
        if svc.settings.xdcceu_consent_at <= 0:
            if not ask_xdcceu_consent(self.window()):
                return
            changes["xdcceu_consent_at"] = int(time.time() * 1000)
        search = svc.search

        def again() -> None:
            search.forget_live()
            search.refresh()

        def saved(_s: object) -> None:
            self.ctx.runtime.call(again)
            self._on_changed()

        self.ctx.run_blocking(lambda: svc.update_settings(**changes), saved)


@dataclass(frozen=True, slots=True)
class _Snapshot:
    networks: list[DirNetwork]
    channels: list[DirChannel]
    selection: ScopeSelection
    sources: list[Source]
    states: list[GlobalSourceState]
    total_packs: int


class ModeScopeBar(QWidget):
    """Mode selector, scope row and index state; saves into the settings."""

    def __init__(self, ctx: UiContext, on_changed: Callable[[], None]) -> None:
        super().__init__()
        self.ctx = ctx
        self._on_changed = on_changed
        self._snap: _Snapshot | None = None
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)

        modes = QHBoxLayout()
        self.mode_local = button(tr("search_mode_local"), "chip")
        self.mode_global = button(tr("search_mode_global"), "chip", icon="globe")
        group = QButtonGroup(self)
        group.setExclusive(True)
        for b in (self.mode_local, self.mode_global):
            b.setCheckable(True)
            group.addButton(b)
            modes.addWidget(b)
        modes.addStretch(1)
        box.addLayout(modes)
        self.mode_local.clicked.connect(lambda: self.set_mode(SearchMode.LOCAL_SOURCES))
        self.mode_global.clicked.connect(lambda: self.set_mode(SearchMode.GLOBAL_INDEX))

        self.scope_row = QWidget()
        sr = QHBoxLayout(self.scope_row)
        sr.setContentsMargins(0, 0, 0, 0)
        sr.setSpacing(6)
        self.scope_buttons: dict[SearchScopeSetting, QPushButton] = {}
        sgroup = QButtonGroup(self)
        sgroup.setExclusive(True)
        for sc, key in _SCOPE_KEYS.items():
            b = button(tr(key), "chip")
            b.setCheckable(True)
            b.setAccessibleDescription(tr("search_scope_label"))
            b.clicked.connect(lambda _c=False, s=sc: self._save(search_scope=s))
            sgroup.addButton(b)
            sr.addWidget(b)
            self.scope_buttons[sc] = b
        self.network = QComboBox()
        self.network.setAccessibleName(tr("search_scope_network"))
        self.network.activated.connect(self._network_picked)
        self.channel = QComboBox()
        self.channel.setAccessibleName(tr("search_scope_channel"))
        self.channel.activated.connect(self._channel_picked)
        sr.addWidget(self.network, 1)
        sr.addWidget(self.channel, 1)
        sr.addWidget(button(tr("search_scope_exclusions"), "text", lambda: ctx.nav.go.emit("directory")))
        box.addWidget(self.scope_row)
        self.count = label("", "secondary")
        box.addWidget(self.count)
        self.index_status = label("", "secondary")
        box.addWidget(self.index_status)
        ctx.bridge.global_states_changed.connect(lambda _s: self.reload())
        self._render()
        self.reload()

    # --- mode -------------------------------------------------------------------------------

    def toggle_mode(self) -> None:
        """Ctrl+M: toggles between the two search modes."""
        cur = self.ctx.services.settings.search_mode
        self.set_mode(SearchMode.LOCAL_SOURCES if cur is SearchMode.GLOBAL_INDEX else SearchMode.GLOBAL_INDEX)

    def set_mode(self, mode: SearchMode) -> None:
        s = self.ctx.services.settings
        if mode is SearchMode.GLOBAL_INDEX and not s.has_global_consent:
            if not ask_consent(self.window()):
                self._render()
                return
            self._save(
                search_mode=mode, global_consent_at=int(time.time() * 1000), global_consent_version=CONSENT_VERSION
            )
            return
        self._save(search_mode=mode)

    def _save(self, **changes: object) -> None:
        self.ctx.services.update_settings(**changes)
        self.ctx.run(self.ctx.services.apply_scope())
        self.reload()
        self._on_changed()

    def _network_picked(self, idx: int) -> None:
        nid = self.network.itemData(idx)
        self._save(scope_network_id=int(nid) if nid is not None else 0, scope_channel="")

    def _channel_picked(self, idx: int) -> None:
        name = self.channel.itemData(idx)
        self._save(scope_channel=str(name) if name is not None else "")

    # --- data -------------------------------------------------------------------------------

    def reload(self) -> None:
        services = self.ctx.services
        st = services.settings

        def load() -> _Snapshot:
            nets = services.directory.networks()
            nid = st.scope_network_id or None
            chans = services.directory.channels(nid) if nid is not None else []
            sel = services.directory.resolve_scope(SearchScope(st.search_scope.value), nid, st.scope_channel)
            sources = [s for s in services.index.all_sources() if s.kind.is_global]
            return _Snapshot(nets, chans, sel, sources, services.global_store.all(), services.index.total_packs())

        self.ctx.run_blocking(load, self._loaded)

    def _loaded(self, snap: _Snapshot) -> None:
        self._snap = snap
        before = dict(_source_labels)
        _source_labels.clear()
        state_by_id = {g.source_id: g for g in snap.states}
        for s in snap.sources:
            g = state_by_id.get(s.id)
            _source_labels[s.id] = (g.publisher if g is not None and g.publisher else s.label)
        self._render()
        if _source_labels != before:  # cards built before the labels arrived get their provenance badge
            self._on_changed()

    def _render(self) -> None:
        s = self.ctx.services.settings
        global_on = s.search_mode is SearchMode.GLOBAL_INDEX and s.has_global_consent
        self.mode_local.setChecked(not global_on)
        self.mode_global.setChecked(global_on)
        self.scope_row.setVisible(global_on)
        self.count.setVisible(global_on)
        self.index_status.setVisible(global_on)
        snap = self._snap
        if not global_on or snap is None:
            return
        for sc, b in self.scope_buttons.items():
            b.setChecked(sc is s.search_scope)
        needs_net = s.search_scope is not SearchScopeSetting.GLOBALNET
        self.network.setVisible(needs_net)
        self.channel.setVisible(s.search_scope is SearchScopeSetting.SINGLE_CHANNEL)
        self.network.blockSignals(True)
        self.network.clear()
        self.network.addItem(tr("search_scope_network"), None)
        for n in snap.networks:
            self.network.addItem(f"{n.name} ({n.host})", n.id)
        i = self.network.findData(s.scope_network_id) if s.scope_network_id else 0
        self.network.setCurrentIndex(max(i, 0))
        self.network.blockSignals(False)
        self.channel.blockSignals(True)
        self.channel.clear()
        self.channel.addItem(tr("search_scope_channel"), None)
        for c in snap.channels:
            if c.removed_at is None:
                self.channel.addItem(c.name, c.name)
        j = self.channel.findData(s.scope_channel) if s.scope_channel else 0
        self.channel.setCurrentIndex(max(j, 0))
        self.channel.blockSignals(False)
        sel = snap.selection
        self.count.setText(
            tr("search_scope_count", sel.channels, sel.networks) if sel.valid else tr("search_scope_none")
        )
        now = int(time.time() * 1000)
        if snap.sources:
            last = max((x.last_success_at or 0 for x in snap.sources), default=0)
            name = _source_labels[snap.sources[0].id] if len(snap.sources) == 1 else plural(
                "search_index_sources", len(snap.sources), len(snap.sources)
            )
            when = ago_text(last, now) if last else tr("search_index_never")
            self.index_status.setText(tr("search_index_status", name, when, f"{snap.total_packs:,}"))
        else:
            self.index_status.setText(tr("settings_global_none"))


class GlobalEmptyState(QWidget):
    """States ``INDEX_MISSING`` / ``INDEX_UNAUTHORIZED`` with clear actions."""

    def __init__(self, ctx: UiContext, on_switch_local: Callable[[], None]) -> None:
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self._missing = EmptyState(tr("search_global_missing_title"), tr("search_global_missing_body"), icon="globe")
        self._unauth = EmptyState(
            tr("search_global_unauthorized_title"), tr("search_global_unauthorized_body"), icon="warning"
        )
        box.addWidget(self._missing)
        box.addWidget(self._unauth)
        row = QHBoxLayout()
        row.addWidget(button(tr("action_add_endpoint"), "primary", lambda: ctx.nav.go.emit("settings"), icon="add"))
        row.addWidget(button(tr("action_import_snapshot"), None, lambda: ctx.nav.go.emit("settings"), icon="folder"))
        row.addWidget(button(tr("action_switch_local"), "text", on_switch_local))
        row.addStretch(1)
        box.addLayout(row)

    def show_outcome(self, outcome: str) -> None:
        self._missing.setVisible(outcome == "INDEX_MISSING")
        self._unauth.setVisible(outcome == "INDEX_UNAUTHORIZED")
        self.setVisible(outcome in ("INDEX_MISSING", "INDEX_UNAUTHORIZED"))


__all__ = ["GlobalEmptyState", "ModeScopeBar", "NoResultsHelp", "ask_consent", "ask_xdcceu_consent", "source_badge"]

