"""Search status visible at all times (D-052): spinner, per-provider states, elapsed time, actionable
errors, Stop / Retry, screen-reader announcements and the separate xdcc.eu consent. Search states are
simulated with fake providers (slow, error, partial, cancelled); nothing reaches the network."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QCheckBox, QMessageBox, QPushButton
from pytestqt.qtbot import QtBot

from vela.data.settings import CONSENT_VERSION, SearchMode
from vela.services.live import LiveCancelled, LiveResult
from vela.services.search import LiveStatus, ProviderState, SearchUi
from vela.ui import live_status
from vela.ui.context import UiContext
from vela.ui.live_status import SearchStatusBar, error_text, provider_text
from vela.ui.screens.global_search import ask_xdcceu_consent
from vela.ui.screens.global_settings import GlobalSearchCard
from vela.ui.screens.search import SearchScreen
from vela.ui.widgets import Card

SHOTS = os.environ.get("VELA_STATE_SHOTS")
"""Folder for the screenshots of the states (milestone report); unset in normal runs."""


class FakeProvider:
    def __init__(self, key: str, label: str, delay: float, result: LiveResult, timeout_s: float = 20.0) -> None:
        self.key, self.label, self.timeout_s = key, label, timeout_s
        self.delay, self.result = delay, result
        self.cancelled = False

    def search(self, query: str, cancel: threading.Event) -> LiveResult:
        if cancel.wait(self.delay):
            self.cancelled = True
            raise LiveCancelled
        return self.result


def _global(ctx: UiContext, providers: list[FakeProvider]) -> None:
    s = ctx.services
    s.update_settings(search_mode=SearchMode.GLOBAL_INDEX, global_consent_at=1,
                      global_consent_version=CONSENT_VERSION)  # fmt: skip
    s.search._providers = lambda: providers
    ctx.runtime.submit(s.apply_scope()).result(10)


def _shot(widget: object, name: str) -> None:
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        widget.grab().save(str(Path(SHOTS) / f"{name}.png"))  # type: ignore[attr-defined]


def test_texts_never_show_raw_codes() -> None:
    p = ProviderState("xdcceu", "xdcc.eu", LiveStatus.ERROR, error="IDX-RATE", retry_after_s=30, timeout_s=20)
    assert "IDX" not in error_text(p) and "30" in error_text(p) and "xdcc.eu" in error_text(p)
    t = ProviderState("pw", "PW Search Engine", LiveStatus.ERROR, error="IDX-TIMEOUT", timeout_s=20)
    assert "20" in error_text(t) and "IDX" not in error_text(t)
    assert "IDX" not in error_text(ProviderState("pw", "PW", LiveStatus.ERROR, error="IDX-SOMETHING-NEW"))
    assert provider_text(ProviderState("pw", "PW", LiveStatus.DONE, hits=12)) == "PW: 12 ricevuti"
    assert provider_text(ProviderState("pw", "PW", LiveStatus.RUNNING)) == "PW: ricerca in corso…"


def test_status_bar_states_and_announcements(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str] = []
    monkeypatch.setattr(live_status, "announce", lambda _w, text: said.append(text))
    bar = SearchStatusBar(lambda: None, lambda: None, lambda: None)
    qtbot.addWidget(bar)
    bar.show()
    pw = ProviderState("pw", "PW", LiveStatus.RUNNING, timeout_s=20)
    xe = ProviderState("xdcceu", "xdcc.eu", LiveStatus.WAITING, timeout_s=20)
    bar.update_ui(SearchUi(loading=False, queried=True, providers=(pw, xe), live_started=time.monotonic()), True)
    assert bar.spinner.running and bar.stop_button.isVisibleTo(bar) and not bar.retry_button.isVisibleTo(bar)
    assert said == ["Ricerca avviata"]
    # More than 10 s: elapsed time and declared limit.
    bar.update_ui(SearchUi(queried=True, providers=(pw, xe), live_started=time.monotonic() - 12), True)
    assert bar.elapsed.isVisibleTo(bar) and "12 s" in bar.elapsed.text() and "20 s" in bar.elapsed.text()
    # Partial: one provider answered, the other failed -> non-blocking warning, Retry, no spinner.
    done = ProviderState("pw", "PW", LiveStatus.DONE, hits=12)
    failed = ProviderState("xdcceu", "xdcc.eu", LiveStatus.ERROR, error="IDX-NET")
    bar.update_ui(SearchUi(total=12, queried=True, providers=(done, failed)), True)
    assert not bar.spinner.running and not bar.stop_button.isVisibleTo(bar) and bar.retry_button.isVisibleTo(bar)
    assert "PW: 12 ricevuti" in bar.providers.text() and "xdcc.eu: non disponibile" in bar.providers.text()
    assert "connessione" in bar.errors.text() and "Alcuni servizi" in bar.errors.text()
    assert said == ["Ricerca avviata", "Ricerca terminata: 12 risultati"]
    # Refused: the settings action appears (switch the provider off).
    refused = ProviderState("xdcceu", "xdcc.eu", LiveStatus.ERROR, error="IDX-AUTH")
    bar.update_ui(SearchUi(queried=True, providers=(refused,)), True)
    assert bar.settings_button.isVisibleTo(bar) and "Nessun servizio" in bar.errors.text()


def test_reduced_motion_keeps_a_static_indicator(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live_status, "animations_enabled", lambda: False)
    s = live_status.Spinner(20)
    qtbot.addWidget(s)
    s.start()
    assert s.running and not s._timer.isActive()  # visible, not animated
    assert s.accessibleName() == "Ricerca in corso"


def test_search_screen_progressive_partial_and_cancel(ctx: UiContext, qtbot: QtBot,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    said: list[str] = []
    monkeypatch.setattr(live_status, "announce", lambda _w, text: said.append(text))
    fast = FakeProvider("pw", "PW Search Engine", 0.3, LiveResult(0))
    slow = FakeProvider("xdcceu", "xdcc.eu", 30.0, LiveResult(0))
    _global(ctx, [fast, slow])
    screen = SearchScreen(ctx)
    qtbot.addWidget(screen)
    screen.resize(900, 900)
    screen.show()
    states: list[SearchUi] = []
    ctx.bridge.search_changed.connect(states.append)
    screen.field.setText("design pattern")
    qtbot.waitUntil(lambda: screen.field_spinner.running, timeout=3000)
    # Immediate feedback, checked by order rather than wall-clock time (a timing bound failed only when a
    # parallel Gradle build loaded the PC): the first state after typing is "loading" with no search
    # started yet, i.e. the spinner never waits for the typing pause, the index or a provider.
    first = states[0]
    assert first.loading and not first.providers and not first.hits
    qtbot.waitUntil(lambda: "in attesa" in screen.live.providers.text(), timeout=3000)
    _shot(screen, "1_waiting")
    qtbot.waitUntil(lambda: "PW Search Engine: 0 ricevuti" in screen.live.providers.text()
                    and "xdcc.eu: ricerca in corso" in screen.live.providers.text(), timeout=5000)  # fmt: skip
    assert screen.live.stop_button.isVisibleTo(screen)
    _shot(screen, "2_partial_running")
    qtbot.mouseClick(screen.live.stop_button, _left())
    qtbot.waitUntil(lambda: "xdcc.eu: interrotta" in screen.live.providers.text(), timeout=2000)
    qtbot.waitUntil(lambda: slow.cancelled, timeout=2000)  # the request really stopped
    assert not screen.live.spinner.running  # one indicator per screen: the field's
    assert not screen.field_spinner.running and screen.live.retry_button.isVisibleTo(screen)
    assert said[0] == "Ricerca avviata" and said[-1] == "Ricerca interrotta"
    _shot(screen, "3_cancelled")


def test_search_screen_error_state(ctx: UiContext, qtbot: QtBot) -> None:
    _global(ctx, [FakeProvider("pw", "PW Search Engine", 0.1, LiveResult(0)),
                  FakeProvider("xdcceu", "xdcc.eu", 0.1, LiveResult(0, "IDX-RATE", 45))])  # fmt: skip
    screen = SearchScreen(ctx)
    qtbot.addWidget(screen)
    screen.resize(900, 900)
    screen.show()
    screen.field.setText("design pattern")
    qtbot.waitUntil(lambda: "attendere" in screen.live.errors.text(), timeout=5000)
    assert "45 s" in screen.live.errors.text() and "non ritenta" in screen.live.errors.text()
    _shot(screen, "4_rate_limited")


def _left() -> object:
    from PySide6.QtCore import Qt

    return Qt.MouseButton.LeftButton


def test_xdcceu_consent_requires_the_declaration(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, bool] = {}

    def fake_exec(box: QMessageBox) -> int:
        accept = next(b for b in box.findChildren(QPushButton) if b.text() == "Attiva")
        check = box.findChild(QCheckBox)
        assert check is not None
        seen["disabled_before"] = not accept.isEnabled()
        check.setChecked(True)
        seen["enabled_after"] = accept.isEnabled()
        accept.click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    assert ask_xdcceu_consent(None) is True  # type: ignore[arg-type]
    assert seen == {"disabled_before": True, "enabled_after": True}


def test_xdcceu_switch_stays_off_without_consent(ctx: UiContext, qtbot: QtBot,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from vela.ui.screens import global_settings

    frame = Card()
    qtbot.addWidget(frame)
    card = GlobalSearchCard(ctx, frame)
    frame.box.addWidget(card)
    assert not card.xdcceu_live.isChecked()  # off by default
    monkeypatch.setattr(global_settings, "ask_xdcceu_consent", lambda _p: False)
    card.xdcceu_live.click()
    qtbot.waitUntil(lambda: not card.xdcceu_live.isChecked(), timeout=2000)
    assert not ctx.services.settings.xdcceu_enabled
    monkeypatch.setattr(global_settings, "ask_xdcceu_consent", lambda _p: True)
    card.xdcceu_live.click()
    qtbot.waitUntil(lambda: ctx.services.settings.xdcceu_enabled, timeout=2000)
    assert ctx.services.settings.xdcceu_consent_at > 0
    assert [p.key for p in ctx.services.live_providers()] == ["pw", "xdcceu"]


def test_empty_state_explains_scope_and_offers_actions(ctx: UiContext, qtbot: QtBot,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    """Reproduces a real report (2026-12-17, Android): scope "Global" on a network with no packs,
    xdcc.eu off, 0 results without explanation. Now the screen says why and offers the fixes."""
    import json

    from vela.data.directory import FeedNetwork
    from vela.data.settings import SearchScopeSetting
    from vela.services import xdcceu_search as xe
    from vela.services.global_sync import HttpResult
    from vela.ui.screens import global_search

    fixtures = Path(__file__).resolve().parents[3] / "fixtures"
    body = json.loads((fixtures / "xdcceu_search.json").read_text(encoding="utf-8"))["ok"]["body"].encode()
    s = ctx.services
    seed = xe.XdccEuSearch(s.index, s.directory, lambda *_a: HttpResult(200, {}, body, True))
    assert seed.search("design pattern").hits == 10
    ids = s.directory.apply_feed([FeedNetwork("EmptyNet", "irc.empty.example", 6667, False, ())], full=False)
    s.update_settings(search_mode=SearchMode.GLOBAL_INDEX, global_consent_at=1, global_consent_version=CONSENT_VERSION,
                      search_scope=SearchScopeSetting.GLOBAL_CHANNELS, scope_network_id=ids["emptynet"])  # fmt: skip
    s.search._providers = lambda: []
    ctx.runtime.submit(s.apply_scope()).result(10)
    screen = SearchScreen(ctx)
    qtbot.addWidget(screen)
    screen.resize(900, 1000)
    screen.show()
    screen.field.setText("design pattern")
    help_ = screen.no_results
    qtbot.waitUntil(lambda: help_.scope_button.isVisibleTo(screen), timeout=5000)
    assert "3 nelle altre reti" in help_.scope_text.text()  # Rizon x2 + NetSample match both words
    assert help_.xdcceu_button.isVisibleTo(screen)  # xdcc.eu is off: offered where the need appears
    _shot(screen, "5_empty_scope_explained")
    qtbot.mouseClick(help_.scope_button, _left())
    qtbot.waitUntil(lambda: s.search.ui.value.total == 3, timeout=5000)
    assert s.settings.search_scope is SearchScopeSetting.GLOBALNET
    qtbot.waitUntil(lambda: not help_.isVisibleTo(screen), timeout=3000)
    monkeypatch.setattr(global_search, "ask_xdcceu_consent", lambda _p: True)
    help_.enable_xdcceu()
    qtbot.waitUntil(lambda: s.settings.xdcceu_enabled, timeout=3000)
