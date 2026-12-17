"""Observables -> Qt signals bridge.

Service observables change on the network thread; every change is re-emitted
as a signal of this QObject, which lives in the GUI thread: Qt queues signals
emitted from another thread to the receiver's thread, so widget slots always
run in the GUI thread.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Signal

from vela.core_irc.flow import EventStream, StateValue
from vela.services.app_services import AppServices
from vela.ui.runtime import AsyncRuntime


class ServiceBridge(QObject):
    records_changed = Signal(object)  # dict[int, DownloadRecord]
    progress_changed = Signal(object)  # dict[int, DownloadProgress]
    unexpected_changed = Signal(object)  # tuple[UnexpectedOffer, ...]
    security_notice = Signal(object)  # SecurityNotice
    connections_changed = Signal(object)  # dict[int, ConnectionInfo]
    panel_changed = Signal(object)  # tuple[PanelEntry, ...]
    examples_changed = Signal(object)  # dict[LearnTopic, PanelEntry]
    search_changed = Signal(object)  # SearchUi
    syncing_changed = Signal(object)  # frozenset[int]
    sync_last_changed = Signal(object)  # dict[int, SyncOutcome]
    global_states_changed = Signal(object)  # dict[int, SyncState] (global index, M6)
    channel_list_changed = Signal(object)  # dict[int, ListProgress] (LIST per profile, M6)
    sources_changed = Signal(object)  # int: a source was added automatically (D-051)

    def __init__(self, services: AppServices, runtime: AsyncRuntime) -> None:
        super().__init__()
        self._removers: list[Callable[[], None]] = []
        s = services
        pairs: list[tuple[StateValue[Any], Any]] = [
            (s.engine.records, self.records_changed),
            (s.engine.progress, self.progress_changed),
            (s.engine.unexpected_offers, self.unexpected_changed),
            (s.connections.connections, self.connections_changed),
            (s.command_log.entries, self.panel_changed),
            (s.command_log.examples, self.examples_changed),
            (s.search.ui, self.search_changed),
            (s.sync.syncing, self.syncing_changed),
            (s.sync.last, self.sync_last_changed),
            (s.global_sync.states, self.global_states_changed),
            (s.channel_lists.progress, self.channel_list_changed),
            (s.sources_changed, self.sources_changed),
        ]
        streams: list[tuple[EventStream[Any], Any]] = [(s.engine.security, self.security_notice)]

        def register() -> None:  # on the network thread, which owns the observables
            for value, signal in pairs:
                self._removers.append(value.add_listener(signal.emit))
                signal.emit(value.value)
            for stream, signal in streams:
                self._removers.append(stream.add_listener(signal.emit))

        runtime.call(register)

    def detach(self, runtime: AsyncRuntime) -> None:
        removers, self._removers = self._removers, []

        def unregister() -> None:
            for remove in removers:
                remove()

        runtime.call(unregister)
