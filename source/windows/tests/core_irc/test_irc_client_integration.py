"""IRC client integration against a fake server on 127.0.0.1 (port of
IrcClientIntegrationTest.kt / FakeIrcServer.kt). No real server is contacted."""

from __future__ import annotations

import asyncio
import base64
import random
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from vela.core_irc import parser
from vela.core_irc.client import (
    ChannelSpec,
    IrcClient,
    IrcConfig,
    IrcEvent,
    SaslPlain,
    StateEvent,
    TrafficEvent,
)
from vela.core_irc.connection_sm import ConnState, ReconnectPolicy
from vela.core_irc.errors import ErrorCode
from vela.core_irc.explainer import Direction

TIMEOUT = 10.0


class FakeIrcServer:
    """Fake IRC server on loopback: minimal script per RFC 2812 and IRCv3 (CAP 302, SASL PLAIN)."""

    def __init__(
        self,
        *,
        taken_nicks: frozenset[str] = frozenset(),
        sasl_account: str | None = None,
        sasl_password: str | None = None,
        silent_after_welcome: bool = False,
        close_after_welcome_times: int = 0,
        version_probes: int = 0,
    ) -> None:
        self.taken_nicks = taken_nicks
        self.sasl_account = sasl_account
        self.sasl_password = sasl_password
        self.silent_after_welcome = silent_after_welcome
        self.close_after_welcome_times = close_after_welcome_times
        self.version_probes = version_probes
        self.received: list[str] = []
        self.welcomes = 0
        self._server: asyncio.Server | None = None
        self._writers: list[asyncio.StreamWriter] = []

    @property
    def port(self) -> int:
        assert self._server is not None
        port: int = self._server.sockets[0].getsockname()[1]
        return port

    async def __aenter__(self) -> FakeIrcServer:
        self._server = await asyncio.start_server(self._session, "127.0.0.1", 0)
        return self

    async def __aexit__(self, *exc: object) -> None:
        assert self._server is not None
        self._server.close()
        for w in self._writers:
            w.close()
        await self._server.wait_closed()

    async def _session(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.append(writer)

        def send(line: str) -> None:
            writer.write((line + "\r\n").encode())

        nick: str | None = None
        user = False
        cap_done = False
        registered = False
        try:
            while True:
                raw = await reader.readline()
                if not raw:
                    break
                line = raw.decode().rstrip("\r\n")
                self.received.append(line)
                m = parser.parse(line)
                if m is None:
                    continue
                p = m.params
                if m.command == "CAP":
                    if p[0] == "LS":
                        send(":fake.server CAP * LS * :multi-prefix away-notify")
                        send(":fake.server CAP * LS :sasl server-time")
                    elif p[0] == "REQ":
                        send(f":fake.server CAP * ACK :{p[-1]}")
                    elif p[0] == "END":
                        cap_done = True
                elif m.command == "AUTHENTICATE":
                    if p[0] == "PLAIN":
                        send("AUTHENTICATE +")
                    else:
                        decoded = base64.b64decode(p[0]).decode()
                        if decoded == f"{self.sasl_account}\0{self.sasl_account}\0{self.sasl_password}":
                            send(f":fake.server 900 * * {self.sasl_account} :You are now logged in")
                            send(":fake.server 903 * :SASL authentication successful")
                        else:
                            send(":fake.server 904 * :SASL authentication failed")
                elif m.command == "NICK":
                    if p[0] in self.taken_nicks:
                        send(f":fake.server 433 * {p[0]} :Nickname is already in use")
                    else:
                        nick = p[0]
                elif m.command == "USER":
                    user = True
                elif m.command == "MODE":
                    send(f":{nick}!u@h MODE {nick} :{p[1] if len(p) > 1 else ''}")
                elif m.command == "JOIN":
                    send(f":{nick}!u@h JOIN {p[0]}")
                elif m.command == "PING":
                    if not self.silent_after_welcome:
                        send(f":fake.server PONG fake.server :{p[-1]}")
                elif m.command == "QUIT":
                    send("ERROR :Closing Link: (Quit)")
                    break
                if not registered and nick is not None and user and cap_done:
                    registered = True
                    self.welcomes += 1
                    send(f":fake.server 001 {nick} :Welcome to the fake network {nick}")
                    if self.welcomes <= self.close_after_welcome_times:
                        break
                    if not self.silent_after_welcome:
                        send("PING :fake-token")
                    for _ in range(self.version_probes):
                        send(f":Bot!b@h PRIVMSG {nick} :\u0001VERSION\u0001")
                await writer.drain()
        except ConnectionError:
            pass  # socket closed by the client or the test: expected end of session
        finally:
            writer.close()


def _config(port: int, **overrides: Any) -> IrcConfig:
    base: dict[str, Any] = {
        "network_id": "fake",
        "host": "127.0.0.1",
        "port": port,
        "tls": False,
        "nick": "vela",
        "alt_nick": "vela_",
        "username": "vela",
        "realname": "VELA user",
        "version_reply": "VELA 0.1.0",
        "join_delay_ms": 50,
        "watchdog_tick_ms": 50,
    }
    base.update(overrides)
    return IrcConfig(**base)


def _client(cfg: IrcConfig, events: list[IrcEvent]) -> IrcClient:
    c = IrcClient(cfg, policy=ReconnectPolicy(50, 200, random.Random(7)))
    c.events.add_listener(events.append)
    return c


async def _until(cond: Callable[[], bool]) -> None:
    async def poll() -> None:
        while not cond():
            await asyncio.sleep(0.02)

    await asyncio.wait_for(poll(), TIMEOUT)


def _run(coro_fn: Callable[[], Awaitable[None]]) -> None:
    async def main() -> None:
        await coro_fn()

    coro: Coroutine[Any, Any, None] = main()
    asyncio.run(coro)


def _traffic(events: list[IrcEvent]) -> list[TrafficEvent]:
    return [e for e in events if isinstance(e, TrafficEvent)]


def test_registers_with_sasl_nick_fallback_ping_and_join() -> None:
    async def scenario() -> None:
        events: list[IrcEvent] = []
        async with FakeIrcServer(
            taken_nicks=frozenset({"vela"}), sasl_account="acct", sasl_password="hunter2"
        ) as srv:
            cfg = _config(srv.port, sasl=SaslPlain("acct", "hunter2"), auto_join=(ChannelSpec("#test"),))
            c = _client(cfg, events)
            c.start()
            await asyncio.wait_for(c.joined_channels.wait_for(lambda s: "#test" in s), TIMEOUT)
            assert c.state.value == ConnState.CONNECTED
            assert c.current_nick.value == "vela_"
            assert c.local_address == "127.0.0.1"
            assert c.network_id == "fake"
            await _until(lambda: any(r.startswith("PONG") for r in srv.received))
            assert "PONG fake-token" in srv.received
            assert "MODE vela_ +i" in srv.received
            assert "CAP REQ :sasl multi-prefix server-time" in srv.received

            t = _traffic(events)
            # Every outgoing command appears in the panel before the reply it provokes.
            out_join = next(i for i, e in enumerate(t) if e.direction == Direction.OUT and e.message.command == "JOIN")
            in_join = next(i for i, e in enumerate(t) if e.direction == Direction.IN and e.message.command == "JOIN")
            assert 0 <= out_join < in_join
            assert t[in_join].explanation.template_id == "explain.join.in_self"
            assert t[out_join].origin == "autojoin"
            # No credentials in the events.
            dump = "\n".join(e.explanation.masked_raw + e.message.to_line() + str(e.explanation.args) for e in t)
            assert "hunter2" not in dump
            assert "hunter2" not in repr(cfg)
            assert any(e.explanation.masked_raw == "AUTHENTICATE ****" for e in t)

            await c.stop("bye")
            assert c.state.value == ConnState.DISCONNECTED
            assert c.joined_channels.value == frozenset()
            assert c.local_address is None
            await _until(lambda: any(r.startswith("QUIT") for r in srv.received))

    _run(scenario)


def test_nick_exhaustion_ends_in_failed_final() -> None:
    async def scenario() -> None:
        events: list[IrcEvent] = []
        taken = frozenset({"vela", "vela_", "vela1", "vela2", "vela3", "vela4", "vela5"})
        async with FakeIrcServer(taken_nicks=taken) as srv:
            c = _client(_config(srv.port), events)
            c.start()
            await asyncio.wait_for(c.state.wait_for(lambda s: s == ConnState.FAILED_FINAL), TIMEOUT)
            errors = [e.error for e in events if isinstance(e, StateEvent) and e.error is not None]
            assert errors[-1] == ErrorCode.IRC_NICK_EXHAUSTED
            await _until(lambda: not c.is_running)
            assert sum(1 for r in srv.received if r.startswith("NICK ")) == 7  # never an infinite loop

    _run(scenario)


def test_reconnects_after_server_drops_connection() -> None:
    async def scenario() -> None:
        events: list[IrcEvent] = []
        async with FakeIrcServer(close_after_welcome_times=1) as srv:
            c = _client(_config(srv.port), events)
            c.start()
            await _until(lambda: srv.welcomes >= 2)
            await asyncio.wait_for(c.state.wait_for(lambda s: s == ConnState.CONNECTED), TIMEOUT)
            states = [e.transition.to for e in events if isinstance(e, StateEvent)]
            assert ConnState.RECONNECT_WAIT in states, states
            await c.stop()
            assert not c.is_running

    _run(scenario)


def test_silent_server_triggers_ping_then_timeout() -> None:
    async def scenario() -> None:
        events: list[IrcEvent] = []
        async with FakeIrcServer(silent_after_welcome=True) as srv:
            cfg = _config(srv.port, idle_ping_ms=300, ping_timeout_ms=300, reconnect=False)
            c = _client(cfg, events)
            c.start()
            await _until(lambda: srv.welcomes == 1)
            await asyncio.wait_for(c.state.wait_for(lambda s: s == ConnState.DISCONNECTED), TIMEOUT)
            assert any(r.startswith("PING vela-") for r in srv.received)
            errors = [e.error for e in events if isinstance(e, StateEvent) and e.error is not None]
            assert ErrorCode.NET_TIMEOUT in errors, errors

    _run(scenario)


def test_ctcp_version_gets_minimal_reply_and_console_send_works() -> None:
    async def scenario() -> None:
        events: list[IrcEvent] = []
        async with FakeIrcServer(version_probes=2) as srv:
            c = _client(_config(srv.port, invisible=False), events)
            sub = c.events.subscribe()
            c.start()
            await asyncio.wait_for(c.state.wait_for(lambda s: s == ConnState.CONNECTED), TIMEOUT)
            await c.send_raw("PRIVMSG #test :hello everyone", origin="console")
            await _until(lambda: "PRIVMSG #test :hello everyone" in srv.received)
            # A single minimal VERSION reply despite two requests (per-sender limit).
            await _until(lambda: any(r.startswith("NOTICE Bot") for r in srv.received))
            assert [r for r in srv.received if r.startswith("NOTICE")] == ["NOTICE Bot :\u0001VERSION VELA 0.1.0\u0001"]
            assert not any(r.startswith("MODE") for r in srv.received)
            first = await asyncio.wait_for(sub.get(), TIMEOUT)
            assert isinstance(first, StateEvent)
            assert first.transition.to == ConnState.CONNECTING
            sub.close()
            out = [e for e in _traffic(events) if e.origin == "console"]
            assert out[0].explanation.template_id == "explain.privmsg.out_channel"
            await c.stop()

    _run(scenario)


def test_connection_refused_is_retryable_net_connect() -> None:
    async def scenario() -> None:
        events: list[IrcEvent] = []
        # Port obtained from a server just closed: nobody listening on 127.0.0.1.
        async with FakeIrcServer() as srv:
            port = srv.port
        c = _client(_config(port, reconnect=False), events)
        c.start()
        await _until(lambda: not c.is_running)
        errors = [e.error for e in events if isinstance(e, StateEvent) and e.error is not None]
        assert errors == [ErrorCode.NET_CONNECT]
        assert c.state.value == ConnState.DISCONNECTED

    _run(scenario)
