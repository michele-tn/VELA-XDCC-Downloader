"""CONTRACTS §5 flows (port of DownloadEngineIntegrationTest.kt).

Fake IRC server and fake DCC sender on 127.0.0.1 only, no real server:
full flow, bot queue, nonexistent pack, offer timeout, retry timer
(D-034), channel error, blocked offer, unsolicited offer,
resume after interruption, rejected resume, recovery after forced shutdown,
passive DCC and DCC-NAT.
"""

from __future__ import annotations

import asyncio
import random
import socket
import threading
from collections.abc import Callable, Coroutine
from dataclasses import replace
from pathlib import Path
from typing import Any, BinaryIO

from fake_irc import FakeIrcServer, Send
from vela.core_dcc import ip
from vela.core_dcc.state_machine import DownloadState
from vela.core_dcc.validator import OfferPolicy
from vela.core_irc import ctcp
from vela.core_irc.client import IrcClient, IrcConfig
from vela.core_irc.connection_sm import ConnState, ReconnectPolicy
from vela.core_irc.message import IrcMessage
from vela.download.engine import SHUTDOWN_GRACE_S, DownloadEngine
from vela.download.model import (
    DownloadRecord,
    DownloadRequest,
    EngineConfig,
    IrcLink,
    Published,
    PublishFailed,
    PublishResult,
    SecurityNotice,
    TransitionLog,
)

LOOPBACK = ip.dotted_to_uint32("127.0.0.1")
FAST = EngineConfig(connect_timeout_ms=10_000, join_timeout_ms=2_000, offer_timeout_ms=1_500,
                    resume_timeout_ms=1_000, same_bot_delay_ms=50, retry_base_ms=60_000)
POLICY_LOCAL = OfferPolicy(allow_local_hosts=True)


def run(coro: Coroutine[Any, Any, None]) -> None:
    asyncio.run(asyncio.wait_for(coro, 30))


# -------------------------------------------------------------------- fakes


class MemoryStore:
    def __init__(self, initial: list[DownloadRecord] | None = None, yield_each_call: bool = False) -> None:
        self.rows = {r.id: r for r in initial or []}
        self.logs: list[TransitionLog] = []
        self._seq = max(self.rows, default=0)
        self._yield = yield_each_call

    async def _maybe_yield(self) -> None:
        if self._yield:
            await asyncio.sleep(0)  # suspends like a disk write

    async def create(self, record: DownloadRecord) -> int:
        await self._maybe_yield()
        self._seq += 1
        self.rows[self._seq] = replace(record, id=self._seq)
        return self._seq

    async def update(self, record: DownloadRecord) -> None:
        await self._maybe_yield()
        self.rows[record.id] = record

    async def load_all(self) -> list[DownloadRecord]:
        return list(self.rows.values())

    async def log(self, entry: TransitionLog) -> None:
        await self._maybe_yield()
        self.logs.append(entry)

    async def delete(self, download_id: int) -> None:
        self.rows.pop(download_id, None)


class DirStorage:
    def __init__(self, root: Path, dest_ready: bool = True) -> None:
        self.root = root
        self.published = root / "pub"
        self.published.mkdir(parents=True, exist_ok=True)
        self.dest_ready = dest_ready

    def _part(self, download_id: int, name: str) -> Path:
        return self.root / f"{download_id}-{name}.part"

    def free_bytes(self) -> int | None:
        return None

    def part_length(self, download_id: int, file_name: str) -> int:
        p = self._part(download_id, file_name)
        return p.stat().st_size if p.exists() else 0

    def open_part(self, download_id: int, file_name: str, offset: int) -> BinaryIO:
        p = self._part(download_id, file_name)
        fh = p.open("r+b") if p.exists() else p.open("w+b")
        fh.truncate(offset)
        fh.seek(offset)
        return fh

    def publish(self, download_id: int, file_name: str, expected_size: int | None) -> PublishResult:
        p = self._part(download_id, file_name)
        if expected_size is not None and p.stat().st_size != expected_size:
            return PublishFailed("DCC-MISMATCH", str(p.stat().st_size))
        dest = self.published / file_name
        p.replace(dest)
        return Published(str(dest))

    def delete_part(self, download_id: int, file_name: str) -> None:
        self._part(download_id, file_name).unlink(missing_ok=True)

    def destination_ready(self) -> bool:
        return self.dest_ready


class OneNetworkGateway:
    def __init__(self, port: int) -> None:
        cfg = IrcConfig("net1", "127.0.0.1", port, False, "vela", "vela_", "vela", "VELA", "VELA test",
                        join_delay_ms=10, watchdog_tick_ms=50)
        self.client = IrcClient(cfg, policy=ReconnectPolicy(50, 200, random.Random(3)))

    async def ensure_connected(self, network_id: str) -> IrcLink | None:
        self.client.start()
        await asyncio.wait_for(self.client.state.wait_for(lambda s: s is ConnState.CONNECTED), 10)
        return self.client

    def link_if_connected(self, network_id: str) -> IrcLink | None:
        return self.client if self.client.state.value is ConnState.CONNECTED else None


class NoGateway:
    async def ensure_connected(self, network_id: str) -> IrcLink | None:
        return None

    def link_if_connected(self, network_id: str) -> IrcLink | None:
        return None


def _drain_acks(c: socket.socket, close_early: bool) -> None:
    """Like a real bot it reads ACKs until the receiver closes (avoids RST with lost bytes)."""
    c.settimeout(0.3 if close_early else 5)
    try:
        while c.recv(1024):
            pass
    except (TimeoutError, OSError):
        return


def dcc_sender(data: bytes, until: int | None = None) -> socket.socket:
    """Active DCC sender on loopback: sends `data[:until]` and closes."""
    end = len(data) if until is None else until
    ss = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        try:
            c, _ = ss.accept()
        except OSError:
            return
        with c:
            c.sendall(data[:end])
            _drain_acks(c, close_early=end < len(data))

    threading.Thread(target=serve, daemon=True).start()
    return ss


def offer_line(nick: str, port: int, size: int, name: str = "file.bin") -> str:
    return f":Bot!b@h PRIVMSG {nick} :" + ctcp.encode("DCC", f"SEND {name} {LOOPBACK} {port} {size}")


def request(pack: int = 1, channel: str | None = "#bots", bot: str = "Bot") -> DownloadRequest:
    return DownloadRequest("net1", "fake", channel, bot, pack, "file.bin", None)


def make_engine(gw: Any, store: MemoryStore, storage: DirStorage, policy: OfferPolicy = POLICY_LOCAL,
                cfg: EngineConfig = FAST) -> DownloadEngine:
    return DownloadEngine(gw, storage, store, lambda: policy, config=lambda: cfg)


async def await_state(
    e: DownloadEngine, download_id: int, *states: DownloadState, timeout: float = 10
) -> DownloadRecord:
    def ok(m: dict[int, DownloadRecord]) -> bool:
        r = m.get(download_id)
        return r is not None and r.state in states

    m = await asyncio.wait_for(e.records.wait_for(ok), timeout)
    return m[download_id]


async def until(cond: Callable[[], bool], timeout: float = 5) -> None:
    async def poll() -> None:
        while not cond():
            await asyncio.sleep(0.02)

    await asyncio.wait_for(poll(), timeout)


def path_of(store: MemoryStore, download_id: int) -> list[str]:
    return [e.to_state.name for e in store.logs if e.download_id == download_id and e.to_state is not None]


# -------------------------------------------------------------------- test


def test_full_flow_join_request_offer_transfer_publish(tmp_path: Path) -> None:
    data = bytes(i % 199 for i in range(300_000))
    sender = dcc_sender(data)

    def bot(nick: str, m: IrcMessage, send: Send) -> None:
        if m.params[1] == "xdcc send #1":
            send(offer_line(nick, sender.getsockname()[1], len(data)))

    async def body() -> None:
        async with FakeIrcServer(bot) as srv:
            store, storage = MemoryStore(), DirStorage(tmp_path)
            gw = OneNetworkGateway(srv.port)
            e = make_engine(gw, store, storage)
            did = await e.enqueue(request())
            assert await e.enqueue(request()) == did, "idempotent"
            done = await await_state(e, did, DownloadState.COMPLETED, DownloadState.FAILED_FINAL)
            assert done.state is DownloadState.COMPLETED, store.logs
            assert (storage.published / "file.bin").read_bytes() == data
            assert done.error_code is None
            join = srv.received.index("JOIN #bots")
            req = srv.received.index("PRIVMSG Bot :xdcc send #1")
            assert join < req, "JOIN before the request (CONTRACTS §1)"
            assert path_of(store, did) == ["QUEUED_LOCAL", "CONNECTING", "JOINING", "REQUEST_SENT",
                                           "OFFER_RECEIVED", "TRANSFERRING", "COMPLETED"]
            await e.shutdown()
            await gw.client.stop()

    run(body())
    sender.close()


def test_bot_queue_then_offer(tmp_path: Path) -> None:
    data = bytes([3]) * 5_000
    sender = dcc_sender(data)

    def bot(nick: str, m: IrcMessage, send: Send) -> None:
        if m.params[1] == "xdcc send #2":
            send(f":Bot!b@h NOTICE {nick} :Added you to the main queue in position 2.")
            threading.Timer(0.4, lambda: send(offer_line(nick, sender.getsockname()[1], len(data)))).start()

    async def body() -> None:
        async with FakeIrcServer(bot) as srv:
            gw = OneNetworkGateway(srv.port)
            e = make_engine(gw, MemoryStore(), DirStorage(tmp_path))
            did = await e.enqueue(request(pack=2))
            q = await await_state(e, did, DownloadState.QUEUED_BOT)
            assert q.queue_position == 2
            assert (await await_state(e, did, DownloadState.COMPLETED)).state is DownloadState.COMPLETED
            await e.shutdown()
            await gw.client.stop()

    run(body())
    sender.close()


def test_invalid_pack_is_final_without_retry(tmp_path: Path) -> None:
    def bot(nick: str, m: IrcMessage, send: Send) -> None:
        send(f":Bot!b@h NOTICE {nick} :Invalid Pack Number, Try Again")

    async def body() -> None:
        async with FakeIrcServer(bot) as srv:
            gw = OneNetworkGateway(srv.port)
            e = make_engine(gw, MemoryStore(), DirStorage(tmp_path))
            did = await e.enqueue(request(pack=99))
            r = await await_state(e, did, DownloadState.FAILED_FINAL)
            assert r.error_code == "XDCC-INVALID"
            assert sum(1 for x in srv.received if x.startswith("PRIVMSG Bot :xdcc send")) == 1
            await e.shutdown()
            await gw.client.stop()

    run(body())


def test_offer_timeout_is_retryable(tmp_path: Path) -> None:
    async def body() -> None:
        async with FakeIrcServer(lambda *_: None) as srv:
            gw = OneNetworkGateway(srv.port)
            e = make_engine(gw, MemoryStore(), DirStorage(tmp_path))
            did = await e.enqueue(request(pack=3))
            r = await await_state(e, did, DownloadState.FAILED_RETRYABLE)
            assert r.error_code == "DCC-NOOFFER"
            await e.shutdown()
            await gw.client.stop()

    run(body())


def test_retry_timer_transition_runs_its_actions_with_suspending_store(tmp_path: Path) -> None:
    """D-034 regression: the expired retry timer runs the transition without cancelling itself."""

    async def body() -> None:
        async with FakeIrcServer(lambda *_: None) as srv:
            gw = OneNetworkGateway(srv.port)
            store = MemoryStore(yield_each_call=True)
            e = make_engine(gw, store, DirStorage(tmp_path), cfg=replace(FAST, offer_timeout_ms=300, retry_base_ms=100))
            await e.enqueue(request(pack=3))
            await until(lambda: srv.received.count("PRIVMSG Bot :xdcc send #3") >= 2, timeout=10)
            await e.shutdown()
            await gw.client.stop()

    run(body())


def test_channel_error_is_final(tmp_path: Path) -> None:
    async def body() -> None:
        async with FakeIrcServer(channel_errors={"#closed": "474"}) as srv:
            gw = OneNetworkGateway(srv.port)
            e = make_engine(gw, MemoryStore(), DirStorage(tmp_path))
            did = await e.enqueue(request(channel="#closed"))
            r = await await_state(e, did, DownloadState.FAILED_FINAL)
            assert r.error_code == "IRC-474"
            assert not any(x.startswith("PRIVMSG Bot") for x in srv.received)
            await e.shutdown()
            await gw.client.stop()

    run(body())


def test_loopback_offer_blocked_by_default_and_reported(tmp_path: Path) -> None:
    def bot(nick: str, m: IrcMessage, send: Send) -> None:
        send(offer_line(nick, 5000, 100))

    async def body() -> None:
        async with FakeIrcServer(bot) as srv:
            gw = OneNetworkGateway(srv.port)
            e = make_engine(gw, MemoryStore(), DirStorage(tmp_path), policy=OfferPolicy())
            notices: list[SecurityNotice] = []
            e.security.add_listener(notices.append)
            did = await e.enqueue(request())
            r = await await_state(e, did, DownloadState.FAILED_FINAL)
            assert r.error_code == "DCC-BLOCKED"
            assert notices[0].template_id == "explain.security.dcc_blocked"
            await e.shutdown()
            await gw.client.stop()

    run(body())


def test_unexpected_offer_is_never_accepted(tmp_path: Path) -> None:
    def bot(nick: str, m: IrcMessage, send: Send) -> None:
        send(f":Stranger!s@h PRIVMSG {nick} :" + ctcp.encode("DCC", f"SEND evil.exe {LOOPBACK} 5000 100"))

    async def body() -> None:
        async with FakeIrcServer(bot) as srv:
            gw = OneNetworkGateway(srv.port)
            e = make_engine(gw, MemoryStore(), DirStorage(tmp_path))
            notices: list[SecurityNotice] = []
            e.security.add_listener(notices.append)
            did = await e.enqueue(request())
            await await_state(e, did, DownloadState.FAILED_RETRYABLE)  # the real bot does not offer: timeout
            assert notices[0].template_id == "explain.security.dcc_unexpected"
            assert all(r.request.bot != "Stranger" for r in e.records.value.values())
            await e.shutdown()
            await gw.client.stop()

    run(body())


def test_resume_after_interruption_continues_from_part_offset(tmp_path: Path) -> None:
    data = bytes(i % 7 for i in range(40_000))
    first = dcc_sender(data, until=15_000)
    second = socket.create_server(("127.0.0.1", 0))
    resume_lines: list[str] = []
    state = {"offers": 0}

    def bot(nick: str, m: IrcMessage, send: Send) -> None:
        text = m.params[1]
        if text == "xdcc send #4":
            state["offers"] += 1
            port = first.getsockname()[1] if state["offers"] == 1 else second.getsockname()[1]
            send(offer_line(nick, port, len(data)))
        elif text.startswith("\x01DCC RESUME"):
            resume_lines.append(text)
            off = int(text.strip("\x01").split(" ")[-1])
            send(f":Bot!b@h PRIVMSG {nick} :" + ctcp.encode("DCC", f"ACCEPT file.bin {second.getsockname()[1]} {off}"))

    def serve_second() -> None:
        c, _ = second.accept()
        with c:
            c.sendall(data[15_000:])
            _drain_acks(c, close_early=False)

    async def body() -> None:
        async with FakeIrcServer(bot) as srv:
            gw = OneNetworkGateway(srv.port)
            storage = DirStorage(tmp_path)
            store = MemoryStore()
            e = make_engine(gw, store, storage)
            did = await e.enqueue(request(pack=4))
            paused = await await_state(e, did, DownloadState.PAUSED_NETWORK)
            assert paused.offset == 15_000
            # The resume requests the pack again: the bot offers the second port and accepts the RESUME there.
            threading.Thread(target=serve_second, daemon=True).start()
            await e.resume(did)
            done = await await_state(e, did, DownloadState.COMPLETED, DownloadState.FAILED_RETRYABLE,
                                     DownloadState.FAILED_FINAL)
            assert done.state is DownloadState.COMPLETED, store.logs
            assert resume_lines and resume_lines[0].endswith(" 15000\x01")
            assert (storage.published / "file.bin").read_bytes() == data
            await e.shutdown()
            await gw.client.stop()

    run(body())
    first.close()
    second.close()


def test_resume_rejected_keeps_part_and_asks_user(tmp_path: Path) -> None:
    data = bytes([5]) * 20_000
    first = dcc_sender(data, until=8_000)

    def bot(nick: str, m: IrcMessage, send: Send) -> None:
        if m.params[1] == "xdcc send #5":
            send(offer_line(nick, first.getsockname()[1], len(data)))
        # On DCC RESUME the bot does not reply: refusal by timeout.

    async def body() -> None:
        async with FakeIrcServer(bot) as srv:
            gw = OneNetworkGateway(srv.port)
            storage = DirStorage(tmp_path)
            e = make_engine(gw, MemoryStore(), storage)
            did = await e.enqueue(request(pack=5))
            await await_state(e, did, DownloadState.PAUSED_NETWORK)
            await e.resume(did)
            r = await await_state(e, did, DownloadState.FAILED_RETRYABLE)
            assert r.error_code == "DCC-RESUME"
            assert storage.part_length(did, "file.bin") == 8_000, "the .part must never be silently truncated"
            await e.shutdown()
            await gw.client.stop()

    run(body())
    first.close()


def test_process_kill_recovery_moves_transfer_to_paused_network(tmp_path: Path) -> None:
    async def body() -> None:
        rec = DownloadRecord(7, request(), DownloadState.TRANSFERRING, "file.bin", 100, 40,
                             None, None, None, 0, 1, 1)
        store = MemoryStore([rec, replace(rec, id=8, state=DownloadState.JOINING, request=request(pack=9))])
        e = make_engine(NoGateway(), store, DirStorage(tmp_path), cfg=replace(FAST, max_active=0))
        await e.restore()
        assert e.records.value[7].state is DownloadState.PAUSED_NETWORK
        assert e.records.value[7].offset == 40
        assert e.records.value[8].state is DownloadState.QUEUED_LOCAL
        await e.shutdown()

    run(body())


def test_passive_dcc_opens_port_and_receives_from_the_bot(tmp_path: Path) -> None:
    data = bytes(i % 31 for i in range(50_000))
    seen_tokens: list[str] = []

    def connect_and_send(port: int) -> None:
        with socket.create_connection(("127.0.0.1", port)) as c:
            c.sendall(data)
            _drain_acks(c, close_early=False)

    def bot(nick: str, m: IrcMessage, send: Send) -> None:
        text = m.params[1]
        if text == "xdcc send #6":
            send(f":Bot!b@h PRIVMSG {nick} :" + ctcp.encode("DCC", f"SEND file.bin {LOOPBACK} 0 {len(data)} tok42"))
        elif text.startswith("\x01DCC SEND"):
            parts = text.strip("\x01").split(" ")
            seen_tokens.append(parts[-1])
            threading.Thread(target=connect_and_send, args=(int(parts[4]),), daemon=True).start()

    async def body() -> None:
        async with FakeIrcServer(bot) as srv:
            gw = OneNetworkGateway(srv.port)
            storage = DirStorage(tmp_path)
            e = make_engine(gw, MemoryStore(), storage)
            did = await e.enqueue(request(pack=6))
            done = await await_state(e, did, DownloadState.COMPLETED, DownloadState.FAILED_FINAL,
                                     DownloadState.PAUSED_NETWORK)
            assert done.state is DownloadState.COMPLETED, done.error_code
            assert seen_tokens == ["tok42"]
            assert (storage.published / "file.bin").read_bytes() == data
            await e.shutdown()
            await gw.client.stop()

    run(body())


def test_passive_dcc_from_private_address_fails_with_nat_error(tmp_path: Path) -> None:
    def bot(nick: str, m: IrcMessage, send: Send) -> None:
        if m.params[1] == "xdcc send #7":
            send(f":Bot!b@h PRIVMSG {nick} :" + ctcp.encode("DCC", f"SEND file.bin {LOOPBACK} 0 100 t1"))

    async def body() -> None:
        async with FakeIrcServer(bot) as srv:
            gw = OneNetworkGateway(srv.port)
            # Default policy: the local address (loopback) is not reachable from the Internet.
            e = make_engine(gw, MemoryStore(), DirStorage(tmp_path), policy=OfferPolicy())
            did = await e.enqueue(request(pack=7))
            r = await await_state(e, did, DownloadState.FAILED_FINAL)
            assert r.error_code == "DCC-NAT"
            assert not any("\x01DCC SEND" in x for x in srv.received)
            await e.shutdown()
            await gw.client.stop()

    run(body())


def test_unexpected_offer_waits_for_user_and_can_be_accepted(tmp_path: Path) -> None:
    data = bytes([9]) * 4_000
    sender = dcc_sender(data)

    def bot(nick: str, m: IrcMessage, send: Send) -> None:
        if m.params[1] == "hello":
            send(f":Gift!g@h PRIVMSG {nick} :"
                 + ctcp.encode("DCC", f"SEND gift.bin {LOOPBACK} {sender.getsockname()[1]} {len(data)}"))

    async def body() -> None:
        async with FakeIrcServer(bot) as srv:
            gw = OneNetworkGateway(srv.port)
            storage = DirStorage(tmp_path)
            e = make_engine(gw, MemoryStore(), storage)
            link = await gw.ensure_connected("net1")
            assert link is not None
            # The engine listens to the network only after the first download: activate it with any request.
            await e.enqueue(request(pack=50, bot="Other", channel=None))
            await until(lambda: any(x.startswith("PRIVMSG Other") for x in srv.received))
            await link.send_raw("PRIVMSG Gift :hello", "test")
            offers = await asyncio.wait_for(e.unexpected_offers.wait_for(lambda t: len(t) > 0), 5)
            assert offers[0].nick == "Gift"
            assert all(r.request.bot != "Gift" for r in e.records.value.values()), "never accepted on its own"
            did = await e.accept_unexpected(offers[0].id, "fake")
            assert did is not None
            done = await await_state(e, did, DownloadState.COMPLETED, DownloadState.FAILED_FINAL)
            assert done.state is DownloadState.COMPLETED
            assert (storage.published / "gift.bin").read_bytes() == data
            assert e.unexpected_offers.value == ()
            await e.remove(did)
            assert did not in e.records.value
            await e.shutdown()
            await gw.client.stop()

    run(body())
    sender.close()


class HangingGateway:
    """The connection never arrives (unresponsive server): the job stays waiting."""

    def __init__(self) -> None:
        self.waiting = asyncio.Event()

    async def ensure_connected(self, network_id: str) -> IrcLink | None:
        self.waiting.set()
        await asyncio.Event().wait()
        return None

    def link_if_connected(self, network_id: str) -> IrcLink | None:
        return None


def test_shutdown_is_bounded_when_a_download_waits_for_the_connection(tmp_path: Path) -> None:
    """App shutdown with a download stuck on the connection: within the grace period, record persisted."""

    async def body() -> None:
        gw = HangingGateway()
        store = MemoryStore()
        e = make_engine(gw, store, DirStorage(tmp_path))
        rid = await e.enqueue(request())
        await asyncio.wait_for(gw.waiting.wait(), 5)
        loop = asyncio.get_running_loop()
        started = loop.time()
        await asyncio.wait_for(e.shutdown(), SHUTDOWN_GRACE_S + 3)
        assert loop.time() - started < SHUTDOWN_GRACE_S + 1
        assert not e.records.value[rid].state.terminal  # at restart `restore` puts it back in the queue

    run(body())
