"""More hub: Servers, Sources, Log and console, Learn, Settings (port of `MoreScreen` in `MainScreens.kt`)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from vela.i18n import tr
from vela.ui.context import UiContext
from vela.ui.widgets import ClickableCard, button, icon_label, label, scroll, title

# (route, title, description): same order and same texts as Android.
ITEMS: tuple[tuple[str, str, str], ...] = (
    ("servers", "more_servers", "more_servers_desc"),
    ("sources", "more_sources", "more_sources_desc"),
    ("directory", "directory_title", "more_directory_desc"),
    ("console", "more_console", "more_console_desc"),
    ("learn", "more_learn", "more_learn_desc"),
    ("settings", "more_settings", "more_settings_desc"),
)
GLYPHS = {
    "servers": "server", "sources": "folder", "directory": "globe", "console": "terminal", "learn": "learn",
    "settings": "settings",
}


def page_header(text: str, ctx: UiContext, back_to: str = "more") -> QHBoxLayout:
    """Header of the More pages: Back + title (like `BackTopBar` on Android)."""
    row = QHBoxLayout()
    row.setSpacing(8)
    back = button("", "icon", lambda: ctx.nav.go.emit(back_to), tooltip=tr("action_back"), icon="back")
    row.addWidget(back)
    row.addWidget(title(text), 1)
    return row


class MoreScreen(QWidget):
    def __init__(self, ctx: UiContext) -> None:
        super().__init__()
        self._ctx = ctx
        self.cards: dict[str, ClickableCard] = {}
        content = QWidget()
        box = QVBoxLayout(content)
        box.setContentsMargins(24, 20, 24, 20)
        box.setSpacing(10)
        box.addWidget(title(tr("nav_more")))
        box.addSpacing(6)
        for route, title_key, desc_key in ITEMS:
            card = ClickableCard()
            card.setAccessibleName(tr(title_key))
            card.setAccessibleDescription(tr(desc_key))
            row = QHBoxLayout()
            row.setSpacing(16)
            circle = QFrame()
            circle.setObjectName("glyphCircle")
            circle.setFixedSize(42, 42)
            inner = QVBoxLayout(circle)
            inner.setContentsMargins(0, 0, 0, 0)
            inner.addWidget(icon_label(GLYPHS[route], "onPrimaryContainer", 22), 0, Qt.AlignmentFlag.AlignCenter)
            row.addWidget(circle)
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addWidget(label(tr(title_key), "strong"))
            text.addWidget(label(tr(desc_key), "secondary"))
            row.addLayout(text, 1)
            row.addWidget(icon_label("chevron", "onSurfaceVariant", 18))
            card.box.addLayout(row)
            card.clicked.connect(lambda r=route: ctx.nav.go.emit(r))
            self.cards[route] = card
            box.addWidget(card)
        box.addStretch(1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll(content))
