"""Qt theme from the tokens shared with Android (`design_tokens.json` -> `tokens.qss`, D-004).

`tokens.qss` contains only the variables (`/* @dark.primary: #00E5FF */`): they
are read here and substituted into a single stylesheet, so the colors are
identical on both platforms. Slightly more compact desktop density,
visible hover/focus states, targets still >= 32 px (desktop with mouse).
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from vela.ui.icons import glyph_pixmap

_TOKENS = Path(__file__).resolve().parent / "tokens.qss"
_VAR = re.compile(r"/\*\s*@(dark|light)\.(\w+):\s*(#[0-9A-Fa-f]{6})\s*\*/")


def load_tokens(path: Path = _TOKENS) -> dict[str, dict[str, str]]:
    """Tokens per scheme ("dark"/"light") -> name -> hex color."""
    out: dict[str, dict[str, str]] = {"dark": {}, "light": {}}
    for scheme, name, value in _VAR.findall(path.read_text(encoding="utf-8")):
        out[scheme][name] = value.upper()
    return out


_TEMPLATE = """
QWidget {
  background: @background; color: @onBackground;
  font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif; font-size: 10pt;
}
QMainWindow::separator { background: @outlineVariant; width: 1px; height: 1px; }
QToolTip {
  background: @inverseSurface; color: @inverseOnSurface; border: none; padding: 6px 8px; border-radius: 6px;
}

/* Tonal surfaces (same roles as Material 3 on Android). */
QFrame#rail { background: @surfaceContainerLow; border-right: 1px solid @outlineVariant; }
QFrame#card { background: @surfaceContainer; border: 1px solid @outlineVariant; border-radius: 16px; }
QFrame#card:hover { border-color: @outline; background: @surfaceContainerHigh; }
QFrame#card[selected="true"] { border: 2px solid @primary; }
QFrame#tile { background: @surfaceContainerHigh; border-radius: 14px; }
QFrame#hero {
  border: none; border-radius: 20px;
  background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 @primary, stop:1 @secondary);
}
/* inverseOnSurface: >=5.6:1 along the whole gradient (D-046); onPrimary drops to 4.18 in dark. */
QFrame#hero QLabel { color: @inverseOnSurface; }
QFrame#iconCircle { background: @primaryContainer; border-radius: 36px; }
QFrame#glyphCircle { background: @primaryContainer; border-radius: 21px; }

/* Typography: Material scale adapted to the desktop. */
QLabel { background: transparent; }
QLabel#brand { font-family: "Segoe UI Variable Display", "Segoe UI"; font-size: 17pt; font-weight: 700; }
QLabel#title { font-family: "Segoe UI Variable Display", "Segoe UI"; font-size: 18pt; font-weight: 600; }
QLabel[role="headline"] { font-family: "Segoe UI Variable Display", "Segoe UI"; font-size: 22pt; font-weight: 700; }
QLabel[role="section"] { color: @primary; font-size: 9pt; font-weight: 700; letter-spacing: 1px; }
QLabel[role="strong"] { font-size: 11pt; font-weight: 600; }
QLabel[role="stat"] { font-family: "Segoe UI Variable Display", "Segoe UI"; font-size: 16pt; font-weight: 700; }
QLabel#subtitle, QLabel[role="secondary"] { color: @onSurfaceVariant; }
QLabel[role="caption"] { color: @onSurfaceVariant; font-size: 9pt; }
QLabel[role="error"] { color: @error; }
QLabel[role="warning"] { color: @warning; }
QLabel[role="ok"] { color: @tertiary; }
QLabel[role="mono"] { font-family: "Cascadia Mono", "Consolas", monospace; }

/* Status chip: color + text + icon, never color alone. */
QLabel[state] { border-radius: 8px; padding: 2px 8px; font-size: 9pt; font-weight: 600; }
/* Solid pairs as on Android (D-046): colored text on a hovered card dropped to 4.32:1 in light. */
QLabel[state="active"] { background: @primary; color: @onPrimary; }
QLabel[state="queued"] { background: @warning; color: @onWarning; }
QLabel[state="done"] { background: @tertiary; color: @onTertiary; }
QLabel[state="error"] { background: @error; color: @onError; }
QLabel[state="paused"] { color: @onSurfaceVariant; border: 1px solid @outline; }
QLabel[role="tag"], QLabel[role="tagWarn"] {
  background: @surfaceContainerHighest; color: @onSurfaceVariant; border-radius: 8px;
  padding: 1px 8px; font-size: 8.5pt; font-weight: 600;
}
QLabel[role="tagWarn"] { color: @warning; }
QFrame#hero QLabel[role="heroPill"] {
  background: @surfaceContainerLowest; color: @onSurface;
  border: 1px solid @surfaceContainerLowest; border-radius: 12px;
  padding: 3px 12px; font-weight: 600;
}
QLabel[role="badge"] {
  background: @secondaryContainer; color: @onSecondaryContainer; border-radius: 8px;
  padding: 1px 7px; font-size: 8.5pt; font-weight: 600;
}

/* Buttons: solid primary, outline secondary, text, chip, navigation. */
QPushButton {
  background: transparent; color: @primary; border: 1px solid @outline;
  border-radius: 17px; padding: 6px 16px; min-height: 22px; font-weight: 600;
}
QPushButton:hover { background: @surfaceContainerHigh; border-color: @primary; }
QPushButton:pressed { background: @surfaceContainerHighest; }
QPushButton:focus { border: 2px solid @primary; }
QPushButton:disabled { color: @outline; border-color: @outlineVariant; background: transparent; }
QPushButton[kind="primary"] { background: @primary; color: @onPrimary; border: none; padding: 8px 20px; }
QPushButton[kind="primary"]:hover { background: @inversePrimary; color: @onBackground; }
QPushButton[kind="primary"]:focus { border: 2px solid @onBackground; }
QPushButton[kind="primary"]:disabled { background: @surfaceContainerHighest; color: @outline; }
QPushButton[kind="danger"] { color: @error; border-color: @error; }
QPushButton[kind="danger"]:hover { background: @errorContainer; color: @onErrorContainer; }
QPushButton[kind="text"] { background: transparent; border: none; color: @primary; padding: 6px 10px; }
QPushButton[kind="text"]:hover { background: @surfaceContainerHigh; }
QPushButton[kind="icon"] {
  background: transparent; border: none; border-radius: 17px; padding: 6px; min-width: 22px; color: @onSurfaceVariant;
}
QPushButton[kind="icon"]:hover { background: @surfaceContainerHighest; }
QPushButton[kind="chip"] {
  border-radius: 8px; padding: 4px 12px; color: @onSurfaceVariant; font-weight: 500; border-color: @outline;
}
QPushButton[kind="chip"]:checked {
  background: @secondaryContainer; color: @onSecondaryContainer; border-color: @secondaryContainer;
}
QPushButton[kind="nav"] {
  background: transparent; border: none; border-radius: 18px; text-align: left;
  padding: 9px 14px; color: @onSurfaceVariant; font-weight: 500;
}
QPushButton[kind="nav"]:hover { background: @surfaceContainerHigh; color: @onSurface; }
QPushButton[kind="nav"]:checked { background: @secondaryContainer; color: @onSecondaryContainer; font-weight: 700; }

/* Fields. */
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
  background: @surfaceContainerLow; color: @onSurface; border: 1px solid @outline; border-radius: 12px;
  padding: 6px 10px; selection-background-color: @primaryContainer; selection-color: @onPrimaryContainer;
}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover { border-color: @onSurfaceVariant; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus { border: 2px solid @primary; }
QLineEdit[search="true"] { border-radius: 20px; padding: 10px 16px; font-size: 12pt; min-height: 26px; }
QLineEdit[invalid="true"], QLineEdit[error="true"] { border: 2px solid @error; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView {
  background: @surfaceContainerHigh; color: @onSurface; border: 1px solid @outline;
  selection-background-color: @primaryContainer; selection-color: @onPrimaryContainer; outline: none;
}
QCheckBox, QRadioButton { spacing: 10px; background: transparent; min-height: 24px; }
QCheckBox::indicator, QRadioButton::indicator {
  width: 16px; height: 16px; border: 2px solid @onSurfaceVariant; background: transparent;
}
QCheckBox::indicator { border-radius: 5px; }
QRadioButton::indicator { border-radius: 10px; }
QCheckBox::indicator:hover, QRadioButton::indicator:hover { border-color: @primary; }
QCheckBox::indicator:checked { background: @primary; border-color: @primary; image: url(@checkImage); }
QRadioButton::indicator:checked {
  border-color: @primary;
  background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
    stop:0 @primary, stop:0.5 @primary, stop:0.58 transparent, stop:1 transparent);
}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled { border-color: @outlineVariant; }
QCheckBox:disabled, QRadioButton:disabled { color: @outline; }

/* Lists and tables. */
QListWidget, QTreeWidget, QTableWidget, QListView {
  background: @surfaceContainerLow; color: @onSurface; border: 1px solid @outlineVariant; border-radius: 12px;
  alternate-background-color: @surfaceContainer; outline: none;
}
QListWidget::item { padding: 4px 6px; border-radius: 6px; }
QListWidget::item:hover { background: @surfaceContainerHigh; }
QListWidget::item:selected, QTreeWidget::item:selected, QTableWidget::item:selected {
  background: @primaryContainer; color: @onPrimaryContainer;
}
QHeaderView::section { background: @surfaceContainerHigh; color: @onSurfaceVariant; border: none; padding: 6px; }

/* Progress: gradient only while active, status color otherwise. */
QProgressBar {
  background: @surfaceContainerHighest; border: none; border-radius: 4px; max-height: 8px; min-height: 8px;
}
QProgressBar::chunk {
  border-radius: 4px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @primary, stop:1 @secondary);
}
QProgressBar[state="done"]::chunk { background: @tertiary; }
QProgressBar[state="error"]::chunk { background: @error; }
QProgressBar[state="paused"]::chunk, QProgressBar[state="queued"]::chunk { background: @outline; }

QTabWidget::pane { border: 1px solid @outlineVariant; border-radius: 12px; }
QTabBar::tab { background: transparent; color: @onSurfaceVariant; padding: 8px 14px; font-weight: 600; }
QTabBar::tab:selected { color: @primary; border-bottom: 3px solid @primary; }
QTabBar::tab:hover { color: @onSurface; }

QDockWidget { titlebar-close-icon: none; font-weight: 600; }
QDockWidget::title { background: @surfaceContainerLow; padding: 8px 10px; }
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QStatusBar { background: @surfaceContainerLow; color: @onSurfaceVariant; border-top: 1px solid @outlineVariant; }
QStatusBar QLabel { padding: 0 8px; }
QMenu {
  background: @surfaceContainerHigh; color: @onSurface; border: 1px solid @outlineVariant;
  padding: 6px; border-radius: 10px;
}
QMenu::item { padding: 6px 20px 6px 12px; border-radius: 6px; }
QMenu::item:selected { background: @primaryContainer; color: @onPrimaryContainer; }
QMenu::separator { height: 1px; background: @outlineVariant; margin: 4px 8px; }
QGroupBox {
  background: @surfaceContainer; border: 1px solid @outlineVariant; border-radius: 16px;
  margin-top: 18px; padding: 14px 12px 10px 12px;
}
QGroupBox::title { subcontrol-origin: margin; left: 14px; padding: 0 6px; color: @primary; font-weight: 700; }
QDialog { background: @surfaceContainerLow; }

/* Thin, rounded scroll bars. */
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: @outlineVariant; border-radius: 3px; }
QScrollBar::handle:vertical { min-height: 32px; }
QScrollBar::handle:horizontal { min-width: 32px; }
QScrollBar::handle:hover { background: @outline; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""


def _check_image(color: str) -> str:
    """PNG of the check mark for the checkboxes (QSS only accepts images from a file or resource).

    Written once per color in the user's temporary folder; path with "/"
    as required by `url()` in Qt stylesheets.
    """
    folder = Path(tempfile.gettempdir()) / "vela-ui"
    target = folder / f"check_{color.lstrip('#').lower()}.png"
    if not target.exists():
        folder.mkdir(parents=True, exist_ok=True)
        glyph_pixmap("check", color, 16, 2.0).toImage().save(str(target))
    return target.as_posix()


def stylesheet(scheme: str, tokens: dict[str, dict[str, str]] | None = None) -> str:
    """Complete stylesheet for "dark" or "light"."""
    colors = dict((tokens or load_tokens())[scheme])
    colors["checkImage"] = _check_image(colors["onPrimary"])
    # Substitute the longer names first, so @onSurfaceVariant is not broken up by @onSurface.
    qss = _TEMPLATE
    for name in sorted(colors, key=len, reverse=True):
        qss = qss.replace(f"@{name}", colors[name])
    missing = re.findall(r"@\w+", qss)
    if missing:
        raise ValueError(f"missing tokens in theme {scheme}: {sorted(set(missing))}")
    return qss


def palette(scheme: str, tokens: dict[str, dict[str, str]] | None = None) -> QPalette:
    """Consistent palette for the native controls not covered by the stylesheet."""
    c = (tokens or load_tokens())[scheme]
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: c["background"],
        QPalette.ColorRole.WindowText: c["onBackground"],
        QPalette.ColorRole.Base: c["surfaceContainerLow"],
        QPalette.ColorRole.AlternateBase: c["surfaceVariant"],
        QPalette.ColorRole.Text: c["onSurface"],
        QPalette.ColorRole.Button: c["surfaceVariant"],
        QPalette.ColorRole.ButtonText: c["onSurface"],
        QPalette.ColorRole.Highlight: c["primaryContainer"],
        QPalette.ColorRole.HighlightedText: c["onPrimaryContainer"],
        QPalette.ColorRole.ToolTipBase: c["surfaceVariant"],
        QPalette.ColorRole.ToolTipText: c["onSurface"],
        QPalette.ColorRole.PlaceholderText: c["onSurfaceVariant"],
        QPalette.ColorRole.Link: c["primary"],
    }
    for role, value in roles.items():
        p.setColor(role, QColor(value))
    return p


_active: dict[str, str] = {}


def resolve_scheme(mode: str, system_is_dark: bool) -> str:
    """ThemeMode ("DARK"/"LIGHT"/"SYSTEM") -> token scheme."""
    if mode == "SYSTEM":
        return "dark" if system_is_dark else "light"
    return "light" if mode == "LIGHT" else "dark"


def apply(app: QApplication, scheme: str) -> None:
    """Applies stylesheet and palette to the whole application."""
    tokens = load_tokens()
    _active.clear()
    _active.update(tokens[scheme])
    app.setPalette(palette(scheme, tokens))
    app.setStyleSheet(stylesheet(scheme, tokens))


def color(name: str) -> QColor:
    """Color of the token in the active theme (dark scheme if no theme has been applied yet)."""
    if not _active:
        _active.update(load_tokens()["dark"])
    return QColor(_active[name])
