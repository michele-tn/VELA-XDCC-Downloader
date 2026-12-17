"""Learn the commands (port of `LearnScreens.kt`).

List with the optional verification path, the 8 essential cards and the
Security section; the open card shows what the command is for, syntax, the
latest real example of the session (already masked by the client) or, failing
that, the annotated one, variants, replies, errors and the equivalent in
classic clients.

The verification path is ticked from the typed panel events
(`bridge.panel_changed`, explanation by `CommandExplainer`), never from logs;
ticks are saved in `AppSettings.verified_steps` in a worker thread.
"""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget

from vela.core_irc.connection_sm import ConnState
from vela.core_irc.explainer import Direction, LearnTopic
from vela.core_irc.verification import STEPS, newly_completed
from vela.data.settings import AppSettings
from vela.i18n import tr
from vela.services.connections import ConnectionInfo, PanelEntry
from vela.ui import texts
from vela.ui.context import UiContext
from vela.ui.widgets import Card, ClickableCard, button, clear_layout, label, scroll, title

_LIST, _DETAIL = 0, 1


def _heading(text: str) -> QLabel:
    w = label(text)
    font = QFont(w.font())
    font.setBold(True)
    w.setFont(font)
    w.setAccessibleName(text)
    return w


def _section(heading: str, body: str, mono: bool = False) -> Card:
    card = Card()
    card.box.addWidget(_heading(heading))
    card.box.addWidget(label(body, "mono" if mono else None, selectable=True))
    return card


class LearnScreen(QWidget):
    """Learning cards and verification path; `show_topic` opens a card (the panel's "Learn" link)."""

    def __init__(self, ctx: UiContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        svc = ctx.services
        self._done: frozenset[str] = svc.settings.verified_steps
        self._path_open = False
        self._topic: LearnTopic | None = None
        self._last_entry_id = 0
        # Current values of the observables (immutable references); later changes arrive from the bridge.
        self._examples: dict[LearnTopic, PanelEntry] = dict(svc.command_log.examples.value)
        self._connected = self._any_connected(svc.connections.connections.value)

        self._stack = QStackedWidget()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._stack)

        list_page = QWidget()
        self._list = QVBoxLayout(list_page)
        self._list.setContentsMargins(16, 16, 16, 16)
        self._list.setSpacing(8)
        self._stack.addWidget(scroll(list_page))

        detail_page = QWidget()
        self._detail = QVBoxLayout(detail_page)
        self._detail.setContentsMargins(16, 16, 16, 16)
        self._detail.setSpacing(12)
        self._stack.addWidget(scroll(detail_page))

        self._build_list()
        self._on_panel(svc.command_log.entries.value)
        ctx.bridge.examples_changed.connect(self._on_examples)
        ctx.bridge.panel_changed.connect(self._on_panel)
        ctx.bridge.connections_changed.connect(self._on_connections)

    # --- public API ---------------------------------------------------------------------------

    def show_topic(self, topic: LearnTopic) -> None:
        """Opens the `topic` card (even right after the screen has been shown)."""
        self._topic = topic
        self._build_detail()
        self._stack.setCurrentIndex(_DETAIL)

    def show_list(self) -> None:
        self._topic = None
        self._stack.setCurrentIndex(_LIST)

    @property
    def current_topic(self) -> LearnTopic | None:
        return self._topic if self._stack.currentIndex() == _DETAIL else None

    @property
    def verified_steps(self) -> frozenset[str]:
        return self._done

    def set_path_open(self, open_: bool) -> None:
        self._path_open = open_
        self._build_list()

    def set_step(self, topic: LearnTopic, checked: bool) -> None:
        """Manual tick of a step (like the selectable row on Android)."""
        name = frozenset({topic.name})
        if checked:
            self._done |= name
            self._persist(add=name)
        else:
            self._done -= name
            self._persist(remove=name)
        self._build_list()

    def reset_path(self) -> None:
        """"Reset path": all ticks removed and saved."""
        self._done = frozenset()
        self._ctx.run_blocking(lambda: self._ctx.services.update_settings(verified_steps=frozenset()))
        self._build_list()

    # --- List ---------------------------------------------------------------------------------

    def _build_list(self) -> None:
        clear_layout(self._list)
        self._list.addWidget(title(tr("learn_title")))

        self._list.addWidget(_heading(tr("verify_section")))
        n = sum(1 for t in STEPS if t.name in self._done)
        header = ClickableCard()
        header.setAccessibleName(tr("verify_title", n, len(STEPS)))
        header.box.addWidget(label(tr("verify_title", n, len(STEPS))))
        header.box.addWidget(label(tr("verify_desc"), "secondary"))
        header.clicked.connect(lambda: self.set_path_open(not self._path_open))
        self._list.addWidget(header)
        if self._path_open:
            for t in STEPS:
                self._list.addWidget(self._verify_row(t))
            if n > 0:
                row = QHBoxLayout()
                row.addWidget(button(tr("verify_reset"), "text", self.reset_path))
                row.addStretch(1)
                self._list.addLayout(row)

        self._list.addWidget(_heading(tr("learn_main_section")))
        for t in LearnTopic:
            if not t.security:
                self._list.addWidget(self._topic_row(t))
        self._list.addWidget(_heading(tr("learn_security_section")))
        for t in LearnTopic:
            if t.security:
                self._list.addWidget(self._topic_row(t))
        self._list.addStretch(1)

    def _verify_row(self, t: LearnTopic) -> QWidget:
        row = QWidget()
        box = QVBoxLayout(row)
        box.setContentsMargins(8, 4, 8, 4)
        box.setSpacing(2)
        check = QCheckBox(texts.learn(t, "title"))
        check.setObjectName(f"verify_{t.name}")
        check.setChecked(t.name in self._done)
        check.setAccessibleDescription(texts.verify_task(t))
        check.clicked.connect(lambda checked, topic=t: self.set_step(topic, bool(checked)))
        box.addWidget(check)
        task = label(texts.verify_task(t), "secondary")
        task.setContentsMargins(26, 0, 0, 0)
        box.addWidget(task)
        return row

    def _topic_row(self, t: LearnTopic) -> ClickableCard:
        card = ClickableCard()
        card.setObjectName(f"topic_{t.name}")
        name = texts.learn(t, "title")
        card.setAccessibleName(name)
        card.box.addWidget(label(name))
        card.box.addWidget(label(texts.learn(t, "purpose"), "secondary"))
        card.clicked.connect(lambda topic=t: self.show_topic(topic))
        return card

    # --- Card ---------------------------------------------------------------------------------

    def _build_detail(self) -> None:
        clear_layout(self._detail)
        t = self._topic
        if t is None:
            return
        top = QHBoxLayout()
        top.addWidget(button(tr("action_back"), "text", self.show_list))
        top.addStretch(1)
        self._detail.addLayout(top)
        self._detail.addWidget(title(texts.learn(t, "title")))
        self._detail.addWidget(_section(tr("learn_s_purpose"), texts.learn(t, "purpose")))
        self._detail.addWidget(_section(tr("learn_s_syntax"), texts.learn(t, "syntax"), mono=True))
        real = self._examples.get(t)
        if real is not None:
            self._detail.addWidget(self._example(real))
        else:
            self._detail.addWidget(_section(tr("learn_s_example_default"), texts.learn(t, "example"), mono=True))
        self._detail.addWidget(_section(tr("learn_s_variants"), texts.learn(t, "variants")))
        self._detail.addWidget(_section(tr("learn_s_replies"), texts.learn(t, "replies")))
        self._detail.addWidget(_section(tr("learn_s_errors"), texts.learn(t, "errors")))
        self._detail.addWidget(_section(tr("learn_s_classic"), texts.learn(t, "classic"), mono=True))
        self._detail.addStretch(1)

    def _example(self, real: PanelEntry) -> Card:
        """Example from the session: already masked line, explanation with the real values and split fields."""
        card = Card()
        card.setObjectName("learn_example")
        card.box.addWidget(_heading(tr("learn_s_example")))
        wire = label(real.wire_text, "mono", selectable=True)
        wire.setObjectName("learn_example_wire")
        card.box.addWidget(wire)
        card.box.addWidget(label(texts.explanation(real.explanation), selectable=True))
        if real.explanation.fields:
            card.box.addWidget(label(tr("panel_fields"), "secondary"))
            for f in real.explanation.fields:
                card.box.addWidget(label(f"{texts.field_label(f.label_id)}: {f.value}", "mono", selectable=True))
        # Never offer again a line with masked credentials (it would not be the real command).
        if real.direction == Direction.OUT and "****" not in real.wire_text:
            row = QHBoxLayout()
            try_btn = button(tr("learn_try_console"), None, lambda: self._ctx.nav.console_prefill.emit(real.wire_text))
            try_btn.setObjectName("learn_try_console")
            try_btn.setEnabled(self._connected)
            row.addWidget(try_btn)
            row.addStretch(1)
            card.box.addLayout(row)
            if not self._connected:
                card.box.addWidget(label(tr("learn_try_needs_server"), "secondary"))
        return card

    # --- Events from the bridge ---------------------------------------------------------------

    @staticmethod
    def _any_connected(conns: Mapping[int, ConnectionInfo]) -> bool:
        return any(c.state == ConnState.CONNECTED for c in conns.values())

    def _on_examples(self, examples: dict[LearnTopic, PanelEntry]) -> None:
        old = self._examples
        self._examples = dict(examples)
        t = self._topic
        if t is not None and old.get(t) is not self._examples.get(t):
            self._build_detail()

    def _on_connections(self, conns: dict[int, ConnectionInfo]) -> None:
        connected = self._any_connected(conns)
        if connected != self._connected:
            self._connected = connected
            if self._topic is not None:
                self._build_detail()

    def _on_panel(self, entries: tuple[PanelEntry, ...]) -> None:
        """Automatic ticks from real traffic: only new entries, only steps not yet completed."""
        done = {t for t in STEPS if t.name in self._done}
        fresh: set[LearnTopic] = set()
        for e in entries:
            if e.id <= self._last_entry_id:
                continue
            self._last_entry_id = e.id
            fresh |= newly_completed(done | fresh, e.direction, e.explanation.topic, e.origin)
        if fresh:
            names = frozenset(t.name for t in fresh)
            self._done |= names
            self._persist(add=names)
            self._build_list()

    def _persist(self, add: frozenset[str] = frozenset(), remove: frozenset[str] = frozenset()) -> None:
        svc = self._ctx.services

        def work() -> AppSettings:
            # Re-read from the file: other screens may have saved in the meantime.
            current = svc.settings_repo.load().verified_steps
            return svc.update_settings(verified_steps=(current | add) - remove)

        self._ctx.run_blocking(work)
