"""Main window: Search / Results / Downloads / More navigation, dockable command panel,
tray, notifications, shortcuts and packlist drag and drop (Windows part).
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QDragEnterEvent, QDropEvent, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDockWidget,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from vela import brand
from vela.core_dcc.state_machine import DownloadState
from vela.core_irc.connection_sm import ConnState
from vela.core_irc.explainer import LearnTopic
from vela.download.model import DownloadRecord
from vela.i18n import tr
from vela.services.connections import ConnectionInfo
from vela.ui import icons, theme
from vela.ui.command_panel import CommandPanel
from vela.ui.context import UiContext
from vela.ui.screens.console import ConsoleScreen
from vela.ui.screens.directory import DirectoryScreen
from vela.ui.screens.downloads import DownloadsScreen
from vela.ui.screens.learn import LearnScreen
from vela.ui.screens.more import MoreScreen
from vela.ui.screens.search import ResultsScreen, SearchScreen
from vela.ui.screens.servers import ServersScreen
from vela.ui.screens.settings import SettingsScreen
from vela.ui.screens.sources import SourcesScreen
from vela.ui.widgets import badge, button, label

MAIN_PAGES = ("search", "results", "downloads", "more")
MORE_PAGES = ("servers", "sources", "directory", "console", "learn", "settings")
DROP_EXTENSIONS = (".txt", ".json", ".html", ".htm", ".lst")
TOAST_MS = 4000


def system_is_dark() -> bool:
    hints = QApplication.styleHints()
    return hints.colorScheme() == Qt.ColorScheme.Dark


def apply_theme(ctx: UiContext) -> None:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        theme.apply(app, theme.resolve_scheme(ctx.services.settings.theme.value, system_is_dark()))


class _SubPage(QWidget):
    """More page without its own header (Learn, Settings): adds "Back"."""

    def __init__(self, ctx: UiContext, content: QWidget) -> None:
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        head.setContentsMargins(12, 8, 12, 0)
        back = button(tr("action_back"), "text", lambda: ctx.nav.go.emit("more"), icon="back")
        head.addWidget(back)
        head.addStretch(1)
        box.addLayout(head)
        box.addWidget(content, 1)
        self.content = content


class MainWindow(QMainWindow):
    def __init__(self, ctx: UiContext, quit_app: Callable[[], None]) -> None:
        super().__init__()
        self._ctx = ctx
        self._quit_app = quit_app
        self._quitting = False
        self._tray_hint_shown = False
        self._last_states: dict[int, DownloadState] = {}
        self._last_conns: dict[int, ConnectionInfo] = {}
        self._active_count = 0
        self._pages: dict[str, QWidget] = {}
        self._nav_buttons: dict[str, QPushButton] = {}
        self.setWindowTitle(brand.FULL_NAME)
        self.setWindowIcon(icons.app_icon())
        self.setAcceptDrops(True)
        self.resize(1280, 800)
        self.setMinimumSize(900, 600)

        self._dock = QDockWidget(self)
        self._dock.setObjectName("commandPanel")
        self._dock.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea | Qt.DockWidgetArea.LeftDockWidgetArea)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self._dock)

        self._conn_label = QLabel()
        self.statusBar().addPermanentWidget(self._conn_label)
        self._build()
        self._restore_geometry()

        nav = ctx.nav
        nav.go.connect(self.go)
        nav.toast.connect(lambda m: self.statusBar().showMessage(m, TOAST_MS))
        nav.open_panel.connect(self._show_panel)
        nav.retranslate.connect(self._retranslate)
        nav.theme_changed.connect(self._on_theme_changed)
        nav.console_prefill.connect(lambda _t: self.go("console"))
        nav.learn_topic.connect(self._open_learn)
        nav.import_file.connect(self._import_path)
        ctx.bridge.connections_changed.connect(self._on_connections)
        ctx.bridge.records_changed.connect(self._on_records)

        self._tray = self._make_tray()
        self._shortcuts()

    # ------------------------------------------------------------ construction

    def _build(self) -> None:
        ctx = self._ctx
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(212)
        col = QVBoxLayout(rail)
        col.setContentsMargins(12, 18, 12, 14)
        col.setSpacing(4)
        head = QHBoxLayout()
        head.setContentsMargins(6, 0, 0, 0)
        head.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(QPixmap.fromImage(icons.render(64)).scaled(
            34, 34, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        head.addWidget(logo)
        name = QLabel(brand.NAME)
        name.setObjectName("brand")
        head.addWidget(name)
        head.addStretch(1)
        col.addLayout(head)
        col.addSpacing(18)
        group = QButtonGroup(self)
        group.setExclusive(True)
        self._nav_buttons = {}
        for key, page, glyph_name, shortcut in (("nav_search", "search", "search", "Ctrl+1"),
                                                ("nav_results", "results", "results", "Ctrl+2"),
                                                ("nav_downloads", "downloads", "download", "Ctrl+3"),
                                                ("nav_more", "more", "more", "Ctrl+4")):
            b = button(tr(key), "nav", partial(self.go, page), tooltip=f"{tr(key)} ({shortcut})", icon=glyph_name)
            b.setCheckable(True)
            b.setMinimumHeight(40)
            group.addButton(b)
            col.addWidget(b)
            self._nav_buttons[page] = b
        # Counter of unfinished downloads next to the Downloads entry (always visible state).
        self._dl_badge = badge("")
        inner = QHBoxLayout(self._nav_buttons["downloads"])
        inner.setContentsMargins(0, 0, 12, 0)
        inner.addStretch(1)
        inner.addWidget(self._dl_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        col.addStretch(1)
        self._conn_pill = label("", "caption")
        self._conn_pill.setContentsMargins(8, 0, 4, 6)
        col.addWidget(self._conn_pill)
        col.addWidget(button(tr("win_toggle_panel"), "nav", self._toggle_panel, tooltip="Ctrl+L", icon="panel"))
        root.addWidget(rail)

        self._stack = QStackedWidget()
        root.addWidget(self._stack, 1)
        self._pages = {
            "search": SearchScreen(ctx),
            "results": ResultsScreen(ctx),
            "downloads": DownloadsScreen(ctx),
            "more": MoreScreen(ctx),
        }
        # Servers, Sources and Console already have a header with "Back" (more.page_header).
        self._pages["servers"] = ServersScreen(ctx)
        self._pages["sources"] = SourcesScreen(ctx)
        self._pages["directory"] = DirectoryScreen(ctx)
        self._pages["console"] = ConsoleScreen(ctx)
        self._pages["learn"] = _SubPage(ctx, LearnScreen(ctx))
        self._pages["settings"] = _SubPage(ctx, SettingsScreen(ctx))
        for w in self._pages.values():
            self._stack.addWidget(w)
        self.setCentralWidget(central)

        self._panel = CommandPanel(ctx)
        self._dock.setWindowTitle(tr("panel_title"))
        old = self._dock.widget()
        self._dock.setWidget(self._panel)
        if old is not None:
            old.deleteLater()
        self._render_status()
        self.go("search")

    def page(self, name: str) -> QWidget:
        w = self._pages[name]
        return w.content if isinstance(w, _SubPage) else w

    def current_page(self) -> str:
        current = self._stack.currentWidget()
        return next(n for n, w in self._pages.items() if w is current)

    def go(self, name: str) -> None:
        if name not in self._pages:
            return
        self._stack.setCurrentWidget(self._pages[name])
        nav = name if name in MAIN_PAGES else "more"
        self._nav_buttons[nav].setChecked(True)

    def _rebuild(self) -> None:
        current = self.current_page()
        old = self.centralWidget()
        self._build()
        if old is not None:
            old.deleteLater()
        self._rebuild_tray_menu()
        self.go(current)

    def _retranslate(self) -> None:
        self._rebuild()
        self.statusBar().showMessage(tr("win_restart_language"), TOAST_MS)

    def _on_theme_changed(self) -> None:
        """New color scheme: global stylesheet and rebuild to recolor the glyphs."""
        apply_theme(self._ctx)
        self._rebuild()

    def _shortcuts(self) -> None:
        def add(seq: str | QKeySequence.StandardKey, fn: Callable[[], None]) -> None:
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ShortcutContext.ApplicationShortcut)
            sc.activated.connect(fn)

        add("Ctrl+F", self._focus_search)
        add("Ctrl+1", lambda: self.go("search"))
        add("Ctrl+2", lambda: self.go("results"))
        add("Ctrl+3", lambda: self.go("downloads"))
        add("Ctrl+4", lambda: self.go("more"))
        add("Ctrl+L", self._toggle_panel)
        add("F1", lambda: self.go("learn"))

    def _focus_search(self) -> None:
        self.go("search")
        screen = self.page("search")
        if isinstance(screen, SearchScreen):
            screen.focus_search()

    def _toggle_panel(self) -> None:
        self._dock.setVisible(not self._dock.isVisible())

    def _show_panel(self) -> None:
        self._dock.show()
        self._dock.raise_()

    def _open_learn(self, topic: object) -> None:
        self.go("learn")
        screen = self.page("learn")
        if isinstance(screen, LearnScreen) and isinstance(topic, LearnTopic):
            screen.show_topic(topic)

    # ------------------------------------------------------------ state

    def _on_connections(self, conns: dict[int, ConnectionInfo]) -> None:
        self._last_conns = dict(conns)
        self._render_status()

    def _render_status(self) -> None:
        """Connection state (colored dot + text) and download counter, after every rebuild."""
        conns = self._last_conns.values()
        connected = [c for c in conns if c.state is ConnState.CONNECTED]
        busy = any(c.state in (ConnState.CONNECTING, ConnState.REGISTERING, ConnState.RECONNECT_WAIT)
                   for c in conns)
        text = tr("notif_connected", len(connected)) if connected else tr("conn_none")
        role = "tertiary" if connected else ("warning" if busy else "onSurfaceVariant")
        dot = f'<span style="color:{theme.color(role).name()}">\u25cf</span>&nbsp;&nbsp;'
        self._conn_label.setText(dot + text)
        self._conn_pill.setText(dot + text)
        self._dl_badge.setText(str(self._active_count))
        self._dl_badge.setVisible(self._active_count > 0)

    def _on_records(self, records: dict[int, DownloadRecord]) -> None:
        """Tray notification on download completion or final error, only on state change."""
        for r in records.values():
            before = self._last_states.get(r.id)
            self._last_states[r.id] = r.state
            if before is None or before is r.state:
                continue
            name = r.file_name or r.request.listed_name or r.request.bot
            if r.state is DownloadState.COMPLETED:
                self._notify(tr("notif_done", name))
            elif r.state is DownloadState.FAILED_FINAL:
                self._notify(tr("notif_failed", name, r.error_code or "-"))
        queued = sum(1 for r in records.values() if r.state is DownloadState.QUEUED_LOCAL)
        active = sum(1 for r in records.values() if not r.state.terminal) - queued
        self._active_count = active + queued
        self._render_status()
        if self._tray is not None:
            summary = tr("downloads_summary", active, queued)
            self._tray.setToolTip(f"{brand.FULL_NAME}\n{summary}" if active or queued else brand.FULL_NAME)

    def _notify(self, text: str) -> None:
        if self._tray is not None and self._tray.isVisible():
            self._tray.showMessage(brand.NAME, text, icons.app_icon(), 5000)
        self.statusBar().showMessage(text, TOAST_MS)

    # ------------------------------------------------------------ tray

    def _make_tray(self) -> QSystemTrayIcon | None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
        tray = QSystemTrayIcon(icons.app_icon(), self)
        tray.setToolTip(brand.FULL_NAME)
        tray.activated.connect(self._on_tray_activated)
        self._tray_menu = QMenu()
        tray.setContextMenu(self._tray_menu)
        self._tray = tray
        self._rebuild_tray_menu()
        tray.show()
        return tray

    def _rebuild_tray_menu(self) -> None:
        if getattr(self, "_tray", None) is None:
            return
        menu = self._tray_menu
        menu.clear()
        show = QAction(tr("win_tray_show"), menu)
        show.triggered.connect(self.show_and_raise)
        pause = QAction(tr("win_tray_pause_all"), menu)
        pause.triggered.connect(lambda: self._ctx.run(self._ctx.services.engine.pause_all()))
        quit_action = QAction(tr("win_tray_quit"), menu)
        quit_action.triggered.connect(self.quit)
        menu.addAction(show)
        menu.addAction(pause)
        menu.addSeparator()
        menu.addAction(quit_action)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_and_raise()

    def show_and_raise(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit(self) -> None:
        self._quitting = True
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._quitting and self._ctx.close_to_tray() and self._tray is not None:
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self._tray.showMessage(brand.NAME, tr("win_tray_running"), icons.app_icon(), 4000)
            return
        self._ctx.prefs.setValue("geometry", self.saveGeometry())
        self._ctx.prefs.setValue("state", self.saveState())
        if self._tray is not None:
            self._tray.hide()
        event.accept()
        QTimer.singleShot(0, self._quit_app)

    def _restore_geometry(self) -> None:
        geo = self._ctx.prefs.value("geometry")
        state = self._ctx.prefs.value("state")
        if isinstance(geo, QByteArray):
            self.restoreGeometry(geo)
        if isinstance(state, QByteArray):
            self.restoreState(state)

    # ------------------------------------------------------------ drag and drop

    @staticmethod
    def droppable(path: str) -> bool:
        return Path(path).suffix.lower() in DROP_EXTENSIONS

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        urls = event.mimeData().urls()
        if urls and all(u.isLocalFile() for u in urls):
            event.acceptProposedAction()
            self.statusBar().showMessage(tr("win_drop_hint"), TOAST_MS)

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if self.droppable(path):
                self._import_path(path)
            else:
                self.statusBar().showMessage(tr("win_drop_unsupported"), TOAST_MS)
        event.acceptProposedAction()

    def _import_path(self, path: str) -> None:
        self.go("sources")
        screen = self.page("sources")
        if isinstance(screen, SourcesScreen):
            screen.import_path(path)
