"""Common interface components (styled from the tokens, `vela.ui.theme`)."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from vela.core_irc.explainer import human_size
from vela.i18n import tr
from vela.ui import theme
from vela.ui.icons import glyph


def label(text: str = "", role: str | None = None, wrap: bool = True, selectable: bool = False) -> QLabel:
    w = QLabel(text)
    w.setWordWrap(wrap)
    if role:
        w.setProperty("role", role)
    if selectable:
        w.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return w


def title(text: str) -> QLabel:
    w = QLabel(text)
    w.setObjectName("title")
    w.setWordWrap(True)
    return w


def button(text: str, kind: str | None = None, on_click: Callable[[], None] | None = None,
           tooltip: str | None = None, icon: str | None = None) -> QPushButton:
    """Button styled by `kind` (primary/danger/text/icon/chip/nav) with an optional glyph."""
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if icon is not None:
        set_icon(b, icon, kind)
    if not text and tooltip:
        b.setAccessibleName(tooltip)
    if on_click is not None:
        b.clicked.connect(lambda _checked=False: on_click())
    if tooltip:
        b.setToolTip(tooltip)
        b.setAccessibleDescription(tooltip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


_ICON_ROLE = {"primary": "onPrimary", "danger": "error", "icon": "onSurfaceVariant", "nav": "onSurfaceVariant",
              "chip": "onSurfaceVariant"}


def set_icon(b: QPushButton, name: str, kind: str | None = None, size: int = 18) -> None:
    """Applies the glyph in the color of the button kind (selected state for nav/chip)."""
    color = theme.color(_ICON_ROLE.get(kind or "", "primary"))
    checked = theme.color("onSecondaryContainer") if kind in ("nav", "chip") else None
    b.setIcon(glyph(name, color, size, checked))
    b.setIconSize(QSize(size, size))


def section(text: str) -> QLabel:
    """Small-caps section header in primary."""
    return label(text.upper(), "section", wrap=False)


def state_chip(text: str, state: str) -> QLabel:
    """Status chip: `state` among active/queued/done/error/paused (color + text)."""
    w = QLabel(text)
    w.setProperty("state", state)
    return w


def badge(text: str) -> QLabel:
    w = QLabel(text)
    w.setProperty("role", "badge")
    return w


def icon_label(name: str, role: str = "primary", size: int = 20) -> QLabel:
    """Static glyph (decorative: the meaning stays in the adjacent text)."""
    w = QLabel()
    w.setPixmap(glyph(name, theme.color(role), size).pixmap(size, size))
    w.setFixedSize(size, size)
    return w


class StatTile(QFrame):
    """Numeric tile (active, queued, speed): large value + label."""

    def __init__(self, caption: str, value: str = "", icon: str | None = None, role: str = "primary") -> None:
        super().__init__()
        self.setObjectName("tile")
        box = QHBoxLayout(self)
        box.setContentsMargins(14, 10, 16, 10)
        box.setSpacing(10)
        if icon is not None:
            box.addWidget(icon_label(icon, role, 22), 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.value = label(value, "stat", wrap=False)
        col.addWidget(self.value)
        col.addWidget(label(caption, "caption", wrap=False))
        box.addLayout(col)
        box.addStretch(1)

    def set_value(self, text: str) -> None:
        self.value.setText(text)


class Card(QFrame):
    """Box with rounded border; `layout()` is a QVBoxLayout."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(18, 14, 18, 14)
        self.box.setSpacing(8)


class ClickableCard(Card):
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            return
        super().keyPressEvent(event)


class EmptyState(QWidget):
    """Empty state with title, text and optional action (never a blank screen)."""

    def __init__(self, title_text: str, body: str, action: QPushButton | None = None,
                 icon: str = "info") -> None:
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 40, 24, 40)
        box.setSpacing(12)
        box.addStretch(1)
        circle = QFrame()
        circle.setObjectName("iconCircle")
        circle.setFixedSize(72, 72)
        inner = QVBoxLayout(circle)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(icon_label(icon, "onPrimaryContainer", 36), 0, Qt.AlignmentFlag.AlignCenter)
        crow = QHBoxLayout()
        crow.addStretch(1)
        crow.addWidget(circle)
        crow.addStretch(1)
        box.addLayout(crow)
        t = title(title_text)
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b = label(body, "secondary")
        b.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(t)
        box.addWidget(b)
        if action is not None:
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(action)
            row.addStretch(1)
            box.addLayout(row)
        box.addStretch(2)


def scroll(content: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(content)
    return area


def clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            break
        w = item.widget()
        if w is not None:
            w.deleteLater()
        else:
            sub = item.layout()
            if sub is not None:
                clear_layout(sub)


def hrow(*widgets: QWidget, stretch_last: bool = False, spacing: int = 8) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(spacing)
    for w in widgets:
        row.addWidget(w)
    if not stretch_last:
        row.addStretch(1)
    return row


def expanding(w: QWidget) -> QWidget:
    w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    return w


def size_text(n: int | None) -> str:
    return human_size(n) if n is not None else tr("meta_unknown")


def ago_text(then_ms: int, now_ms: int) -> str:
    minutes = max(0, now_ms - then_ms) // 60_000
    if minutes < 1:
        return tr("ago_now")
    if minutes < 60:
        return tr("ago_minutes", minutes)
    if minutes < 24 * 60:
        return tr("ago_hours", minutes // 60)
    return tr("ago_days", minutes // (24 * 60))


def duration_text(seconds: int) -> str:
    if seconds < 60:
        return tr("unit_seconds", seconds)
    m, s = divmod(seconds, 60)
    if m < 60:
        return f"{m}:{s:02d}"
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}"
