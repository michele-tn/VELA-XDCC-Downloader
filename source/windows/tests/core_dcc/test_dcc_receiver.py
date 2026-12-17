"""DCC receiver on loopback (port of the network part of `DccEngineUnitTest.kt`).

No real server: the fake sender is a thread on 127.0.0.1. Like a real bot it
reads ACKs until the receiver closes before closing itself:
closing with unread data would cause a TCP RST that may discard bytes
not yet delivered (see `drainAcks` in `DownloadEngineIntegrationTest.kt`).
"""

from __future__ import annotations

import io
import socket
import threading
import time
from dataclasses import dataclass, field
from ipaddress import IPv4Address

from vela.core_dcc import ack
from vela.core_dcc.errors import DccError
from vela.core_dcc.receiver import (
    Cancelled,
    Closeable,
    Completed,
    DccReceiver,
    Interrupted,
    ReceiverConfig,
    open_listener,
)

LOOPBACK = IPv4Address("127.0.0.1")
PASSIVE_RANGE = (49_152, 49_250)


@dataclass
class FakeSender:
    """Fake DCC sender: sends the data, then collects the ACKs."""

    port: int
    thread: threading.Thread
    acks: list[int] = field(default_factory=list)
    release: threading.Event = field(default_factory=threading.Event)


def _drain_acks(conn: socket.socket, acks: list[int], stop_at: int | None, timeout_s: float) -> None:
    """Reads 4-byte ACKs until the receiver closes or, with `stop_at`, until that position arrives."""
    conn.settimeout(timeout_s)
    pending = b""
    try:
        while True:
            chunk = conn.recv(1024)
            if not chunk:
                return
            pending += chunk
            while len(pending) >= 4:
                acks.append(ack.decode(pending[:4]))
                pending = pending[4:]
            if stop_at is not None and acks and acks[-1] >= stop_at:
                return
    except TimeoutError:
        return


def fake_sender(
    data: bytes,
    close_after: int | None = None,
    hold: bool = False,
    drain_timeout_s: float = 5.0,
) -> FakeSender:
    """Starts the sender on loopback.

    `close_after`: sends only the first N bytes and closes after receiving their ACK
    (interruption). `hold`: after sending it stays silent until `release` is
    set (inactivity timeout).
    """
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]
    acks: list[int] = []
    release = threading.Event()

    def run() -> None:
        with server:
            server.settimeout(10)
            conn, _ = server.accept()
        with conn:
            payload = data if close_after is None else data[:close_after]
            try:
                conn.sendall(payload)
            except ConnectionError:
                return  # the receiver closed first (excess data discarded)
            if hold:
                release.wait(10)
                return
            stop_at = None if close_after is None else close_after
            _drain_acks(conn, acks, stop_at, drain_timeout_s)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return FakeSender(port, t, acks, release)


def test_receiver_completes_and_acks_position() -> None:
    data = bytes(i % 251 for i in range(200_000))
    s = fake_sender(data)
    out = io.BytesIO()
    progress: list[int] = []
    r = DccReceiver(config=ReceiverConfig(buffer_size=8192)).receive(
        LOOPBACK, s.port, 0, len(data), out, on_progress=progress.append, cancelled=lambda: False
    )
    s.thread.join(5)
    assert r == Completed(len(data), verified=True)
    assert out.getvalue() == data
    assert progress[-1] == len(data)
    assert s.acks and s.acks[-1] == len(data)
    assert s.acks == sorted(s.acks)


def test_receiver_reports_interruption_with_position() -> None:
    data = b"\x01" * 10_000
    s = fake_sender(data, close_after=4_000)
    out = io.BytesIO()
    r = DccReceiver().receive(LOOPBACK, s.port, 0, len(data), out)
    s.thread.join(5)
    assert r == Interrupted(4_000, DccError.CLOSED)
    assert out.getvalue() == data[:4_000]


def test_resume_offset_is_added_to_position_and_acks() -> None:
    rest = b"\x02" * 1_000
    s = fake_sender(rest)
    out = io.BytesIO()
    r = DccReceiver().receive(LOOPBACK, s.port, 5_000, 6_000, out)
    s.thread.join(5)
    assert r == Completed(6_000, verified=True)
    assert out.getvalue() == rest  # the sink receives only the new bytes, already positioned by the caller
    assert s.acks[-1] == 6_000  # ACK with the absolute position


def test_excess_bytes_are_never_written_beyond_declared_size() -> None:
    data = b"\x03" * 1_500
    s = fake_sender(data)
    out = io.BytesIO()
    r = DccReceiver().receive(LOOPBACK, s.port, 0, 1_000, out)
    s.thread.join(5)
    assert r == Completed(1_000, verified=True)
    assert out.getvalue() == data[:1_000]


def test_unknown_size_completes_unverified_in_turbo_mode() -> None:
    data = b"\x04" * 30_000
    # Without ACK or size the end is the sender closing: the fake bot closes right after sending.
    s = fake_sender(data, drain_timeout_s=0.2)
    out = io.BytesIO()
    r = DccReceiver().receive(LOOPBACK, s.port, 0, None, out, cfg=ReceiverConfig(send_acks=False))
    s.thread.join(5)
    assert r == Completed(30_000, verified=False)
    assert out.getvalue() == data
    assert s.acks == []  # turbo: no ACK sent


def test_inactivity_timeout_reports_position() -> None:
    data = b"\x05" * 2_000
    s = fake_sender(data + b"\x00" * 8_000, close_after=2_000, hold=True)
    out = io.BytesIO()
    started = time.monotonic()
    r = DccReceiver().receive(LOOPBACK, s.port, 0, 10_000, out, cfg=ReceiverConfig(inactivity_timeout_ms=300))
    elapsed = time.monotonic() - started
    s.release.set()
    s.thread.join(5)
    assert r == Interrupted(2_000, DccError.TIMEOUT)
    assert elapsed < 5


def test_connect_failure_keeps_offset() -> None:
    # Port closed on loopback: connection refused, no byte lost.
    probe = socket.create_server(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    r = DccReceiver().receive(LOOPBACK, port, 123, 1_000, io.BytesIO(), cfg=ReceiverConfig(connect_timeout_ms=500))
    assert r == Interrupted(123, DccError.CONNECT)


def test_connect_timeout_from_factory_is_connect_error() -> None:
    seen: list[float] = []

    def slow(_a: object, _p: int, timeout_s: float) -> socket.socket:
        seen.append(timeout_s)
        raise TimeoutError("timed out")

    r = DccReceiver(sockets=slow, config=ReceiverConfig(connect_timeout_ms=1_500)).receive(
        LOOPBACK, 5000, 0, 10, io.BytesIO()
    )
    assert r == Interrupted(0, DccError.CONNECT)
    assert seen == [1.5]


def test_write_error_is_reported() -> None:
    class FullDisk:
        def write(self, data: bytes, /) -> int:
            raise OSError(28, "No space left on device")

    s = fake_sender(b"\x06" * 1_000)
    r = DccReceiver().receive(LOOPBACK, s.port, 0, 1_000, FullDisk())
    s.thread.join(5)
    assert r == Interrupted(0, DccError.WRITE)


def test_stop_flag_cancels_with_position() -> None:
    data = b"\x07" * 10_000
    s = fake_sender(data, close_after=3_000, hold=True)
    out = io.BytesIO()
    stop = threading.Event()

    def on_progress(pos: int) -> None:
        if pos >= 3_000:
            stop.set()

    r = DccReceiver().receive(LOOPBACK, s.port, 0, len(data), out, on_progress=on_progress, cancelled=stop.is_set)
    s.release.set()
    s.thread.join(5)
    assert r == Cancelled(3_000)


def test_closing_handle_from_another_thread_unblocks_recv() -> None:
    s = fake_sender(b"\x08" * 1_000, close_after=1_000, hold=True)
    handles: list[Closeable] = []
    stop = threading.Event()
    progressed = threading.Event()

    def pause_later() -> None:
        progressed.wait(5)
        stop.set()
        handles[0].close()

    threading.Thread(target=pause_later, daemon=True).start()
    def on_progress(pos: int) -> None:
        if pos >= 1_000:
            progressed.set()

    r = DccReceiver().receive(
        LOOPBACK,
        s.port,
        0,
        5_000,
        io.BytesIO(),
        on_progress=on_progress,
        cancelled=stop.is_set,
        on_connected=handles.append,
    )
    s.release.set()
    s.thread.join(5)
    assert r == Cancelled(1_000)


def test_passive_receiver_accepts_the_bot_and_reports_nat_on_timeout() -> None:
    data = bytes(i % 13 for i in range(20_000))
    listener = open_listener(*PASSIVE_RANGE, host="127.0.0.1")
    assert listener is not None, "no free port"
    port = listener.getsockname()[1]
    assert PASSIVE_RANGE[0] <= port <= PASSIVE_RANGE[1]

    def bot() -> None:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
            c.sendall(data)
            _drain_acks(c, [], None, 2.0)

    sender = threading.Thread(target=bot, daemon=True)
    sender.start()
    out = io.BytesIO()
    r = DccReceiver().receive_passive(listener, 5_000, 0, len(data), out)
    sender.join(5)
    assert r == Completed(len(data), verified=True)
    assert out.getvalue() == data
    assert listener.fileno() == -1, "listener closed after accept"

    # Nobody connects: NAT error, never an endless wait.
    lonely = open_listener(*PASSIVE_RANGE, host="127.0.0.1")
    assert lonely is not None, "no free port"
    t = DccReceiver().receive_passive(lonely, 300, 10, 100, io.BytesIO())
    assert t == Interrupted(10, DccError.NAT)
    assert lonely.fileno() == -1


def test_open_listener_skips_busy_ports() -> None:
    first = open_listener(*PASSIVE_RANGE, host="127.0.0.1")
    assert first is not None
    try:
        busy = first.getsockname()[1]
        second = open_listener(busy, busy + 5, host="127.0.0.1")
        assert second is not None
        try:
            assert second.getsockname()[1] != busy
        finally:
            second.close()
        assert open_listener(busy, busy, host="127.0.0.1") is None
    finally:
        first.close()
