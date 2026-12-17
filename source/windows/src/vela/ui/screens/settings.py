"""Settings as cards (port of `SettingsScreen.kt`).

Only options with a real effect on Windows appear: no dynamic colors,
vibration, "Wi-Fi only" or pause on network change (phone concepts).
Search (mode, global index, automatic LIST) and periodic packlist updates
live in :mod:`global_settings` (M6).

Every change is applied immediately to the view and saved with
`AppServices.update_settings` in a worker thread. The confirmations and the
folder picker are replaceable attributes (`confirm`, `pick_folder`) so tests
do not block on modal windows.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QRegularExpression, QSignalBlocker
from PySide6.QtGui import QFont, QRegularExpressionValidator, QShowEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from vela import __version__
from vela.data.server_profile import random_nick
from vela.data.settings import AppLanguage, AppSettings, ThemeMode
from vela.download.part_storage import default_destination
from vela.i18n import plural, set_language, tr
from vela.ui.context import UiContext
from vela.ui.screens.global_settings import GlobalSearchCard, SyncCard
from vela.ui.widgets import Card, button, label, scroll, title

PORT_MIN, PORT_MAX = 1024, 65535

_THEMES: tuple[tuple[ThemeMode, str], ...] = (
    (ThemeMode.SYSTEM, "theme_SYSTEM"),
    (ThemeMode.DARK, "theme_DARK"),
    (ThemeMode.LIGHT, "theme_LIGHT"),
)
_LANGUAGES: tuple[tuple[AppLanguage, str], ...] = (
    (AppLanguage.SYSTEM, "lang_SYSTEM"),
    (AppLanguage.ITALIAN, "lang_ITALIAN"),
    (AppLanguage.ENGLISH, "lang_ENGLISH"),
    (AppLanguage.GERMAN, "lang_GERMAN"),
)


def parse_port_range(lo: str, hi: str) -> tuple[int, int] | None:
    """Passive DCC range if valid (1024-65535, first <= second), otherwise None."""
    if not (lo.isdigit() and hi.isdigit()):
        return None
    a, b = int(lo), int(hi)
    if PORT_MIN <= a <= PORT_MAX and PORT_MIN <= b <= PORT_MAX and a <= b:
        return a, b
    return None


def _ask(parent: QWidget, heading: str, body: str) -> bool:
    box = QMessageBox(QMessageBox.Icon.Warning, heading, body, QMessageBox.StandardButton.NoButton, parent)
    ok = box.addButton(tr("action_confirm"), QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(tr("action_cancel"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() is ok


def _bold(text: str) -> QLabel:
    w = label(text)
    font = QFont(w.font())
    font.setBold(True)
    w.setFont(font)
    return w


class _Stepper(QWidget):
    """Numeric value with - / +, accessible labels `cd_decrease`/`cd_increase`."""

    def __init__(self, text: str, on_dec: Callable[[], None], on_inc: Callable[[], None]) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self._text = text
        row.addWidget(label(text), 1)
        self.dec = button("−", None, on_dec, tr("cd_decrease", text))
        self.dec.setAccessibleName(tr("cd_decrease", text))
        self.value = label("", wrap=False)
        self.inc = button("+", None, on_inc, tr("cd_increase", text))
        self.inc.setAccessibleName(tr("cd_increase", text))
        for w in (self.dec, self.value, self.inc):
            row.addWidget(w)

    def set(self, value: str, can_dec: bool, can_inc: bool) -> None:
        self.value.setText(value)
        self.value.setAccessibleName(f"{self._text}: {value}")
        self.dec.setEnabled(can_dec)
        self.inc.setEnabled(can_inc)


class SettingsScreen(QWidget):
    """App settings (appearance, identity, DCC security, queue, folder, panel, Windows, info)."""

    def __init__(self, ctx: UiContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._s: AppSettings = ctx.services.settings
        self.confirm: Callable[[str, str], bool] = lambda heading, body: _ask(self, heading, body)
        self.pick_folder: Callable[[str], str] = lambda start: QFileDialog.getExistingDirectory(
            self, tr("settings_folder_choose"), start)

        content = QWidget()
        self._box = QVBoxLayout(content)
        self._box.setContentsMargins(16, 16, 16, 16)
        self._box.setSpacing(12)
        self._box.addWidget(title(tr("settings_title")))
        self._build_appearance()
        self._build_identity()
        self._build_search()
        self._build_folder()
        self._build_queue()
        self._build_network()
        self._build_dcc()
        self._build_panel()
        self._build_windows()
        self._build_logs()
        self._build_info()
        self.reset_button = button(tr("settings_reset"), None, self.reset_defaults)
        self._box.addWidget(self.reset_button)
        self._box.addStretch(1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll(content))
        self._apply()
        self.refresh_sources()

    # --- Construction --------------------------------------------------------------------------

    def _card(self, heading: str, desc: str | None = None) -> Card:
        card = Card()
        card.box.addWidget(_bold(heading))
        if desc:
            card.box.addWidget(label(desc, "secondary"))
        self._box.addWidget(card)
        return card

    def _toggle(self, card: Card, text: str, desc: str, on_click: Callable[[bool], None]) -> QCheckBox:
        check = QCheckBox(text)
        check.setAccessibleDescription(desc)
        check.clicked.connect(lambda checked: on_click(bool(checked)))
        card.box.addWidget(check)
        d = label(desc, "secondary")
        d.setContentsMargins(26, 0, 0, 0)
        card.box.addWidget(d)
        return check

    def _build_appearance(self) -> None:
        card = self._card(tr("settings_appearance"))
        self.theme_radios: dict[ThemeMode, QRadioButton] = {}
        group = QButtonGroup(self)
        for mode, key in _THEMES:
            r = QRadioButton(tr(key))
            r.clicked.connect(lambda _c=False, m=mode: self.set_theme(m))
            group.addButton(r)
            card.box.addWidget(r)
            self.theme_radios[mode] = r
        card.box.addWidget(_bold(tr("settings_language")))
        card.box.addWidget(label(tr("settings_language_desc"), "secondary"))
        self.language_radios: dict[AppLanguage, QRadioButton] = {}
        lang_group = QButtonGroup(self)
        for lang, key in _LANGUAGES:
            r = QRadioButton(tr(key))
            r.clicked.connect(lambda _c=False, la=lang: self.set_language(la))
            lang_group.addButton(r)
            card.box.addWidget(r)
            self.language_radios[lang] = r

    def _build_identity(self) -> None:
        card = self._card(tr("settings_identity"), tr("settings_identity_desc"))
        row = QHBoxLayout()
        self.nick_label = label("", "mono", selectable=True)
        row.addWidget(self.nick_label, 1)
        row.addWidget(button(tr("settings_identity_regen"), None, self.regenerate_nick))
        card.box.addLayout(row)
        self.invisible_check = self._toggle(card, tr("settings_invisible"), tr("settings_invisible_desc"),
                                            lambda v: self._save(invisible_mode=v))

    def _build_search(self) -> None:
        card = self._card(tr("settings_search"), tr("settings_search_desc"))
        self.global_card = GlobalSearchCard(self._ctx, card)
        sync = self._card(tr("settings_sync"), tr("settings_sync_desc"))
        self.sync_card = SyncCard(self._ctx, sync)

    def _build_folder(self) -> None:
        card = self._card(tr("settings_folder"), tr("settings_folder_desc"))
        self.folder_label = _bold("")
        self.folder_path = label("", "mono", selectable=True)
        card.box.addWidget(self.folder_label)
        card.box.addWidget(self.folder_path)
        row = QHBoxLayout()
        row.addWidget(button(tr("settings_folder_choose"), None, self.choose_folder))
        self.folder_default_button = button(tr("settings_folder_default_use"), "text",
                                            lambda: self._save(download_tree_uri=""))
        row.addWidget(self.folder_default_button)
        row.addStretch(1)
        card.box.addLayout(row)

    def _build_queue(self) -> None:
        card = self._card(tr("settings_queue"), tr("settings_queue_desc"))
        self.parallel = _Stepper(tr("settings_parallel"), lambda: self._step("max_parallel", -1, 1, 5),
                                 lambda: self._step("max_parallel", 1, 1, 5))
        self.bot_delay = _Stepper(tr("settings_bot_delay"), lambda: self._step("same_bot_delay_sec", -1, 2, 60),
                                  lambda: self._step("same_bot_delay_sec", 1, 2, 60))
        self.offer_timeout = _Stepper(tr("settings_offer_timeout"),
                                      lambda: self._step("offer_timeout_sec", -30, 30, 600),
                                      lambda: self._step("offer_timeout_sec", 30, 30, 600))
        self.inactivity = _Stepper(tr("settings_inactivity"),
                                   lambda: self._step("inactivity_timeout_sec", -15, 15, 600),
                                   lambda: self._step("inactivity_timeout_sec", 15, 15, 600))
        for w in (self.parallel, self.bot_delay, self.offer_timeout, self.inactivity):
            card.box.addWidget(w)
        self.turbo_check = self._toggle(card, tr("settings_turbo"), tr("settings_turbo_desc"), self.set_turbo)

    def _build_network(self) -> None:
        card = self._card(tr("settings_network"))
        self.passive_check = self._toggle(card, tr("settings_passive"), tr("settings_passive_desc"),
                                          lambda v: self._save(passive_dcc=v))
        self.port_box = QWidget()
        box = QVBoxLayout(self.port_box)
        box.setContentsMargins(0, 0, 0, 0)
        digits = QRegularExpression(r"\d{0,5}")
        row = QHBoxLayout()
        self.port_from = QLineEdit()
        self.port_to = QLineEdit()
        for edit, key in ((self.port_from, "settings_port_from"), (self.port_to, "settings_port_to")):
            edit.setValidator(QRegularExpressionValidator(digits, edit))
            edit.setPlaceholderText(tr(key))
            edit.setAccessibleName(tr(key))
            edit.setToolTip(tr(key))
            edit.textChanged.connect(lambda _t: self._update_port_state())
            row.addWidget(label(tr(key), wrap=False))
            row.addWidget(edit, 1)
        box.addLayout(row)
        row2 = QHBoxLayout()
        self.port_hint = label("", "secondary")
        row2.addWidget(self.port_hint, 1)
        self.port_save: QPushButton = button(tr("action_save"), "text", self.save_ports)
        row2.addWidget(self.port_save)
        box.addLayout(row2)
        card.box.addWidget(self.port_box)

    def _build_dcc(self) -> None:
        card = self._card(tr("settings_dcc"))
        self.local_check = self._toggle(card, tr("settings_dcc_local"), tr("win_settings_dcc_local_desc"),
                                        self.set_allow_local)

    def _build_panel(self) -> None:
        card = self._card(tr("settings_panel"))
        self.detailed_check = self._toggle(card, tr("settings_detailed"), tr("settings_detailed_desc"),
                                           lambda v: self._save(detailed_explanations=v))

    def _build_windows(self) -> None:
        card = Card()  # Windows only: the switch is the card title
        self._box.addWidget(card)
        self.tray_check = QCheckBox(tr("win_close_to_tray"))
        self.tray_check.setAccessibleDescription(tr("win_close_to_tray_desc"))
        self.tray_check.setChecked(self._ctx.close_to_tray())
        self.tray_check.clicked.connect(lambda checked: self.set_close_to_tray(bool(checked)))
        card.box.addWidget(self.tray_check)
        card.box.addWidget(label(tr("win_close_to_tray_desc"), "secondary"))

    def _build_logs(self) -> None:
        card = self._card(tr("settings_logs"), tr("settings_logs_desc"))
        # Export lives in the Log and console screen.
        row = QHBoxLayout()
        row.addWidget(button(tr("more_console"), None, lambda: self._ctx.nav.go.emit("console"),
                             tr("more_console_desc")))
        row.addStretch(1)
        card.box.addLayout(row)

    def _build_info(self) -> None:
        card = self._card(tr("settings_info"))
        card.box.addWidget(_bold(tr("app_full_name")))
        card.box.addWidget(label(tr("settings_info_version", __version__)))
        self.sources_label = label(tr("settings_info_sources"))
        card.box.addWidget(self.sources_label)
        card.box.addWidget(label(tr("settings_info_engine")))
        card.box.addWidget(label(tr("settings_info_privacy")))
        card.box.addWidget(label(tr("legal_notice"), "secondary"))

    # --- State -> view -------------------------------------------------------------------------

    @property
    def settings(self) -> AppSettings:
        return self._s

    def _apply(self) -> None:
        s = self._s
        for mode, r in self.theme_radios.items():
            with QSignalBlocker(r):
                r.setChecked(s.theme == mode)
        for lang, r in self.language_radios.items():
            with QSignalBlocker(r):
                r.setChecked(s.language == lang)
        self.nick_label.setText(s.global_nick or "—")
        checks = (
            (self.invisible_check, s.invisible_mode),
            (self.turbo_check, s.turbo_ack),
            (self.passive_check, s.passive_dcc),
            (self.local_check, s.allow_local_dcc_hosts),
            (self.detailed_check, s.detailed_explanations),
        )
        for check, value in checks:
            with QSignalBlocker(check):
                check.setChecked(value)
        self.global_card.apply(s)
        self.sync_card.apply(s)
        if s.download_tree_uri:
            self.folder_label.setText(Path(s.download_tree_uri).name or s.download_tree_uri)
            self.folder_path.setText(s.download_tree_uri)
        else:
            self.folder_label.setText(tr("win_settings_folder_default"))
            self.folder_path.setText(str(default_destination()))
        self.folder_default_button.setVisible(bool(s.download_tree_uri))
        self.parallel.set(str(s.max_parallel), s.max_parallel > 1, s.max_parallel < 5)
        self.bot_delay.set(tr("unit_seconds", s.same_bot_delay_sec), s.same_bot_delay_sec > 2,
                           s.same_bot_delay_sec < 60)
        self.offer_timeout.set(tr("unit_seconds", s.offer_timeout_sec), s.offer_timeout_sec > 30,
                               s.offer_timeout_sec < 600)
        self.inactivity.set(tr("unit_seconds", s.inactivity_timeout_sec), s.inactivity_timeout_sec > 15,
                            s.inactivity_timeout_sec < 600)
        self.port_box.setVisible(s.passive_dcc)
        for edit, port in ((self.port_from, s.passive_port_min), (self.port_to, s.passive_port_max)):
            with QSignalBlocker(edit):
                edit.setText(str(port))
        self._update_port_state()

    def _update_port_state(self) -> None:
        parsed = parse_port_range(self.port_from.text(), self.port_to.text())
        valid = parsed is not None
        self.port_hint.setText(tr("settings_port_hint") if valid else tr("settings_port_invalid"))
        self.port_hint.setProperty("role", "secondary" if valid else "error")
        self.port_from.setProperty("invalid", not valid)
        self.port_to.setProperty("invalid", not valid)
        for w in (self.port_hint, self.port_from, self.port_to):  # reapply the style after the property change
            w.style().unpolish(w)
            w.style().polish(w)
        self.port_save.setEnabled(parsed is not None and parsed != (self._s.passive_port_min,
                                                                     self._s.passive_port_max))

    # --- Actions -------------------------------------------------------------------------------

    def _save(self, **changes: object) -> None:
        """Applies immediately to the view and saves in a worker thread; the saved value returns to the view."""
        self._s = replace(self._s, **changes)  # type: ignore[arg-type]
        self._apply()
        svc = self._ctx.services
        self._ctx.run_blocking(lambda: svc.update_settings(**changes), self._on_saved)

    def _on_saved(self, saved: AppSettings) -> None:
        if not isValid(self):  # screen already rebuilt (e.g. language change) before the save finished
            return
        self._s = saved
        self._apply()

    def _step(self, name: str, delta: int, lo: int, hi: int) -> None:
        current: int = getattr(self._s, name)
        value = min(max(current + delta, lo), hi)
        if value != current:
            self._save(**{name: value})

    def set_theme(self, mode: ThemeMode) -> None:
        if mode == self._s.theme:
            return
        self._s = replace(self._s, theme=mode)
        self._apply()
        svc = self._ctx.services

        def done(saved: AppSettings) -> None:
            self._on_saved(saved)
            self._ctx.nav.theme_changed.emit()

        self._ctx.run_blocking(lambda: svc.update_settings(theme=mode), done)

    def set_language(self, lang: AppLanguage) -> None:
        if lang == self._s.language:
            return
        self._s = replace(self._s, language=lang)
        self._apply()
        svc = self._ctx.services

        def done(saved: AppSettings) -> None:
            if isValid(self):
                self._s = saved
            set_language(lang.tag or "SYSTEM")
            # The window rebuilds the screens (this one included) with the new language.
            self._ctx.nav.retranslate.emit()

        self._ctx.run_blocking(lambda: svc.update_settings(language=lang), done)

    def regenerate_nick(self) -> None:
        self._save(global_nick=random_nick())

    def set_turbo(self, value: bool) -> None:
        if value and not self.confirm(tr("settings_turbo_warning_title"), tr("settings_turbo_warning_body")):
            self._apply()
            return
        self._save(turbo_ack=value)

    def set_allow_local(self, value: bool) -> None:
        if value and not self.confirm(tr("settings_dcc_warning_title"), tr("settings_dcc_warning_body")):
            self._apply()
            return
        self._save(allow_local_dcc_hosts=value)

    def save_ports(self) -> None:
        parsed = parse_port_range(self.port_from.text(), self.port_to.text())
        if parsed is not None:
            self._save(passive_port_min=parsed[0], passive_port_max=parsed[1])

    def choose_folder(self) -> None:
        start = self._s.download_tree_uri or str(default_destination())
        chosen = self.pick_folder(start)
        if chosen:
            self._save(download_tree_uri=str(Path(chosen)))

    def set_close_to_tray(self, value: bool) -> None:
        self._ctx.prefs.setValue("close_to_tray", value)
        self._ctx.prefs.sync()

    def reset_defaults(self) -> None:
        if not self.confirm(tr("settings_reset"), tr("settings_reset_confirm")):
            return
        svc = self._ctx.services
        old_theme = self._s.theme

        def work() -> AppSettings:
            svc.settings_repo.reset_to_safe_defaults()
            svc.settings = svc.settings_repo.load()
            return svc.settings

        def done(saved: AppSettings) -> None:
            self._on_saved(saved)
            self._ctx.nav.toast.emit(tr("settings_reset_done"))
            if saved.theme != old_theme:
                self._ctx.nav.theme_changed.emit()

        self._ctx.run_blocking(work, done)

    def refresh_sources(self) -> None:
        """Real count of active sources (index read in a worker thread)."""
        index = self._ctx.services.index

        def count() -> int:
            return sum(1 for s in index.all_sources() if s.enabled)

        self._ctx.run_blocking(count, self._show_sources)

    def _show_sources(self, n: int) -> None:
        if not isValid(self):
            return
        self.sources_label.setText(tr("settings_info_sources") if n == 0
                                   else plural("settings_info_sources_n", n, n))

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh_sources()
