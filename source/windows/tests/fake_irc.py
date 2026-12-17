"""Fake IRC server on 127.0.0.1 shared by the tests (no real server contacted)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from vela.core_irc import parser
from vela.core_irc.message import IrcMessage

Send = Callable[[str], None]
Bot = Callable[[str, IrcMessage, Send], None]


class FakeIrcServer:
    """Minimal RFC 2812 script: registration, JOIN (with channel errors), PING; `bot` receives the PRIVMSGs."""

    def __init__(self, bot: Bot | None = None, channel_errors: dict[str, str] | None = None) -> None:
        self.bot = bot
        self.channel_errors = channel_errors or {}
        self.received: list[str] = []
        self._server: asyncio.Server | None = None
        self._writers: list[asyncio.StreamWriter] = []

    @property
    def port(self) -> int:
        assert self._server is not None
        p: int = self._server.sockets[0].getsockname()[1]
        return p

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
        loop = asyncio.get_running_loop()

        def send(line: str) -> None:  # also callable from other threads
            loop.call_soon_threadsafe(writer.write, (line + "\r\n").encode())

        nick = "?"
        registered = False
        try:
            while raw := await reader.readline():
                line = raw.decode().rstrip("\r\n")
                self.received.append(line)
                m = parser.parse(line)
                if m is None:
                    continue
                p = m.params
                if m.command == "CAP" and p[0] == "LS":
                    send(":fake.server CAP * LS :multi-prefix")
                elif m.command == "NICK":
                    nick = p[0]
                elif m.command == "USER" and not registered:
                    registered = True
                    send(f":fake.server 001 {nick} :Welcome {nick}")
                elif m.command == "JOIN":
                    code = self.channel_errors.get(p[0])
                    send(f":fake.server {code} {nick} {p[0]} :Cannot join" if code else f":{nick}!u@h JOIN {p[0]}")
                elif m.command == "PING":
                    send(f":fake.server PONG fake.server :{p[-1]}")
                elif m.command == "PRIVMSG" and self.bot is not None:
                    self.bot(nick, m, send)
                elif m.command == "QUIT":
                    break
                await writer.drain()
        except ConnectionError:
            pass  # closed by the client: expected end of session
        finally:
            writer.close()
