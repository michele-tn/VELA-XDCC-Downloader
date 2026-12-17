"""IRC connections of the process and command panel log (port of
`ConnectionManager.kt` and `CommandLog.kt`).

The panel is fed by the typed events of `core_irc`, never by log
parsing; lines are already masked by the client. Everything
runs on the network asyncio loop: the UI receives changes through the
observable listeners, which the Qt bridge forwards to the window thread.
"""

from __future__ import annotations

import asyncio
import itertools
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace

from vela import brand
from vela.core_irc.client import (
    ChannelSpec,
    IrcClient,
    IrcConfig,
    SaslPlain,
    StateEvent,
    TrafficEvent,
)
from vela.core_irc.connection_sm import ConnState
from vela.core_irc.errors import ErrorCode
from vela.core_irc.explainer import Direction, Explanation, LearnTopic, Severity
from vela.core_irc.flow import StateValue
from vela.core_irc.transport import TransportFactory
from vela.data.server_profile import ServerProfile
from vela.download.model import IrcLink, SecurityNotice

_XDCC_TOPICS = frozenset({LearnTopic.DCC_SEND, LearnTopic.DCC_RESUME_ACCEPT, LearnTopic.DCC_BLOCKED,
                          LearnTopic.RESUME_REJECTED})


@dataclass(frozen=True, slots=True)
class PanelEntry:
    """Command panel entry: already masked, with a structured explanation."""

    id: int
    at_ms: int
    network_id: str
    server_name: str
    direction: Direction
    command: str
    wire_text: str
    explanation: Explanation
    origin: str | None

    @property
    def is_error(self) -> bool:
        return self.explanation.severity is Severity.ERROR

    @property
    def is_xdcc_or_dcc(self) -> bool:
        return self.explanation.topic in _XDCC_TOPICS or "xdcc" in self.explanation.template_id


class CommandLog:
    """Last `capacity` entries in memory, plus the last real example for each teaching card."""

    def __init__(self, capacity: int = 500) -> None:
        self._seq = itertools.count(1)
        self._buffer: deque[PanelEntry] = deque(maxlen=capacity)
        self.entries: StateValue[tuple[PanelEntry, ...]] = StateValue(())
        self.examples: StateValue[dict[LearnTopic, PanelEntry]] = StateValue({})

    def _push(self, e: PanelEntry) -> None:
        self._buffer.append(e)
        self.entries.set(tuple(self._buffer))
        topic = e.explanation.topic
        if topic is not None:
            self.examples.set({**self.examples.value, topic: e})

    def record(self, event: TrafficEvent, server_name: str) -> None:
        self._push(PanelEntry(
            next(self._seq), event.at_ms, event.network_id, server_name, event.direction, event.message.command,
            event.explanation.masked_raw, event.explanation, event.origin,
        ))

    def record_notice(self, notice: SecurityNotice, server_name: str) -> None:
        """Security notice from the download engine (offer blocked or unsolicited)."""
        topic = LearnTopic.DCC_BLOCKED if notice.template_id == "explain.security.dcc_blocked" else LearnTopic.DCC_SEND
        explanation = Explanation(notice.template_id, dict(notice.args), topic, Severity.SECURITY, notice.raw_line, ())
        self._push(PanelEntry(
            next(self._seq), notice.at_ms, notice.network_id, server_name, Direction.IN, "DCC", notice.raw_line,
            explanation, "security",
        ))

    def find(self, entry_id: int) -> PanelEntry | None:
        return next((e for e in self._buffer if e.id == entry_id), None)

    def clear(self) -> None:
        self._buffer.clear()
        self.entries.set(())


@dataclass(frozen=True, slots=True)
class ConnectionInfo:
    profile_id: int
    server_name: str
    state: ConnState
    nick: str | None
    last_error: ErrorCode | None


@dataclass(frozen=True, slots=True)
class ConnectOptions:
    """Global settings read on every connection."""

    global_nick: str
    invisible: bool = True


@dataclass
class _Entry:
    client: IrcClient
    removers: list[Callable[[], None]]


class ConnectionManager:
    """Single owner of the process's IRC connections; `NetworkGateway` for the download engine."""

    def __init__(
        self,
        log: CommandLog,
        options: Callable[[], ConnectOptions],
        profile_loader: Callable[[int], Awaitable[ServerProfile | None]],
        *,
        on_traffic: Callable[[int, TrafficEvent], None] | None = None,
        transport_factory: TransportFactory | None = None,
    ) -> None:
        self._log = log
        self._options = options
        self._profile_loader = profile_loader
        self._on_traffic = on_traffic
        self._transport_factory = transport_factory
        self._clients: dict[int, _Entry] = {}
        self.connections: StateValue[dict[int, ConnectionInfo]] = StateValue({})

    @property
    def active_count(self) -> int:
        return sum(1 for c in self.connections.value.values()
                   if c.state not in (ConnState.DISCONNECTED, ConnState.FAILED_FINAL))

    def _update(self, profile_id: int, f: Callable[[ConnectionInfo], ConnectionInfo]) -> None:
        cur = self.connections.value.get(profile_id)
        if cur is not None:
            self.connections.set({**self.connections.value, profile_id: f(cur)})

    def server_name(self, network_id: str) -> str:
        try:
            info = self.connections.value.get(int(network_id))
        except ValueError:
            return network_id
        return info.server_name if info is not None else network_id

    async def connect(self, profile: ServerProfile) -> None:
        """Profile with secrets already read from the repository (never logged, never in clear in the panel)."""
        await self.disconnect(profile.id)
        opts = self._options()
        nick = profile.nick or opts.global_nick
        s = profile.secrets
        sasl = SaslPlain(profile.sasl_account, s.sasl_password) if profile.sasl_account and s.sasl_password else None
        cfg = IrcConfig(
            network_id=str(profile.id), host=profile.host, port=profile.port, tls=profile.tls,
            nick=nick, alt_nick=profile.alt_nick or f"{nick}_", username=profile.username,
            realname=profile.realname, version_reply=brand.version_reply(),
            server_password=s.server_password, sasl=sasl, perform_commands=tuple(s.perform_commands),
            auto_join=tuple(ChannelSpec(c, s.channel_keys.get(c)) for c in profile.auto_join),
            invisible=opts.invisible,
        )
        client = IrcClient(cfg, transport_factory=self._transport_factory)
        pid = profile.id
        self.connections.set({**self.connections.value,
                              pid: ConnectionInfo(pid, profile.name, ConnState.DISCONNECTED, None, None)})

        def on_event(ev: object) -> None:
            if isinstance(ev, TrafficEvent):
                self._log.record(ev, profile.name)
                if self._on_traffic is not None:
                    self._on_traffic(pid, ev)
            elif isinstance(ev, StateEvent):
                to = ev.transition.to

                def apply(info: ConnectionInfo) -> ConnectionInfo:
                    err = ev.error if ev.error is not None else (None if to is ConnState.CONNECTED else info.last_error)
                    return replace(info, state=to, last_error=err)

                self._update(pid, apply)

        removers = [
            client.events.add_listener(on_event),  # registered before start(): no event lost
            client.current_nick.add_listener(lambda n: self._update(pid, lambda i: replace(i, nick=n))),
        ]
        self._clients[pid] = _Entry(client, removers)
        client.start()

    async def disconnect(self, profile_id: int) -> None:
        entry = self._clients.pop(profile_id, None)
        if entry is None:
            return
        await entry.client.stop()
        for remove in entry.removers:
            remove()
        self._update(profile_id, lambda i: replace(i, state=ConnState.DISCONNECTED))

    async def disconnect_all(self) -> None:
        for pid in list(self._clients):
            await self.disconnect(pid)

    async def send_raw(self, profile_id: int, line: str) -> None:
        """Manual send from the console (after user confirmation in the UI)."""
        entry = self._clients.get(profile_id)
        if entry is None:
            raise ConnectionError("not connected")
        await entry.client.send_raw(line, origin="console")

    def client(self, profile_id: int) -> IrcClient | None:
        entry = self._clients.get(profile_id)
        return entry.client if entry is not None else None

    # ------------------------------------------------------------ NetworkGateway

    async def ensure_connected(self, network_id: str) -> IrcLink | None:
        """Reuse the active connection or open the user's profile and wait for registration.

        The caller (download engine) bounds the wait with its own connection timeout.
        """
        try:
            pid = int(network_id)
        except ValueError:
            return None
        if pid not in self._clients:
            profile = await self._profile_loader(pid)
            if profile is None:
                return None
            await self.connect(profile)
        entry = self._clients.get(pid)
        if entry is None:
            return None
        final = await entry.client.state.wait_for(lambda s: s in (ConnState.CONNECTED, ConnState.FAILED_FINAL))
        return entry.client if final is ConnState.CONNECTED else None

    def link_if_connected(self, network_id: str) -> IrcLink | None:
        try:
            entry = self._clients.get(int(network_id))
        except ValueError:
            return None
        if entry is None or entry.client.state.value is not ConnState.CONNECTED:
            return None
        return entry.client


async def first_state(manager: ConnectionManager, profile_id: int, *states: ConnState, timeout: float) -> ConnState:
    """Wait for one of the given states of a connection (used by tests and UI for waiting states)."""
    client = manager.client(profile_id)
    if client is None:
        raise ConnectionError("not connected")
    return await asyncio.wait_for(client.state.wait_for(lambda s: s in states), timeout)
