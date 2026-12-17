"""Line-based channel to an IRC server on `asyncio` (TCP or TLS).

With TLS, certificate verification uses the system trust store via
`ssl.create_default_context()`, which enables `CERT_REQUIRED` and host name
verification (`check_hostname`); the expected name is passed as
`server_hostname`.
"""

from __future__ import annotations

import asyncio
import socket
import ssl
from typing import Protocol

# Defensive limit: 8191 bytes of tags + 512 of message (IRCv3 message-tags).
MAX_LINE = 8191 + 512
_READ_CHUNK = 4096


class IrcTransport(Protocol):
    """Line-based channel. Operations are coroutines: they never block the loop."""

    async def read_line(self) -> bytes | None:
        """Reads a line without CR/LF; None at end of stream."""
        ...

    async def write_line(self, line: str) -> None: ...

    def close(self) -> None:
        """Closes the channel; a read in progress ends with end of stream or OSError."""
        ...

    @property
    def local_address(self) -> str | None:
        """Local IP address of the connection (needed by passive DCC); None if unknown."""
        ...


class TransportFactory(Protocol):
    async def open(self, host: str, port: int, tls: bool, connect_timeout_ms: int) -> IrcTransport:
        """Opens the channel. Raises OSError (including ssl.SSLError, socket.gaierror, TimeoutError)."""
        ...


class StreamTransport:
    """Transport over `asyncio.StreamReader`/`StreamWriter`."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer
        self._buf = bytearray()
        sockname = writer.get_extra_info("sockname")
        self._local: str | None = str(sockname[0]) if isinstance(sockname, tuple) and sockname else None

    @property
    def local_address(self) -> str | None:
        return self._local

    async def read_line(self) -> bytes | None:
        line = bytearray()
        while True:
            idx = self._buf.find(b"\n")
            if idx >= 0:
                _append_bounded(line, self._buf[:idx])
                del self._buf[: idx + 1]
                if line and line[-1] == 0x0D:
                    del line[-1]
                return bytes(line)
            _append_bounded(line, self._buf)
            self._buf.clear()
            data = await self._reader.read(_READ_CHUNK)
            if not data:
                return bytes(line) if line else None
            self._buf.extend(data)

    async def write_line(self, line: str) -> None:
        self._writer.write((line + "\r\n").encode("utf-8"))
        await self._writer.drain()

    def close(self) -> None:
        # Idempotent: StreamWriter.close() on an already closed transport does nothing.
        self._writer.close()


def _append_bounded(line: bytearray, chunk: bytes | bytearray) -> None:
    """Queues up to MAX_LINE bytes: the excess of an overlong line is discarded."""
    room = MAX_LINE - len(line)
    if room > 0:
        line.extend(chunk[:room])


class StreamTransportFactory:
    """Opens TCP/TLS connections with `asyncio.open_connection`."""

    def __init__(self, ssl_context: ssl.SSLContext | None = None) -> None:
        self._ssl_context = ssl_context

    async def open(self, host: str, port: int, tls: bool, connect_timeout_ms: int) -> IrcTransport:
        timeout = connect_timeout_ms / 1000.0
        if tls:
            ctx = self._ssl_context if self._ssl_context is not None else ssl.create_default_context()
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, ssl=ctx, server_hostname=host, ssl_handshake_timeout=timeout),
                timeout,
            )
        else:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        sock = writer.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return StreamTransport(reader, writer)
