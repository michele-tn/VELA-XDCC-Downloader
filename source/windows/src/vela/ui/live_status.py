"""Search status visible at all times (D-052; Nielsen heuristic 1, Material 3 progress indicators).

``Spinner`` is the indeterminate circular indicator (an arc that rotates; static when the user turned
off Windows animations). ``SearchStatusBar`` shows, under the search field, what every live provider
is doing, the elapsed time after 10 s with the declared limit, actionable errors and the Stop / Retry
actions; it announces start, end and cancellation to screen readers (one message each, no chatter).
"""

from __future__ import annotations

import ctypes
import sys
import time
from collections.abc import Callable

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent, QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from vela.i18n import plural, tr
from vela.services.search import LiveStatus, ProviderState, SearchUi
from vela.ui import theme
from vela.ui.widgets import button, label

SLOW_AFTER_S = 10
"""After this many seconds the bar shows the elapsed time and the provider limit."""
_SPI_GETCLIENTAREAANIMATION = 0x1042
"""SystemParametersInfoW action: BOOL, TRUE if animations are enabled (learn.microsoft.com, checked 2026-12-17)."""

_ERROR_KEYS = {
    "IDX-NET": "search_live_err_net",
    "IDX-AUTH": "search_live_err_auth",
    "IDX-RATE": "search_live_err_rate",
    "IDX-FORMAT": "search_live_err_format",
    "IDX-TIMEOUT": "search_live_err_timeout",
}


def animations_enabled() -> bool:
    """Windows "Show animations" setting; ``True`` elsewhere or if it cannot be read."""
    if sys.platform != "win32":
        return True
    value = ctypes.c_int(1)
    ok = ctypes.windll.user32.SystemParametersInfoW(_SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(value), 0)
    return bool(value.value) if ok else True


def announce(widget: QWidget, text: str) -> None:
    """Polite announcement for screen readers (``QAccessibleAnnouncementEvent``, Qt 6.8+).

    Qt sends it only when an assistive technology is active; the same text is always visible on screen.
    """
    QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(widget, text))


def provider_text(p: ProviderState) -> str:
    """Status of one provider in words (never colour alone)."""
    if p.status is LiveStatus.DONE:
        state = plural("live_state_hits", p.hits, p.hits)
    else:
        state = tr(f"live_state_{p.status.value}")
    return tr("live_provider_state", p.label, state)


def error_text(p: ProviderState) -> str:
    """User-language message with probable cause and action; never a raw code."""
    key = _ERROR_KEYS.get(p.error or "", "search_live_err_sync")
    if p.error == "IDX-RATE":
        return tr(key, p.label, max(1, p.retry_after_s))
    if p.error == "IDX-TIMEOUT":
        return tr(key, p.label, int(p.timeout_s))
    return tr(key, p.label)


class Spinner(QWidget):
    """Indeterminate circular indicator: a 270° arc rotating every ~1.1 s (static if animations are off)."""

    def __init__(self, size: int = 20, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._size = size
        self._angle = 0
        self._animate = animations_enabled()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.setFixedSize(size, size)
        self.setAccessibleName(tr("search_spinner_cd"))
        self.hide()

    def sizeHint(self) -> QSize:
        return QSize(self._size, self._size)

    @property
    def running(self) -> bool:
        return not self.isHidden()

    def start(self) -> None:
        self.show()
        if self._animate and not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        self._angle = (self._angle + 5) % 360
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = max(2.0, self._size / 9)
        pen = QPen(QColor(theme.color("primary")), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        r = QRectF(width, width, self._size - 2 * width, self._size - 2 * width)
        p.drawArc(r, -self._angle * 16, 270 * 16)  # Qt angles: 1/16 of a degree, counter-clockwise
        p.end()


class SearchStatusBar(QWidget):
    """Live status under the search field: spinner, providers, elapsed time, errors, Stop / Retry."""

    def __init__(self, on_stop: Callable[[], None], on_retry: Callable[[], None],
                 on_settings: Callable[[], None], spinner: bool = True) -> None:  # fmt: skip
        """``spinner=False`` where the screen already shows one next to the search field."""
        super().__init__()
        self._ui = SearchUi()
        self._was_running = False
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.spinner = Spinner(18)
        self._own_spinner = spinner
        if spinner:
            row.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            self.spinner.setParent(self)
        self.providers = label("", "secondary")
        self.providers.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row.addWidget(self.providers, 1)
        self.stop_button = button(tr("search_live_stop"), "text", on_stop, icon="close",
                                  tooltip=tr("search_live_stop_cd"))  # fmt: skip
        self.stop_button.setAccessibleName(tr("search_live_stop_cd"))
        row.addWidget(self.stop_button)
        self.retry_button = button(tr("action_retry"), "text", on_retry, icon="refresh")
        row.addWidget(self.retry_button)
        self.settings_button = button(tr("search_live_settings"), "text", on_settings, icon="settings")
        row.addWidget(self.settings_button)
        box.addLayout(row)
        self.elapsed = label("", "secondary")
        box.addWidget(self.elapsed)
        self.errors: QLabel = label("", "warning")
        box.addWidget(self.errors)
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._render_elapsed)
        self.hide()

    def update_ui(self, ui: SearchUi, visible: bool) -> None:
        """New search state; ``visible`` is False outside the global mode or without a query."""
        self._ui = ui
        self.setVisible(visible and (ui.loading or bool(ui.providers)))
        busy = ui.loading or ui.live_running
        if busy and self._own_spinner:
            self.spinner.start()
        else:
            self.spinner.stop()
        self.providers.setText(" · ".join(provider_text(p) for p in ui.providers))
        self.providers.setVisible(bool(ui.providers))
        self.stop_button.setVisible(ui.live_running)
        failed = [p for p in ui.providers if p.status is LiveStatus.ERROR]
        stopped = any(p.status is LiveStatus.CANCELLED for p in ui.providers)
        self.retry_button.setVisible(not ui.live_running and (bool(failed) or stopped))
        self.settings_button.setVisible(not ui.live_running and any(p.error == "IDX-AUTH" for p in failed))
        lines = [error_text(p) for p in failed]
        if failed and not ui.live_running:
            ok = any(p.status is LiveStatus.DONE for p in ui.providers)
            lines.append(tr("search_live_partial") if ok else tr("search_live_all_failed"))
        self.errors.setText("\n".join(lines))
        self.errors.setVisible(bool(lines))
        if ui.live_running:
            if not self._clock.isActive():
                self._clock.start()
        else:
            self._clock.stop()
        self._render_elapsed()
        self._announce(ui, visible)

    def _render_elapsed(self) -> None:
        ui = self._ui
        seconds = int(time.monotonic() - ui.live_started) if ui.live_started else 0
        slow = ui.live_running and seconds >= SLOW_AFTER_S
        if slow:
            limit = int(max((p.timeout_s for p in ui.providers if p.active), default=0))
            self.elapsed.setText(tr("search_live_elapsed", seconds, limit))
        self.elapsed.setVisible(slow)

    def _announce(self, ui: SearchUi, visible: bool) -> None:
        running = visible and ui.live_running
        if running and not self._was_running:
            announce(self, tr("search_announce_started"))
        elif self._was_running and not running:
            if any(p.status is LiveStatus.CANCELLED for p in ui.providers):
                announce(self, tr("search_announce_cancelled"))
            else:
                announce(self, plural("search_announce_done", ui.total, ui.total))
        self._was_running = running


__all__ = ["SLOW_AFTER_S", "SearchStatusBar", "Spinner", "animations_enabled", "announce", "error_text",
           "provider_text"]  # fmt: skip
