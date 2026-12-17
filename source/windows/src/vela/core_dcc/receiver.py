"""Active and passive DCC SEND receive (port of `DccReceiver.kt`).

Implementation choice: **blocking** sockets to be run on an I/O thread
(`asyncio.to_thread(...)` or a dedicated engine thread), instead of
`asyncio` streams. Reasons:

- the sink is a binary file supplied by the caller and its `write` calls are
  blocking anyway (disk, removable drive): with asyncio streams every block
  would have to be handed to an executor, with more complexity and
  no gain;
- it is the same structure as Kotlin (blocking read with inactivity
  timeout, ACK after every block), hence the same result semantics;
- pause/cancel: the `cancelled` flag is checked at every block and
  the handle passed to `on_connected` can be closed from another thread to
  immediately unblock a pending `recv`/`accept` (shutdown + close: works
  on both Windows and POSIX).

A single writer per `.part` (CONTRACTS §3): the sink belongs to the
caller, is already positioned at the resume offset and is not closed here.
"""

from __future__ import annotations

import contextlib
import socket
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from vela.core_dcc import ack
from vela.core_dcc.address_policy import IPAddress
from vela.core_dcc.errors import DccError


class BinarySink(Protocol):
    """Byte destination: buffered binary stream (`wb`/`r+b` file, `io.BytesIO`)."""

    def write(self, data: bytes, /) -> int | None: ...


class Closeable(Protocol):
    """Object closable from another thread to interrupt a wait (pause/cancel)."""

    def close(self) -> None: ...


#: Opens the TCP connection to the sender: (validated address, port, timeout in seconds).
DccSocketFactory = Callable[[IPAddress, int, float], socket.socket]


def plain_socket_factory(address: IPAddress, port: int, timeout_s: float) -> socket.socket:
    """Direct TCP connection to the already validated IP (literal: no DNS query)."""
    return socket.create_connection((str(address), port), timeout=timeout_s)


@dataclass(frozen=True)
class ReceiverConfig:
    """Receive parameters (same defaults as Android)."""

    connect_timeout_ms: int = 30_000
    inactivity_timeout_ms: int = 60_000
    #: Standard ACKs enabled; "turbo" = False (no ACK-less mode).
    send_acks: bool = True
    buffer_size: int = 64 * 1024


@dataclass(frozen=True)
class Completed:
    """Transfer completed; `verified` = the expected size was known and matches."""

    position: int
    verified: bool


@dataclass(frozen=True)
class Interrupted:
    """Transfer interrupted at the given position (the `.part` stays valid up to there)."""

    position: int
    error: DccError


@dataclass(frozen=True)
class Cancelled:
    """Transfer stopped by the caller (pause/cancel) at the given position."""

    position: int


ReceiveResult = Completed | Interrupted | Cancelled


class SocketHandle:
    """Handle passed to `on_connected`: `close()` immediately unblocks a blocked `recv`/`accept`.

    `shutdown` before `close` because on POSIX `close` alone from another
    thread does not wake a blocking call; on Windows `close` is enough.
    Idempotent and safe from any thread.
    """

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            # The socket may already be closed or never connected (ENOTCONN): the goal, closing it, is achieved.
            with contextlib.suppress(OSError):
                self._sock.shutdown(socket.SHUT_RDWR)
            self._sock.close()


def _ignore_progress(_position: int) -> None:
    """Default progress callback: no action."""


def _ignore_connected(_handle: Closeable) -> None:
    """Default connection callback: no action."""


class DccReceiver:
    """DCC SEND receiver. Blocking: must be run on an I/O thread."""

    def __init__(
        self,
        sockets: DccSocketFactory = plain_socket_factory,
        config: ReceiverConfig | None = None,
    ) -> None:
        self._sockets = sockets
        self._config = config if config is not None else ReceiverConfig()

    def receive(
        self,
        address: IPAddress,
        port: int,
        offset: int,
        expected_size: int | None,
        sink: BinarySink,
        *,
        on_progress: Callable[[int], None] = _ignore_progress,
        cancelled: Callable[[], bool] = lambda: False,
        on_connected: Callable[[Closeable], None] = _ignore_connected,
        cfg: ReceiverConfig | None = None,
    ) -> ReceiveResult:
        """Active DCC: connects to the `address`:`port` given by the bot (already validated).

        Bytes are written to `sink` starting at `offset` (the caller
        has already positioned the partial file); after every block the 32-bit
        ACK with the absolute position is sent (`ack.encode`, modulo 2^32).
        """
        c = cfg if cfg is not None else self._config
        try:
            sock = self._sockets(address, port, c.connect_timeout_ms / 1000)
        except OSError:
            # Refused, unreachable or connection timeout (TimeoutError is an OSError).
            return Interrupted(offset, DccError.CONNECT)
        on_connected(SocketHandle(sock))
        return _transfer(sock, offset, expected_size, sink, on_progress=on_progress, cancelled=cancelled, cfg=c)

    def receive_passive(
        self,
        listener: socket.socket,
        accept_timeout_ms: int,
        offset: int,
        expected_size: int | None,
        sink: BinarySink,
        *,
        on_progress: Callable[[int], None] = _ignore_progress,
        cancelled: Callable[[], bool] = lambda: False,
        on_connected: Callable[[Closeable], None] = _ignore_connected,
        cfg: ReceiverConfig | None = None,
    ) -> ReceiveResult:
        """Passive/reverse DCC: `listener` is already open and communicated to the bot.

        Waits for a single connection within `accept_timeout_ms`. If the bot
        does not arrive the error is `DccError.NAT`: the typical case is an
        address not reachable from the Internet. The listener is always
        closed.
        """
        c = cfg if cfg is not None else self._config
        on_connected(SocketHandle(listener))
        try:
            listener.settimeout(accept_timeout_ms / 1000)
            sock, _peer = listener.accept()
        except TimeoutError:
            return Interrupted(offset, DccError.NAT)
        except OSError:
            # Listener closed by us (pause/cancel) or network error.
            return Cancelled(offset) if cancelled() else Interrupted(offset, DccError.NAT)
        finally:
            listener.close()
        on_connected(SocketHandle(sock))
        return _transfer(sock, offset, expected_size, sink, on_progress=on_progress, cancelled=cancelled, cfg=c)


def _transfer(
    sock: socket.socket,
    offset: int,
    expected_size: int | None,
    sink: BinarySink,
    *,
    on_progress: Callable[[int], None],
    cancelled: Callable[[], bool],
    cfg: ReceiverConfig,
) -> ReceiveResult:
    position = offset
    with sock:
        try:
            sock.settimeout(cfg.inactivity_timeout_ms / 1000)
        except OSError:
            # Socket already closed by another thread before starting.
            return Cancelled(position) if cancelled() else Interrupted(position, DccError.CLOSED)
        while True:
            if cancelled():
                return Cancelled(position)
            if expected_size is not None and position >= expected_size:
                break
            try:
                data = sock.recv(cfg.buffer_size)
            except TimeoutError:
                return Interrupted(position, DccError.TIMEOUT)
            except OSError:
                # Socket closed by us for pause/cancel or by the sender (reset).
                return Cancelled(position) if cancelled() else Interrupted(position, DccError.CLOSED)
            if not data:
                break
            # Never beyond the declared size: excess bytes are discarded.
            if expected_size is not None and len(data) > expected_size - position:
                data = data[: expected_size - position]
            try:
                sink.write(data)
            except OSError:
                return Interrupted(position, DccError.WRITE)
            position += len(data)
            on_progress(position)
            if cfg.send_acks:
                try:
                    sock.sendall(ack.encode(position))
                except OSError:
                    # The sender may close right after the last block: the byte count decides.
                    # If instead we closed the socket (pause/cancel) the outcome is Cancelled,
                    # as for reading (intended difference from Kotlin, which always gives CLOSED here).
                    if expected_size is None or position < expected_size:
                        return Cancelled(position) if cancelled() else Interrupted(position, DccError.CLOSED)
    if expected_size is None:
        return Completed(position, verified=False)
    if position == expected_size:
        return Completed(position, verified=True)
    return Interrupted(position, DccError.CLOSED)


def open_listener(port_min: int, port_max: int, host: str = "") -> socket.socket | None:
    """Opens a TCP listening port in the range `port_min`..`port_max`.

    Returns None if no port is free. Empty `host` = all IPv4
    interfaces, like Kotlin's `ServerSocket(port)` for the IPv4 case
    (the only one communicable in the integer format of passive DCC). On Windows
    `SO_EXCLUSIVEADDRUSE` is used so that no other process can bind
    the same port; never `SO_REUSEADDR`, which on Windows would allow it.
    """
    for port in range(port_min, port_max + 1):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform == "win32":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((host, port))
            sock.listen(1)
        except OSError:
            sock.close()
            continue  # port in use: try the next one
        return sock
    return None
