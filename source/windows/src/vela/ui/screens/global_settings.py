"""Settings -> Search and source updates (M6_DESIGN.md §3, §5).

- Mode (default "My sources", D-048); the global index asks for consent on
  first activation.
- Global index sources: state, last update, next check, packs, bytes (last,
  month, estimate), "Update now", removal.
- "Add endpoint" (URL + mandatory declaration of the right to use it),
  "Import snapshot", "Disable and delete global index".
- Check cadence, monthly limit, automatic LIST.
- Periodic update of URL packlists (crawler over the user's sources).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from vela.data.global_index import GlobalFormatError
from vela.data.global_store import GlobalSourceState, SyncState
from vela.data.index_repository import Source
from vela.data.settings import CONSENT_VERSION, SYNC_INTERVALS, AppSettings, SearchMode
from vela.i18n import plural, tr
from vela.services.global_sync import SyncReport
from vela.ui import texts
from vela.ui.context import UiContext
from vela.ui.screens.global_search import ask_consent, ask_xdcceu_consent
from vela.ui.widgets import Card, ago_text, button, clear_layout, label, size_text

_STATE_KEYS = {
    SyncState.IDLE: "global_state_idle",
    SyncState.CHECKING: "global_state_checking",
    SyncState.DOWNLOADING: "global_state_downloading",
    SyncState.VALIDATING: "global_state_validating",
    SyncState.APPLYING: "global_state_applying",
    SyncState.ERROR_RETRYABLE: "global_state_error_retryable",
    SyncState.ERROR_FINAL: "global_state_error_final",
    SyncState.DISABLED: "global_state_disabled",
}
_INTERVALS = ((15, "interval_15m"), (60, "interval_1h"), (360, "interval_6h"), (0, "interval_manual"))
_BUDGETS = (0, 100, 250, 500, 1000, 2000, 5000)
SNAPSHOT_FILTER = "*.json *.gz"


def _toggle(box: QVBoxLayout, text: str, desc: str) -> QCheckBox:
    check = QCheckBox(text)
    check.setAccessibleDescription(desc)
    box.addWidget(check)
    d = label(desc, "secondary")
    d.setContentsMargins(26, 0, 0, 0)
    box.addWidget(d)
    return check


class AddEndpointDialog(QDialog):
    """Manifest URL + mandatory declaration of the right to use it (M6_DESIGN §5)."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("add_endpoint_title"))
        self.setMinimumWidth(520)
        box = QVBoxLayout(self)
        box.addWidget(label(tr("add_endpoint_hint"), "secondary"))
        self.url = QLineEdit()
        self.url.setPlaceholderText(tr("add_endpoint_url"))
        self.url.setAccessibleName(tr("add_endpoint_url"))
        box.addWidget(self.url)
        self.rights = QCheckBox(tr("add_endpoint_rights"))
        box.addWidget(self.rights)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button(tr("action_cancel"), "text", self.reject))
        self.ok = button(tr("action_add"), "primary", self.accept)
        row.addWidget(self.ok)
        box.addLayout(row)
        self.url.textChanged.connect(lambda _t: self._validate())
        self.rights.toggled.connect(lambda _c: self._validate())
        self._validate()

    def _validate(self) -> None:
        u = self.url.text().strip().lower()
        self.ok.setEnabled(self.rights.isChecked() and u.startswith(("http://", "https://")) and len(u) > 10)


@dataclass(frozen=True, slots=True)
class _Row:
    source: Source
    state: GlobalSourceState | None


class GlobalSearchCard(QWidget):
    """Content of the Settings -> Search tab."""

    def __init__(self, ctx: UiContext, card: Card) -> None:
        super().__init__()
        self.ctx = ctx
        box = card.box
        self.mode_local = QRadioButton(tr("search_mode_local"))
        self.mode_global = QRadioButton(tr("search_mode_global"))
        self.mode_local.clicked.connect(lambda _c=False: self._set_mode(SearchMode.LOCAL_SOURCES))
        self.mode_global.clicked.connect(lambda _c=False: self._set_mode(SearchMode.GLOBAL_INDEX))
        box.addWidget(self.mode_local)
        box.addWidget(self.mode_global)

        box.addWidget(label(tr("settings_global_sources"), "strong"))
        self.rows = QVBoxLayout()
        self.rows.setSpacing(8)
        box.addLayout(self.rows)
        actions = QHBoxLayout()
        actions.addWidget(button(tr("action_add_endpoint"), "primary", self.add_endpoint, icon="add"))
        actions.addWidget(button(tr("action_import_snapshot"), None, self.import_snapshot, icon="folder"))
        actions.addStretch(1)
        box.addLayout(actions)

        grid = QHBoxLayout()
        grid.addWidget(label(tr("settings_global_interval")))
        self.interval = QComboBox()
        self.interval.setAccessibleName(tr("settings_global_interval"))
        for minutes, key in _INTERVALS:
            self.interval.addItem(tr(key), minutes)
        self.interval.activated.connect(lambda i: self._save(global_interval_min=int(self.interval.itemData(i))))
        grid.addWidget(self.interval)
        grid.addSpacing(16)
        grid.addWidget(label(tr("settings_global_budget")))
        self.budget = QComboBox()
        self.budget.setAccessibleName(tr("settings_global_budget"))
        for mb in _BUDGETS:
            self.budget.addItem(tr("budget_none") if mb == 0 else tr("budget_mb", mb), mb)
        self.budget.activated.connect(lambda i: self._save(global_budget_mb=int(self.budget.itemData(i))))
        grid.addWidget(self.budget)
        grid.addStretch(1)
        box.addLayout(grid)

        self.auto_list = _toggle(box, tr("settings_auto_list"), tr("settings_auto_list_desc"))
        self.auto_list.clicked.connect(lambda c: self._save(auto_channel_list=bool(c)))
        self.pw_live = _toggle(box, tr("settings_pw_live"), tr("settings_pw_live_desc"))
        self.pw_live.clicked.connect(lambda c: self._save(pw_live=bool(c)))
        self.xdcceu_live = _toggle(box, tr("settings_xdcceu_live"), tr("settings_xdcceu_live_desc"))
        self.xdcceu_live.clicked.connect(self._set_xdcceu)
        self.auto_sources = _toggle(box, tr("settings_auto_sources"), tr("settings_auto_sources_desc"))
        self.auto_sources.clicked.connect(lambda c: self._save(auto_sources=bool(c)))

        self.disable = button(tr("action_disable_global"), "danger", self.disable_global, icon="delete")
        box.addWidget(self.disable)
        ctx.bridge.global_states_changed.connect(lambda _s: self.reload())
        self.apply(ctx.services.settings)
        self.reload()

    # --- state ------------------------------------------------------------------------------

    def apply(self, s: AppSettings) -> None:
        global_on = s.search_mode is SearchMode.GLOBAL_INDEX and s.has_global_consent
        for r, v in ((self.mode_local, not global_on), (self.mode_global, global_on)):
            with QSignalBlocker(r):
                r.setChecked(v)
        with QSignalBlocker(self.interval):
            self.interval.setCurrentIndex(max(0, self.interval.findData(s.global_interval_min)))
        with QSignalBlocker(self.budget):
            i = self.budget.findData(s.global_budget_mb)
            if i < 0:
                self.budget.addItem(tr("budget_mb", s.global_budget_mb), s.global_budget_mb)
                i = self.budget.count() - 1
            self.budget.setCurrentIndex(i)
        with QSignalBlocker(self.auto_list):
            self.auto_list.setChecked(s.auto_channel_list)
        with QSignalBlocker(self.pw_live):
            self.pw_live.setChecked(s.pw_live)
        with QSignalBlocker(self.auto_sources):
            self.auto_sources.setChecked(s.auto_sources)
        with QSignalBlocker(self.xdcceu_live):
            self.xdcceu_live.setChecked(s.xdcceu_enabled)

    def reload(self) -> None:
        svc = self.ctx.services

        def load() -> list[_Row]:
            states = {g.source_id: g for g in svc.global_store.all()}
            return [_Row(s, states.get(s.id)) for s in svc.index.all_sources() if s.kind.is_global]

        self.ctx.run_blocking(load, self._render)

    def _render(self, rows: list[_Row]) -> None:
        clear_layout(self.rows)
        self.disable.setEnabled(bool(rows) or self.ctx.services.settings.has_global_consent)
        if not rows:
            self.rows.addWidget(label(tr("settings_global_none"), "secondary"))
            return
        now = int(time.time() * 1000)
        live = self.ctx.services.global_sync.states.value
        for r in rows:
            self.rows.addWidget(self._row(r, now, live.get(r.source.id)))

    def _row(self, r: _Row, now: int, live: SyncState | None) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 4, 0, 4)
        v.setSpacing(2)
        st, src = r.state, r.source
        name = (st.publisher if st is not None and st.publisher else src.label)
        state = live or (st.state if st is not None else SyncState.IDLE)
        head = QHBoxLayout()
        head.addWidget(label(tr("global_attribution", name), "strong"), 1)
        head.addWidget(label(tr(_STATE_KEYS[state]), "warning" if state.name.startswith("ERROR") else "secondary"))
        v.addLayout(head)
        updated = ago_text(src.last_success_at, now) if src.last_success_at else tr("search_index_never")
        if st is None or not st.manifest_url or st.next_check_at is None:
            nxt = tr("global_next_manual")
        else:
            nxt = datetime.fromtimestamp(st.next_check_at / 1000, UTC).astimezone().strftime("%H:%M")
        v.addWidget(label(tr("global_source_detail", f"{src.pack_count:,}", updated, nxt), "secondary"))
        if st is not None and st.manifest_url:
            v.addWidget(label(st.manifest_url, "mono", selectable=True))
            days = max(1.0, (now - (st.month_started_at or now)) / 86_400_000)
            estimate = int(st.bytes_month / days * 30)
            v.addWidget(label(tr("global_source_bytes", size_text(st.bytes_last), size_text(st.bytes_month),
                                 size_text(estimate)), "secondary"))  # fmt: skip
        if src.last_error:
            v.addWidget(label(texts.error(src.last_error).what, "warning"))
        actions = QHBoxLayout()
        if st is not None and st.manifest_url:
            actions.addWidget(button(tr("action_update_now"), None, lambda: self.update_now(src.id), icon="refresh"))
        actions.addWidget(button(tr("action_remove"), "text", lambda: self.remove(src.id), icon="delete"))
        actions.addStretch(1)
        v.addLayout(actions)
        return w

    # --- actions ----------------------------------------------------------------------------

    def _save(self, **changes: object) -> None:
        svc = self.ctx.services

        def saved(s: AppSettings) -> None:
            self.apply(s)
            self.ctx.run(svc.apply_scope())

        self.ctx.run_blocking(lambda: svc.update_settings(**changes), saved)

    def _set_xdcceu(self, checked: bool) -> None:
        """Off by default; switching it on needs the separate consent once (D-052)."""
        s = self.ctx.services.settings
        if not checked:
            self._save(xdcceu_live=False)
            return
        if s.xdcceu_consent_at <= 0:
            if not ask_xdcceu_consent(self.window()):
                self.apply(s)
                return
            self._save(xdcceu_live=True, xdcceu_consent_at=int(time.time() * 1000))
            return
        self._save(xdcceu_live=True)

    def _set_mode(self, mode: SearchMode) -> None:
        s = self.ctx.services.settings
        if mode is SearchMode.GLOBAL_INDEX and not s.has_global_consent:
            if not ask_consent(self.window()):
                self.apply(s)
                return
            self._save(search_mode=mode, global_consent_at=int(time.time() * 1000),
                       global_consent_version=CONSENT_VERSION)  # fmt: skip
            return
        self._save(search_mode=mode)

    def add_endpoint(self) -> None:
        dlg = AddEndpointDialog(self.window())
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        url = dlg.url.text().strip()
        svc = self.ctx.services

        def add() -> int:
            return svc.global_sync.add_endpoint(url)

        def added(sid: int) -> None:
            self.reload()
            self.update_now(sid)

        def failed(exc: BaseException) -> None:
            code = exc.code if isinstance(exc, GlobalFormatError) else "IDX-URL"
            self.ctx.nav.toast.emit(texts.error(code).what)

        self.ctx.run_blocking(add, added, failed)

    def update_now(self, source_id: int) -> None:
        svc = self.ctx.services

        def done(report: SyncReport) -> None:
            if report.busy:
                self.ctx.nav.toast.emit(tr("global_update_running"))
            elif report.error:
                self.ctx.nav.toast.emit(texts.error(report.error).what)
            self.reload()
            self.ctx.run(svc.apply_scope())

        self.ctx.run_blocking(lambda: svc.global_sync.sync_blocking(source_id, forced=True), done)

    def import_snapshot(self) -> None:
        path, _f = QFileDialog.getOpenFileName(self.window(), tr("action_import_snapshot"), "", SNAPSHOT_FILTER)
        if not path:
            return
        svc = self.ctx.services

        def done(result: tuple[int, SyncReport]) -> None:
            report = result[1]
            if report.error:
                self.ctx.nav.toast.emit(texts.error(report.error).what)
            self.reload()
            self.ctx.run(svc.apply_scope())

        self.ctx.run_blocking(lambda: svc.global_sync.import_file(Path(path)), done)

    def remove(self, source_id: int) -> None:
        svc = self.ctx.services
        self.ctx.run_blocking(lambda: svc.global_sync.remove(source_id), lambda _r: self.reload())

    def disable_global(self) -> None:
        answer = QMessageBox.question(self.window(), tr("action_disable_global"), tr("disable_global_confirm"))
        if answer != QMessageBox.StandardButton.Yes:
            return
        svc = self.ctx.services

        def wipe() -> AppSettings:
            svc.global_sync.delete_all()
            return svc.update_settings(
                search_mode=SearchMode.LOCAL_SOURCES, global_consent_at=0, global_consent_version=""
            )

        def done(s: AppSettings) -> None:
            self.apply(s)
            self.reload()
            self.ctx.run(svc.apply_scope())

        self.ctx.run_blocking(wipe, done)


class SyncCard(QWidget):
    """Periodic update of URL packlists (crawler over the user's sources)."""

    def __init__(self, ctx: UiContext, card: Card) -> None:
        super().__init__()
        self.ctx = ctx
        self.periodic = _toggle(card.box, tr("settings_sync_periodic"), tr("settings_sync_periodic_desc"))
        self.periodic.clicked.connect(lambda c: self._save(periodic_sync=bool(c)))
        self.every = QComboBox()
        self.every.setAccessibleName(tr("settings_sync_periodic"))
        for h in SYNC_INTERVALS:
            self.every.addItem(plural("settings_sync_every", h, h), h)
        self.every.activated.connect(lambda i: self._save(sync_interval_hours=int(self.every.itemData(i))))
        card.box.addWidget(self.every)
        self.apply(ctx.services.settings)

    def apply(self, s: AppSettings) -> None:
        with QSignalBlocker(self.periodic):
            self.periodic.setChecked(s.periodic_sync)
        with QSignalBlocker(self.every):
            self.every.setCurrentIndex(max(0, self.every.findData(s.sync_interval_hours)))
        self.every.setEnabled(s.periodic_sync)

    def _save(self, **changes: object) -> None:
        svc = self.ctx.services
        self.ctx.run_blocking(lambda: svc.update_settings(**changes), self.apply)


__all__ = ["AddEndpointDialog", "GlobalSearchCard", "SyncCard"]
