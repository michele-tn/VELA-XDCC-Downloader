"""Learn and Settings screens: real services in a temporary folder, no network, no modal dialog."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton
from pytestqt.qtbot import QtBot

from vela.core_irc.explainer import Direction, ExplainField, Explanation, LearnTopic, Severity
from vela.core_irc.verification import CONSOLE, STEPS
from vela.data.settings import AppLanguage, SearchMode, ThemeMode
from vela.i18n import current_language, set_language, tr
from vela.services.connections import PanelEntry
from vela.ui import texts
from vela.ui.context import UiContext
from vela.ui.screens.learn import LearnScreen
from vela.ui.screens.settings import SettingsScreen, parse_port_range


def _entry(entry_id: int, topic: LearnTopic, direction: Direction, wire: str, *, origin: str | None = None,
           template: str = "explain.join.out", args: dict[str, str] | None = None) -> PanelEntry:
    explanation = Explanation(template, args or {"channel": "#prova"}, topic, Severity.INFO, wire,
                              (ExplainField("field.channel", "#prova", True),))
    command = wire.split(maxsplit=1)[0]
    return PanelEntry(entry_id, 0, "net", "irc.example.test", direction, command, wire, explanation, origin)


def _wait_saved(qtbot: QtBot, ctx: UiContext, check: Callable[[], bool]) -> None:
    qtbot.waitUntil(lambda: check() and True, timeout=5000)
    # The file on disk must contain the value (not just the in-memory copy).
    qtbot.waitUntil(lambda: ctx.services.settings_repo.load() == ctx.services.settings, timeout=5000)


def _texts(widget: object) -> list[str]:
    from PySide6.QtWidgets import QWidget

    assert isinstance(widget, QWidget)
    return [w.text() for w in widget.findChildren(QLabel)]


# --- LearnScreen --------------------------------------------------------------------------------


def test_learn_list_shows_8_cards_and_security_section(qtbot: QtBot, ctx: UiContext) -> None:
    screen = LearnScreen(ctx)
    qtbot.addWidget(screen)
    labels = _texts(screen)
    assert tr("learn_main_section") in labels
    assert tr("learn_security_section") in labels
    for t in LearnTopic:
        title = texts.learn(t, "title")
        assert title, f"missing title for {t}"
        assert title in labels
        assert texts.learn(t, "purpose") in labels
    assert len([t for t in LearnTopic if not t.security]) == 8
    assert tr("verify_title", 0, len(STEPS)) in labels


def test_show_topic_opens_card_with_default_example(qtbot: QtBot, ctx: UiContext) -> None:
    screen = LearnScreen(ctx)
    qtbot.addWidget(screen)
    screen.show()
    screen.show_topic(LearnTopic.WHOIS)
    assert screen.current_topic is LearnTopic.WHOIS
    labels = _texts(screen)
    for section in ("purpose", "syntax", "example", "variants", "replies", "errors", "classic"):
        assert texts.learn(LearnTopic.WHOIS, section) in labels
    assert tr("learn_s_example_default") in labels
    screen.show_list()
    assert screen.current_topic is None


def test_card_shows_last_real_example_and_try_in_console(qtbot: QtBot, ctx: UiContext) -> None:
    screen = LearnScreen(ctx)
    qtbot.addWidget(screen)
    screen.show_topic(LearnTopic.JOIN)
    real = _entry(1, LearnTopic.JOIN, Direction.OUT, "JOIN #prova")
    ctx.bridge.examples_changed.emit({LearnTopic.JOIN: real})
    labels = _texts(screen)
    assert tr("learn_s_example") in labels
    assert "JOIN #prova" in labels
    assert texts.explanation(real.explanation) in labels
    assert f"{texts.field_label('field.channel')}: #prova" in labels
    try_btn = screen.findChild(QPushButton, "learn_try_console")
    assert try_btn is not None
    assert not try_btn.isEnabled()  # no server connected
    assert tr("learn_try_needs_server") in labels


def test_masked_example_is_never_offered_to_console(qtbot: QtBot, ctx: UiContext) -> None:
    screen = LearnScreen(ctx)
    qtbot.addWidget(screen)
    screen.show_topic(LearnTopic.PRIVMSG)
    masked = _entry(2, LearnTopic.PRIVMSG, Direction.OUT, "PRIVMSG NickServ :IDENTIFY ****")
    ctx.bridge.examples_changed.emit({LearnTopic.PRIVMSG: masked})
    assert "PRIVMSG NickServ :IDENTIFY ****" in _texts(screen)
    assert screen.findChild(QPushButton, "learn_try_console") is None


def test_verification_ticks_from_real_traffic_and_persists(qtbot: QtBot, ctx: UiContext) -> None:
    screen = LearnScreen(ctx)
    qtbot.addWidget(screen)
    # Automatic JOIN (not from the console) is not enough; the one typed in the console is.
    ctx.bridge.panel_changed.emit((_entry(10, LearnTopic.JOIN, Direction.OUT, "JOIN #a", origin="autojoin"),))
    assert screen.verified_steps == frozenset()
    entries = (
        _entry(10, LearnTopic.JOIN, Direction.OUT, "JOIN #a", origin="autojoin"),
        _entry(11, LearnTopic.JOIN, Direction.OUT, "JOIN #prova", origin=CONSOLE),
        _entry(12, LearnTopic.PING_PONG, Direction.OUT, "PONG :srv", template="explain.pong.out"),
    )
    ctx.bridge.panel_changed.emit(entries)
    assert screen.verified_steps == frozenset({"JOIN", "PING_PONG"})
    _wait_saved(qtbot, ctx, lambda: ctx.services.settings.verified_steps == {"JOIN", "PING_PONG"})
    assert tr("verify_title", 2, len(STEPS)) in _texts(screen)


def test_verification_manual_toggle_and_reset(qtbot: QtBot, ctx: UiContext) -> None:
    screen = LearnScreen(ctx)
    qtbot.addWidget(screen)
    screen.set_path_open(True)
    check = screen.findChild(QCheckBox, "verify_NOTICE")
    assert check is not None and not check.isChecked()
    assert texts.verify_task(LearnTopic.NOTICE) in _texts(screen)
    qtbot.mouseClick(check, Qt.MouseButton.LeftButton)
    assert screen.verified_steps == {"NOTICE"}
    _wait_saved(qtbot, ctx, lambda: ctx.services.settings.verified_steps == {"NOTICE"})
    reset = [b for b in screen.findChildren(QPushButton) if b.text() == tr("verify_reset")]
    assert len(reset) == 1
    qtbot.mouseClick(reset[0], Qt.MouseButton.LeftButton)
    assert screen.verified_steps == frozenset()
    _wait_saved(qtbot, ctx, lambda: ctx.services.settings.verified_steps == frozenset())


def test_verified_steps_loaded_from_settings(qtbot: QtBot, ctx: UiContext) -> None:
    ctx.services.update_settings(verified_steps=frozenset({"CTCP", "DCC_SEND"}))
    screen = LearnScreen(ctx)
    qtbot.addWidget(screen)
    assert tr("verify_title", 2, len(STEPS)) in _texts(screen)


# --- SettingsScreen -----------------------------------------------------------------------------


def test_settings_hides_android_only_options(qtbot: QtBot, ctx: UiContext) -> None:
    screen = SettingsScreen(ctx)
    qtbot.addWidget(screen)
    shown = _texts(screen) + [c.text() for c in screen.findChildren(QCheckBox)]
    for key in ("settings_dynamic", "settings_wifi_only", "settings_pause_change", "settings_sync_wifi"):
        assert tr(key) not in shown
    assert tr("win_close_to_tray") in shown
    # M6: periodic packlist updating now also exists on Windows (previously hidden, D-046).
    assert tr("settings_sync_periodic") in shown
    assert tr("settings_auto_list") in shown
    assert screen.global_card.mode_global.isEnabled()
    assert screen.global_card.mode_local.isChecked()


def test_settings_toggle_and_stepper_save(qtbot: QtBot, ctx: UiContext) -> None:
    screen = SettingsScreen(ctx)
    qtbot.addWidget(screen)
    assert ctx.services.settings.invisible_mode
    qtbot.mouseClick(screen.invisible_check, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(screen.parallel.inc, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(screen.offer_timeout.dec, Qt.MouseButton.LeftButton)
    _wait_saved(qtbot, ctx, lambda: (not ctx.services.settings.invisible_mode
                                     and ctx.services.settings.max_parallel == 3
                                     and ctx.services.settings.offer_timeout_sec == 90))
    assert screen.parallel.value.text() == "3"
    # Limits: the minimum does not go lower and the button gets disabled.
    for _ in range(5):
        screen.parallel.dec.click()
    assert not screen.parallel.dec.isEnabled()
    _wait_saved(qtbot, ctx, lambda: ctx.services.settings.max_parallel == 1)


def test_settings_confirmation_required_for_risky_toggles(qtbot: QtBot, ctx: UiContext) -> None:
    screen = SettingsScreen(ctx)
    qtbot.addWidget(screen)
    asked: list[str] = []
    answer = [False]

    def confirm(heading: str, _body: str) -> bool:
        asked.append(heading)
        return answer[0]

    screen.confirm = confirm
    qtbot.mouseClick(screen.local_check, Qt.MouseButton.LeftButton)
    assert asked == [tr("settings_dcc_warning_title")]
    assert not screen.local_check.isChecked()
    assert not ctx.services.settings.allow_local_dcc_hosts
    answer[0] = True
    qtbot.mouseClick(screen.local_check, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(screen.turbo_check, Qt.MouseButton.LeftButton)
    assert asked[-1] == tr("settings_turbo_warning_title")
    _wait_saved(qtbot, ctx, lambda: ctx.services.settings.allow_local_dcc_hosts and ctx.services.settings.turbo_ack)
    # Turning off does not ask for confirmation.
    asked.clear()
    qtbot.mouseClick(screen.local_check, Qt.MouseButton.LeftButton)
    assert asked == []
    _wait_saved(qtbot, ctx, lambda: not ctx.services.settings.allow_local_dcc_hosts)


def test_parse_port_range() -> None:
    assert parse_port_range("49152", "49200") == (49152, 49200)
    assert parse_port_range("1024", "1024") == (1024, 1024)
    assert parse_port_range("1023", "2000") is None
    assert parse_port_range("3000", "2000") is None
    assert parse_port_range("", "2000") is None
    assert parse_port_range("2000", "70000") is None


def test_settings_port_range_validation_and_save(qtbot: QtBot, ctx: UiContext) -> None:
    screen = SettingsScreen(ctx)
    qtbot.addWidget(screen)
    assert not screen.port_save.isEnabled()  # unchanged
    screen.port_from.setText("60000")
    screen.port_to.setText("50000")
    assert screen.port_hint.text() == tr("settings_port_invalid")
    assert not screen.port_save.isEnabled()
    screen.port_to.setText("60010")
    assert screen.port_hint.text() == tr("settings_port_hint")
    assert screen.port_save.isEnabled()
    qtbot.mouseClick(screen.port_save, Qt.MouseButton.LeftButton)
    _wait_saved(qtbot, ctx, lambda: (ctx.services.settings.passive_port_min,
                                     ctx.services.settings.passive_port_max) == (60000, 60010))
    # Passive DCC off: the range is not shown.
    qtbot.mouseClick(screen.passive_check, Qt.MouseButton.LeftButton)
    assert screen.port_box.isHidden()


def test_settings_folder_choose_and_default(qtbot: QtBot, ctx: UiContext, tmp_path: Path) -> None:
    screen = SettingsScreen(ctx)
    qtbot.addWidget(screen)
    assert screen.folder_label.text() == tr("win_settings_folder_default")
    assert screen.folder_path.text() == str(Path.home() / "Downloads" / "VELA")
    assert screen.folder_default_button.isHidden()
    target = tmp_path / "dest"
    target.mkdir()
    screen.pick_folder = lambda _start: str(target)
    screen.choose_folder()
    _wait_saved(qtbot, ctx, lambda: ctx.services.settings.download_tree_uri == str(target))
    assert screen.folder_path.text() == str(target)
    assert not screen.folder_default_button.isHidden()
    screen.pick_folder = lambda _start: ""  # cancelled: no change
    screen.choose_folder()
    assert screen.settings.download_tree_uri == str(target)
    qtbot.mouseClick(screen.folder_default_button, Qt.MouseButton.LeftButton)
    _wait_saved(qtbot, ctx, lambda: ctx.services.settings.download_tree_uri == "")


def test_settings_nick_regenerate(qtbot: QtBot, ctx: UiContext) -> None:
    screen = SettingsScreen(ctx)
    qtbot.addWidget(screen)
    old = ctx.services.settings.global_nick
    assert screen.nick_label.text() == old
    screen.regenerate_nick()
    _wait_saved(qtbot, ctx, lambda: ctx.services.settings.global_nick != old)
    assert screen.nick_label.text() == ctx.services.settings.global_nick


def test_settings_theme_and_language_emit_signals(qtbot: QtBot, ctx: UiContext) -> None:
    screen = SettingsScreen(ctx)
    qtbot.addWidget(screen)
    with qtbot.waitSignal(ctx.nav.theme_changed, timeout=5000):
        qtbot.mouseClick(screen.theme_radios[ThemeMode.LIGHT], Qt.MouseButton.LeftButton)
    assert ctx.services.settings.theme is ThemeMode.LIGHT
    try:
        with qtbot.waitSignal(ctx.nav.retranslate, timeout=5000):
            qtbot.mouseClick(screen.language_radios[AppLanguage.ENGLISH], Qt.MouseButton.LeftButton)
        assert current_language() == "en"
        assert ctx.services.settings_repo.load().language is AppLanguage.ENGLISH
    finally:
        set_language("it")


def test_settings_close_to_tray_pref(qtbot: QtBot, ctx: UiContext) -> None:
    screen = SettingsScreen(ctx)
    qtbot.addWidget(screen)
    assert not screen.tray_check.isChecked()
    qtbot.mouseClick(screen.tray_check, Qt.MouseButton.LeftButton)
    assert ctx.close_to_tray()


def test_settings_reset_to_safe_defaults(qtbot: QtBot, ctx: UiContext) -> None:
    ctx.services.update_settings(turbo_ack=True, allow_local_dcc_hosts=True, max_parallel=5,
                                 verified_steps=frozenset({"JOIN"}))
    nick = ctx.services.settings.global_nick
    screen = SettingsScreen(ctx)
    qtbot.addWidget(screen)
    assert screen.turbo_check.isChecked()
    screen.confirm = lambda _h, _b: False
    screen.reset_defaults()
    assert ctx.services.settings.turbo_ack
    screen.confirm = lambda _h, _b: True
    with qtbot.waitSignal(ctx.nav.toast, timeout=5000) as blocker:
        screen.reset_defaults()
    assert blocker.args == [tr("settings_reset_done")]
    s = ctx.services.settings
    assert not s.turbo_ack and not s.allow_local_dcc_hosts and s.max_parallel == 2
    assert s.global_nick == nick and s.verified_steps == {"JOIN"} and s.search_mode is SearchMode.LOCAL_SOURCES
    assert not screen.turbo_check.isChecked()


def test_settings_info_and_console_link(qtbot: QtBot, ctx: UiContext) -> None:
    screen = SettingsScreen(ctx)
    qtbot.addWidget(screen)
    from vela import __version__

    labels = _texts(screen)
    assert tr("settings_info_version", __version__) in labels
    assert tr("settings_info_privacy") in labels
    qtbot.waitUntil(lambda: screen.sources_label.text() == tr("settings_info_sources"), timeout=5000)
    console = [b for b in screen.findChildren(QPushButton) if b.text() == tr("more_console")]
    assert len(console) == 1
    with qtbot.waitSignal(ctx.nav.go, timeout=2000) as blocker:
        qtbot.mouseClick(console[0], Qt.MouseButton.LeftButton)
    assert blocker.args == ["console"]
