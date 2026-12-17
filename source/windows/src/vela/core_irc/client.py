"""IRC client for one network on `asyncio`.

Registration (PASS, CAP LS 302, SASL PLAIN, NICK/USER), PING/PONG, nick
fallback, reconnection with backoff, automatic JOINs with anti-flood delay,
minimal CTCP VERSION. Every outgoing command produces a Traffic event
**before** being written to the socket. Everything runs on the asyncio loop
that called `start()`: no blocking operations, everything cancellable.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import socket
import ssl
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any

from vela.core_irc import ctcp, masker, parser
from vela.core_irc.connection_sm import (
    ConnectionStateMachine,
    ConnEvent,
    ConnState,
    ConnTransition,
    Failure,
    NickFallback,
    ReconnectPolicy,
    Registered,
    RetryTimerFired,
    SocketOpened,
    Start,
    UserStop,
)
from vela.core_irc.errors import ErrorCode
from vela.core_irc.explainer import CommandExplainer, Direction, Explanation
from vela.core_irc.flow import EventStream, StateValue
from vela.core_irc.message import IrcMessage
from vela.core_irc.transport import IrcTransport, StreamTransportFactory, TransportFactory

VERSION_REPLY_INTERVAL_MS = 60_000


def wall_clock_ms() -> int:
    """System time in milliseconds (event timestamps)."""
    return time.time_ns() // 1_000_000


def monotonic_ms() -> int:
    """Monotonic clock in milliseconds (timers, watchdog, rate limiter)."""
    return time.monotonic_ns() // 1_000_000


class NotConnectedError(ConnectionError):
    """Send requested without an open connection."""


@dataclass(frozen=True, slots=True)
class ChannelSpec:
    name: str
    key: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class SaslPlain:
    account: str
    password: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class IrcConfig:
    """Configuration of a connection.

    Credentials arrive already decrypted from the data layer, are never
    emitted in events and are excluded from `repr`.
    """

    network_id: str
    host: str
    port: int
    tls: bool
    nick: str
    alt_nick: str | None
    username: str
    realname: str
    version_reply: str
    server_password: str | None = field(default=None, repr=False)
    sasl: SaslPlain | None = field(default=None, repr=False)
    perform_commands: tuple[str, ...] = field(default=(), repr=False)
    auto_join: tuple[ChannelSpec, ...] = ()
    invisible: bool = True
    connect_timeout_ms: int = 30_000
    idle_ping_ms: int = 180_000
    ping_timeout_ms: int = 60_000
    join_delay_ms: int = 1_000
    watchdog_tick_ms: int = 5_000
    reconnect: bool = True


@dataclass(frozen=True, slots=True)
class StateEvent:
    """Connection state change (IrcEvent.State)."""

    network_id: str
    at_ms: int
    transition: ConnTransition
    error: ErrorCode | None


@dataclass(frozen=True, slots=True)
class TrafficEvent:
    """Incoming or outgoing line (IrcEvent.Traffic). `message` is already masked:
    no credential leaves the engine."""

    network_id: str
    at_ms: int
    direction: Direction
    message: IrcMessage
    explanation: Explanation
    origin: str | None


IrcEvent = StateEvent | TrafficEvent
"""Typed event of the IRC engine: feeds the command panel, console and UI state."""


class SendRateLimiter:
    """Token-bucket anti-flood limiter: `burst` immediate messages, then one
    every `interval_ms`. After a 439 the interval doubles for 60 s."""

    def __init__(self, clock: Callable[[], int], burst: int = 5, interval_ms: int = 1_000) -> None:
        self._clock = clock
        self._burst = burst
        self._interval_ms = interval_ms
        self._tokens = float(burst)
        self._last_refill = clock()
        self._slow_until = 0

    def reserve(self) -> int:
        """Reserves a send; returns the milliseconds to wait (0 = now)."""
        now = self._clock()
        interval = self._interval_ms * 2 if now < self._slow_until else self._interval_ms
        self._tokens = min(float(self._burst), self._tokens + (now - self._last_refill) / interval)
        self._last_refill = now
        self._tokens -= 1.0
        return 0 if self._tokens >= 0 else int(-self._tokens * interval)

    def slow_down(self) -> None:
        self._slow_until = self._clock() + 60_000


class _Registration:
    def __init__(self, nicks: NickFallback) -> None:
        self.nicks = nicks
        self.cap_ls: list[str] = []
        self.sasl_active = False


class IrcClient:
    """IRC client for one network.

    Observable API:
    - `events`: stream of `StateEvent` and `TrafficEvent` (`add_listener` or `subscribe`);
    - `state`, `current_nick`, `joined_channels`: observable values (`value`,
      `add_listener`, `wait_for`).
    """

    def __init__(
        self,
        config: IrcConfig,
        *,
        transport_factory: TransportFactory | None = None,
        explainer: CommandExplainer | None = None,
        clock: Callable[[], int] = wall_clock_ms,
        ticker: Callable[[], int] = monotonic_ms,
        policy: ReconnectPolicy | None = None,
        limiter: SendRateLimiter | None = None,
    ) -> None:
        self._config = config
        self._factory: TransportFactory = (
            transport_factory if transport_factory is not None else StreamTransportFactory()
        )
        self._explainer = explainer if explainer is not None else CommandExplainer()
        self._clock = clock
        self._ticker = ticker
        self._limiter = limiter if limiter is not None else SendRateLimiter(ticker)
        self._sm = ConnectionStateMachine(policy)

        self.events: EventStream[IrcEvent] = EventStream()
        self.state: StateValue[ConnState] = StateValue(ConnState.DISCONNECTED)
        self.current_nick: StateValue[str | None] = StateValue(None)
        self.joined_channels: StateValue[frozenset[str]] = StateValue(frozenset())

        self._write_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._session_tasks: set[asyncio.Task[None]] = set()
        self._transport: IrcTransport | None = None
        self._timed_out = False
        self._stopping = False
        self._last_rx_ms = 0
        self._ping_outstanding = False
        self._version_replied_at: dict[str, int] = {}

    # ------------------------------------------------------------ API

    @property
    def network_id(self) -> str:
        return self._config.network_id

    @property
    def config(self) -> IrcConfig:
        return self._config

    @property
    def local_address(self) -> str | None:
        """Local address of the current connection (passive DCC); None if not connected."""
        t = self._transport
        return t.local_address if t is not None else None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        """Starts the connection loop on the current loop; no effect if already active."""
        if self.is_running:
            return
        self._stopping = False
        self._task = asyncio.get_running_loop().create_task(self._run_loop(), name=f"irc-{self.network_id}")

    async def stop(self, quit_message: str = "") -> None:
        """Clean exit: QUIT if connected, then close and DISCONNECTED state."""
        self._stopping = True
        if self.state.value in (ConnState.CONNECTED, ConnState.REGISTERING):
            # The server may have already closed: local closing proceeds anyway.
            with contextlib.suppress(OSError):
                await self._write(IrcMessage.of("QUIT", quit_message), None, bypass_limiter=True)
        self._transition(UserStop(), None)
        task = self._task
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            await asyncio.wait([task])
        self._close_transport()
        self.joined_channels.set(frozenset())

    async def send(self, message: IrcMessage, origin: str | None = None) -> None:
        """Sends a command honouring the anti-flood limiter. Raises NotConnectedError/OSError."""
        await self._write(message, origin, bypass_limiter=False)

    async def send_raw(self, line: str, origin: str | None = None) -> None:
        """Sends a raw line typed by the user (console). ValueError if it is not an IRC line."""
        msg = parser.parse(line)
        if msg is None:
            raise ValueError("invalid IRC line")
        await self.send(msg, origin)

    # -------------------------------------------------------- internals

    def _transition(self, event: ConnEvent, error: ErrorCode | None) -> ConnTransition:
        t = self._sm.handle(event)
        self.state.set(self._sm.state)
        self.events.emit(StateEvent(self.network_id, self._clock(), t, error))
        return t

    async def _write(self, message: IrcMessage, origin: str | None, *, bypass_limiter: bool) -> None:
        t = self._transport
        if t is None:
            raise NotConnectedError("not connected")
        async with self._write_lock:
            if not bypass_limiter:
                wait = self._limiter.reserve()
                if wait > 0:
                    await asyncio.sleep(wait / 1000.0)
            self._emit_traffic(Direction.OUT, message, origin)
            await t.write_line(message.to_line())

    def _emit_traffic(self, direction: Direction, message: IrcMessage, origin: str | None) -> None:
        explanation = self._explainer.explain(message, direction, self.current_nick.value)
        self.events.emit(
            TrafficEvent(self.network_id, self._clock(), direction, masker.mask(message), explanation, origin)
        )

    def _close_transport(self) -> None:
        t = self._transport
        self._transport = None
        if t is not None:
            t.close()

    async def _run_loop(self) -> None:
        self._transition(Start(), None)
        cfg = self._config
        while True:
            failure: Failure
            try:
                self._timed_out = False
                t = await self._factory.open(cfg.host, cfg.port, cfg.tls, cfg.connect_timeout_ms)
                self._transport = t
                self._transition(SocketOpened(), None)
                failure = await self._run_session(t)
            except ssl.SSLError:
                failure = Failure(ErrorCode.NET_TLS)
            except socket.gaierror:
                failure = Failure(ErrorCode.NET_DNS)
            except TimeoutError:
                failure = Failure(ErrorCode.NET_TIMEOUT)
            except OSError:
                failure = Failure(ErrorCode.NET_TIMEOUT if self._timed_out else ErrorCode.NET_CONNECT)
            finally:
                self._close_transport()
                self.joined_channels.set(frozenset())
            if self._stopping or self.state.value == ConnState.DISCONNECTED:
                return  # stop() requested by the user
            tr = self._transition(failure, failure.code)
            if tr.to != ConnState.RECONNECT_WAIT:
                return
            if not cfg.reconnect:
                self._transition(UserStop(), None)
                return
            await asyncio.sleep((tr.retry_in_ms or 0) / 1000.0)
            self._transition(RetryTimerFired(), None)

    async def _run_session(self, t: IrcTransport) -> Failure:
        """Runs one session until it ends; returns the reason for closing."""
        reg = _Registration(NickFallback(self._config.nick, self._config.alt_nick))
        self._last_rx_ms = self._ticker()
        self._ping_outstanding = False
        watchdog = asyncio.create_task(self._watchdog(t))
        try:
            await self._send_registration(reg)
            while True:
                data = await t.read_line()
                if data is None:
                    return Failure(ErrorCode.NET_TIMEOUT if self._timed_out else ErrorCode.NET_CLOSED)
                self._last_rx_ms = self._ticker()
                self._ping_outstanding = False
                msg = parser.parse(parser.decode(data))
                if msg is None:
                    continue
                self._emit_traffic(Direction.IN, msg, None)
                failure = await self._handle_incoming(msg, reg)
                if failure is not None:
                    return failure
        finally:
            watchdog.cancel()
            for task in list(self._session_tasks):
                task.cancel()

    async def _watchdog(self, t: IrcTransport) -> None:
        cfg = self._config
        while True:
            await asyncio.sleep(cfg.watchdog_tick_ms / 1000.0)
            idle = self._ticker() - self._last_rx_ms
            if idle > cfg.idle_ping_ms + cfg.ping_timeout_ms:
                self._timed_out = True
                t.close()  # unblocks the read → RECONNECT_WAIT
                return
            if idle > cfg.idle_ping_ms and not self._ping_outstanding and self.state.value == ConnState.CONNECTED:
                self._ping_outstanding = True
                # Write failed: the read will receive the error and close the session.
                with contextlib.suppress(OSError):
                    await self._write(IrcMessage.of("PING", f"vela-{self._clock()}"), None, bypass_limiter=True)

    async def _send_registration(self, reg: _Registration) -> None:
        cfg = self._config
        if cfg.server_password is not None:
            await self._write(IrcMessage.of("PASS", cfg.server_password), None, bypass_limiter=True)
        await self._write(IrcMessage.of("CAP", "LS", "302"), None, bypass_limiter=True)
        await self._write(IrcMessage.of("NICK", reg.nicks.current), None, bypass_limiter=True)
        await self._write(IrcMessage.of("USER", cfg.username, "0", "*", cfg.realname), None, bypass_limiter=True)

    async def _handle_incoming(self, m: IrcMessage, reg: _Registration) -> Failure | None:
        p = m.params
        match m.command:
            case "PING":
                # RFC 2812 §3.7.3: PONG with the same token.
                await self._write(IrcMessage.of("PONG", p[-1] if p else ""), None, bypass_limiter=True)
            case "CAP":
                await self._handle_cap(p, reg)
            case "AUTHENTICATE":
                if p and p[0] == "+" and reg.sasl_active:
                    await self._send_sasl_payload()
            case "903":
                reg.sasl_active = False
                await self._write(IrcMessage.of("CAP", "END"), None, bypass_limiter=True)
            case "904" | "905":
                return Failure(ErrorCode.IRC_SASL)
            case "432" | "433":
                if self.state.value == ConnState.REGISTERING:
                    nxt = reg.nicks.next()
                    if nxt is None:
                        return Failure(ErrorCode.IRC_NICK_EXHAUSTED)
                    await self._write(IrcMessage.of("NICK", nxt), None, bypass_limiter=True)
            case "001":
                # RFC 2812 §5.1: the RPL_WELCOME target is the assigned nick.
                self.current_nick.set(p[0] if p else reg.nicks.current)
                self._transition(Registered(), None)
                self._launch_session_task(self._after_registration())
            case "465":
                return Failure(ErrorCode.IRC_BANNED)
            case "439":
                self._limiter.slow_down()
            case "ERROR":
                return Failure(ErrorCode.IRC_SERVER_ERROR)
            case "JOIN":
                if self._is_self(m) and p:
                    self.joined_channels.set(self.joined_channels.value | {p[0]})
            case "PART":
                if self._is_self(m) and p:
                    self.joined_channels.set(self.joined_channels.value - {p[0]})
            case "KICK":
                nick = self.current_nick.value
                if len(p) > 1 and nick is not None and p[1].lower() == nick.lower():
                    self.joined_channels.set(self.joined_channels.value - {p[0]})
            case "NICK":
                if self._is_self(m):
                    self.current_nick.set(p[0] if p else None)
            case "PRIVMSG":
                await self._handle_ctcp_request(m)
            case _:
                pass
        return None

    def _launch_session_task(self, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(coro)
        self._session_tasks.add(task)
        task.add_done_callback(self._session_tasks.discard)

    def _is_self(self, m: IrcMessage) -> bool:
        nick = self.current_nick.value
        return m.prefix is not None and nick is not None and m.prefix.nick.lower() == nick.lower()

    async def _handle_cap(self, p: tuple[str, ...], reg: _Registration) -> None:
        """IRCv3 capability negotiation 3.2: `CAP * LS * :...` means more lines follow."""
        sub = p[1].upper() if len(p) > 1 else None
        cfg = self._config
        if sub == "LS":
            more = len(p) >= 4 and p[2] == "*"
            reg.cap_ls.extend(c.split("=", 1)[0] for c in p[-1].split(" ") if c)
            if more:
                return
            wanted: list[str] = []
            if cfg.sasl is not None and "sasl" in reg.cap_ls:
                wanted.append("sasl")
            if "multi-prefix" in reg.cap_ls:
                wanted.append("multi-prefix")
            if "server-time" in reg.cap_ls:
                wanted.append("server-time")
            if not wanted:
                await self._write(IrcMessage.of("CAP", "END"), None, bypass_limiter=True)
            else:
                await self._write(IrcMessage.of("CAP", "REQ", " ".join(wanted)), None, bypass_limiter=True)
        elif sub == "ACK":
            acked = [c.strip().removeprefix("-") for c in p[-1].split(" ")]
            if "sasl" in acked and cfg.sasl is not None:
                reg.sasl_active = True
                await self._write(IrcMessage.of("AUTHENTICATE", "PLAIN"), None, bypass_limiter=True)
            else:
                await self._write(IrcMessage.of("CAP", "END"), None, bypass_limiter=True)
        elif sub == "NAK":
            await self._write(IrcMessage.of("CAP", "END"), None, bypass_limiter=True)

    async def _send_sasl_payload(self) -> None:
        """SASL PLAIN (RFC 4616), base64 in 400-byte chunks as per IRCv3 sasl-3.1."""
        s = self._config.sasl
        if s is None:
            return
        raw = f"{s.account}\u0000{s.account}\u0000{s.password}".encode()
        b64 = base64.b64encode(raw).decode("ascii")
        for i in range(0, len(b64), 400):
            await self._write(IrcMessage.of("AUTHENTICATE", b64[i : i + 400]), None, bypass_limiter=True)
        if len(b64) % 400 == 0:
            await self._write(IrcMessage.of("AUTHENTICATE", "+"), None, bypass_limiter=True)

    async def _after_registration(self) -> None:
        # Connection lost during the sequence: the session ends from the read side, stop here.
        with contextlib.suppress(OSError):
            await self._after_registration_steps()

    async def _after_registration_steps(self) -> None:
        cfg = self._config
        nick = self.current_nick.value
        if nick is None:
            return
        if cfg.invisible:
            await self.send(IrcMessage.of("MODE", nick, "+i"))
        for cmd in cfg.perform_commands:
            msg = parser.parse(cmd.removeprefix("/"))
            if msg is not None:
                await self.send(msg, origin="perform")
        for i, ch in enumerate(cfg.auto_join):
            if i > 0:
                await asyncio.sleep(cfg.join_delay_ms / 1000.0)
            msg = IrcMessage.of("JOIN", ch.name, ch.key) if ch.key else IrcMessage.of("JOIN", ch.name)
            await self.send(msg, origin="autojoin")

    async def _handle_ctcp_request(self, m: IrcMessage) -> None:
        """Only CTCP VERSION gets a reply (minimal and honest); every other CTCP is ignored."""
        if m.prefix is None:
            return
        sender = m.prefix.nick
        c = ctcp.parse(m.params[1] if len(m.params) > 1 else "")
        if c is None or c.command != "VERSION":
            return
        now = self._ticker()
        key = sender.lower()
        last = self._version_replied_at.get(key)
        if last is not None and now - last < VERSION_REPLY_INTERVAL_MS:
            return
        self._version_replied_at[key] = now
        await self.send(IrcMessage.of("NOTICE", sender, ctcp.encode("VERSION", self._config.version_reply)))
