"""Download engine (port of `DownloadEngine.kt`, CONTRACTS §1, §9, §15).

The only component that mutates download state. UI and services send
commands (`enqueue`, `pause`, `resume`, `cancel`, `retry`…); the engine
applies the `core_dcc` state machine, records every transition,
persists only on state changes and publishes volatile progress.

Constraints: at most `max_active` active downloads, one per bot, minimum
delay between requests to the same bot, a single active request per
(network, bot, pack). Everything runs on the network asyncio loop; the DCC
receiver (blocking) runs in a thread via `asyncio.to_thread` and progress
returns to the loop with `call_soon_threadsafe`, at most every 500 ms (≤ 5/s).
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field, replace
from typing import Any, BinaryIO

from vela.core_dcc import address_policy, ip
from vela.core_dcc import messages as dcc_messages
from vela.core_dcc.errors import DccError
from vela.core_dcc.filenames import sanitize
from vela.core_dcc.receiver import (
    Cancelled,
    Closeable,
    Completed,
    DccReceiver,
    Interrupted,
    ReceiverConfig,
    ReceiveResult,
    open_listener,
)
from vela.core_dcc.state_machine import (
    DownloadAction,
    DownloadContext,
    DownloadEvent,
    DownloadState,
    next_transition,
)
from vela.core_dcc.validator import OfferAccept, OfferAcceptPassive, OfferPolicy, OfferReject, OfferVerdict, validate
from vela.core_irc import ctcp
from vela.core_irc.client import StateEvent, TrafficEvent
from vela.core_irc.connection_sm import ConnState
from vela.core_irc.explainer import Direction
from vela.core_irc.flow import EventStream, StateValue
from vela.core_irc.message import IrcMessage
from vela.core_irc.xdcc import XdccAlreadyQueued, XdccInvalidPack, XdccQueued, classify_reply
from vela.download.model import (
    DownloadProgress,
    DownloadRecord,
    DownloadRequest,
    DownloadStore,
    EngineConfig,
    IrcLink,
    NetworkGateway,
    PartStorage,
    Published,
    PublishFailed,
    SecurityNotice,
    TransitionLog,
    UnexpectedOffer,
)

log = logging.getLogger(__name__)

MAX_UNEXPECTED = 20
PROGRESS_INTERVAL_MS = 500
SHUTDOWN_GRACE_S = 2.0
"""Maximum wait for running jobs at shutdown; then they are cancelled (state stays on disk, `restore`)."""

_ACTIVE = frozenset({
    DownloadState.CONNECTING, DownloadState.JOINING, DownloadState.REQUEST_SENT, DownloadState.QUEUED_BOT,
    DownloadState.OFFER_RECEIVED, DownloadState.TRANSFERRING, DownloadState.WAITING_RESUME,
})
_EXPECTING = frozenset({DownloadState.REQUEST_SENT, DownloadState.QUEUED_BOT, DownloadState.WAITING_RESUME})
_DISCONNECT_AFFECTED = frozenset({
    DownloadState.JOINING, DownloadState.REQUEST_SENT, DownloadState.QUEUED_BOT, DownloadState.WAITING_RESUME,
})

Mutate = Callable[[DownloadRecord], DownloadRecord]


def _same(r: DownloadRecord) -> DownloadRecord:
    return r


def _clear_error(r: DownloadRecord) -> DownloadRecord:
    return replace(r, error_code=None, error_detail=None)


def _next_attempt(r: DownloadRecord) -> DownloadRecord:
    return replace(r, attempts=r.attempts + 1)


def _error(code: str) -> Mutate:
    return lambda r: replace(r, error_code=code)


def wall_clock_ms() -> int:
    return time.time_ns() // 1_000_000


@dataclass
class _Runtime:
    offer: dcc_messages.Send | None = None
    address: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    timer: asyncio.Task[None] | None = None
    work: asyncio.Task[None] | None = None
    stop_transfer: bool = False  # read by the receiver thread
    socket: Closeable | None = None
    delete_part_on_cancel: bool = False
    passive_token: str | None = None


@dataclass(frozen=True)
class _Pending:
    id: int
    event: DownloadEvent
    note: str | None
    mutate: Mutate = field(default=_same)


def _quoted(name: str) -> str:
    return f'"{name}"' if " " in name else name


def _describe(o: dcc_messages.Send) -> str:
    return f"DCC SEND {o.filename} {o.host.address} {o.port} {o.size if o.size is not None else '?'}"


def _bot_key(r: DownloadRequest) -> str:
    return f"{r.network_id}|{r.bot.lower()}"


class DownloadEngine:
    def __init__(
        self,
        gateway: NetworkGateway,
        storage: PartStorage,
        store: DownloadStore,
        offer_policy: Callable[[], OfferPolicy],
        *,
        receiver: DccReceiver | None = None,
        config: Callable[[], EngineConfig] = EngineConfig,
        clock: Callable[[], int] = wall_clock_ms,
    ) -> None:
        self._gateway = gateway
        self._storage = storage
        self._store = store
        self._offer_policy = offer_policy
        self._receiver = receiver or DccReceiver()
        self._config = config
        self._clock = clock
        self._lock = asyncio.Lock()
        self.records: StateValue[dict[int, DownloadRecord]] = StateValue({})
        self.progress: StateValue[dict[int, DownloadProgress]] = StateValue({})
        self.security: EventStream[SecurityNotice] = EventStream()
        self.unexpected_offers: StateValue[tuple[UnexpectedOffer, ...]] = StateValue(())
        self._unexpected_raw: dict[int, dcc_messages.Send] = {}
        self._unexpected_seq = 0
        self._runtime: dict[int, _Runtime] = {}
        self._watchers: dict[str, asyncio.Task[None]] = {}
        self._last_request_at: dict[str, int] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def cfg(self) -> EngineConfig:
        return self._config()

    def _rt(self, download_id: int) -> _Runtime:
        return self._runtime.setdefault(download_id, _Runtime())

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("download engine job failed", exc_info=task.exception())

    def _put(self, record: DownloadRecord) -> None:
        self.records.set({**self.records.value, record.id: record})

    def _drop_progress(self, download_id: int) -> None:
        if download_id in self.progress.value:
            self.progress.set({k: v for k, v in self.progress.value.items() if k != download_id})

    # ------------------------------------------------------------ commands

    async def restore(self) -> None:
        """Restore at startup (CONTRACTS §1 last row, §9)."""
        async with self._lock:
            loaded = await self._store.load_all()
            self.records.set({r.id: r for r in loaded})
            for r in loaded:
                if not r.state.terminal:
                    await self._fire_locked(r.id, DownloadEvent.PROCESS_RESTARTED, note="restart")
        await self._pump()

    async def enqueue(self, request: DownloadRequest) -> int:
        """Idempotent: an already active request for (network, bot, pack) returns the existing download."""
        async with self._lock:
            for r in self.records.value.values():
                if (not r.state.terminal and r.request.network_id == request.network_id
                        and r.request.bot.lower() == request.bot.lower() and r.request.pack == request.pack):
                    return r.id
            now = self._clock()
            draft = DownloadRecord(
                id=0, request=request, state=DownloadState.QUEUED_LOCAL,
                file_name=sanitize(request.listed_name) if request.listed_name else None, size=request.listed_size,
                offset=0, queue_position=None, error_code=None, error_detail=None, attempts=0,
                created_at=now, updated_at=now,
            )
            new_id = await self._store.create(draft)
            self._put(replace(draft, id=new_id))
            await self._store.log(TransitionLog(
                new_id, DownloadState.QUEUED_LOCAL, "ENQUEUE", DownloadState.QUEUED_LOCAL, now, None))
        await self._pump()
        return new_id

    async def pause(self, download_id: int) -> None:
        await self._command(download_id, DownloadEvent.USER_PAUSE)

    async def resume(self, download_id: int) -> None:
        await self._command(download_id, DownloadEvent.USER_RESUME)

    async def pause_all(self) -> None:
        """Tray "Pause all" item: every unfinished download receives USER_PAUSE."""
        for r in list(self.records.value.values()):
            if not r.state.terminal:
                await self._command(r.id, DownloadEvent.USER_PAUSE)

    async def retry(self, download_id: int) -> None:
        """Manual retry: the automatic attempt counter restarts from zero."""
        async with self._lock:
            r = self.records.value.get(download_id)
            if r is None or r.state is not DownloadState.FAILED_RETRYABLE:
                return
            self._put(replace(r, attempts=0))
            await self._fire_locked(download_id, DownloadEvent.RETRY, note="user")
        await self._pump()

    async def cancel(self, download_id: int, delete_part: bool) -> None:
        async with self._lock:
            self._rt(download_id).delete_part_on_cancel = delete_part
        await self._command(download_id, DownloadEvent.USER_CANCEL)

    async def remove(self, download_id: int) -> None:
        """Removes a finished download (completed, failed, cancelled) from the list."""
        async with self._lock:
            r = self.records.value.get(download_id)
            if r is None or not r.state.terminal:
                return
            await self._store.delete(download_id)
            self.records.set({k: v for k, v in self.records.value.items() if k != download_id})
            self._drop_progress(download_id)
            self._runtime.pop(download_id, None)

    async def accept_unexpected(self, offer_id: int, server_name: str) -> int | None:
        """The user accepts an unsolicited offer: it becomes a download (pack 0) that goes through validation."""
        async with self._lock:
            info = next((o for o in self.unexpected_offers.value if o.id == offer_id), None)
            dcc = self._unexpected_raw.pop(offer_id, None)
            if info is None or dcc is None:
                return None
            self.unexpected_offers.set(tuple(o for o in self.unexpected_offers.value if o.id != offer_id))
            now = self._clock()
            if now > info.expires_at:
                return None
            draft = DownloadRecord(
                id=0, request=DownloadRequest(info.network_id, server_name, None, info.nick, 0, dcc.filename, dcc.size),
                state=DownloadState.REQUEST_SENT, file_name=sanitize(dcc.filename), size=dcc.size, offset=0,
                queue_position=None, error_code=None, error_detail=None, attempts=self.cfg.max_attempts,
                created_at=now, updated_at=now,
            )
            new_id = await self._store.create(draft)
            self._put(replace(draft, id=new_id))
            await self._store.log(TransitionLog(
                new_id, DownloadState.REQUEST_SENT, "USER_ACCEPTED_OFFER", DownloadState.REQUEST_SENT, now, info.nick))
            self._rt(new_id).offer = dcc
        await self._fire(new_id, DownloadEvent.OFFER_RECEIVED, note="accepted by the user")
        return new_id

    def reject_unexpected(self, offer_id: int) -> None:
        self._unexpected_raw.pop(offer_id, None)
        self.unexpected_offers.set(tuple(o for o in self.unexpected_offers.value if o.id != offer_id))

    async def restart_from_zero(self, download_id: int) -> None:
        """After a refused resume the user chooses to start over: the `.part` is deleted only now."""
        async with self._lock:
            r = self.records.value.get(download_id)
            if r is None or r.state is not DownloadState.FAILED_RETRYABLE:
                return
            if r.file_name:
                await asyncio.to_thread(self._storage.delete_part, download_id, r.file_name)
            self._put(replace(r, attempts=0, offset=0))
            await self._fire_locked(download_id, DownloadEvent.RETRY,
                                    mutate=lambda x: replace(x, offset=0, error_code=None, error_detail=None))
        await self._pump()

    async def shutdown(self) -> None:
        """App shutdown: transfers stopped keeping the `.part`, timers and watchers cancelled."""
        async with self._lock:
            for run in self._runtime.values():
                run.stop_transfer = True
                if run.socket is not None:
                    run.socket.close()
                if run.timer is not None:
                    run.timer.cancel()
            for w in self._watchers.values():
                w.cancel()
        works = [t for t in self._tasks if not t.done()]
        if not works:
            return
        # A job may be idle waiting for the IRC connection (up to its timeout): after
        # the grace period it is cancelled, like scope cancellation on Android. The record stays
        # in the persisted state and at restart `restore` puts it back in the queue (CONTRACTS §1, §9).
        _done, pending = await asyncio.wait(works, timeout=SHUTDOWN_GRACE_S)
        for t in pending:
            t.cancel()
        await asyncio.gather(*works, return_exceptions=True)

    async def _command(self, download_id: int, event: DownloadEvent) -> None:
        async with self._lock:
            await self._fire_locked(download_id, event, note="user")
        await self._pump()

    async def _fire(self, download_id: int, event: DownloadEvent, note: str | None = None,
                    mutate: Mutate = _same) -> None:
        async with self._lock:
            await self._fire_locked(download_id, event, note, mutate)
        await self._pump()

    # ------------------------------------------------------------ core

    async def _fire_locked(self, download_id: int, event: DownloadEvent, note: str | None = None,
                           mutate: Mutate = _same) -> None:
        queue: deque[_Pending] = deque([_Pending(download_id, event, note, mutate)])
        while queue:
            p = queue.popleft()
            r = self.records.value.get(p.id)
            if r is None:
                continue
            has_part = bool(r.file_name) and self._storage.part_length(r.id, r.file_name or "") > 0
            ctx = DownloadContext(has_channel=r.request.channel is not None, has_part=has_part,
                                  attempts=r.attempts, max_attempts=self.cfg.max_attempts)
            t = next_transition(r.state, p.event, ctx)
            await self._store.log(TransitionLog(
                r.id, r.state, p.event.name, t.to if t else None, self._clock(),
                p.note if p.note is not None else ("ignored" if t is None else None)))
            if t is None:
                continue
            run = self._rt(r.id)
            if run.timer is not None:
                run.timer.cancel()
                run.timer = None
            updated = replace(p.mutate(r), state=t.to, updated_at=self._clock())
            self._put(updated)
            await self._store.update(updated)
            if t.to.terminal or t.to in (DownloadState.PAUSED_USER, DownloadState.PAUSED_NETWORK):
                self._drop_progress(r.id)
            for action in t.actions:
                follow = await self._execute(updated, action)
                if follow is not None:
                    queue.append(follow)

    async def _execute(self, r: DownloadRecord, action: DownloadAction) -> _Pending | None:
        run = self._rt(r.id)
        match action:
            case DownloadAction.OPEN_CONNECTION:
                run.work = self._spawn(self._open_connection(r))
            case DownloadAction.SEND_JOIN:
                run.work = self._spawn(self._join_then_fire(r))
            case DownloadAction.SEND_REQUEST | DownloadAction.WARN_QUEUE_POSITION_LOST:
                run.work = self._spawn(self._send_request(r.id))
            case DownloadAction.VALIDATE_OFFER:
                return self._validate_offer(r)
            case DownloadAction.OPEN_TRANSFER:
                self._start_transfer(r)
            case DownloadAction.CLOSE_TRANSFER_KEEP_PART:
                run.stop_transfer = True
                if run.socket is not None:
                    run.socket.close()  # SocketHandle.close is idempotent and does not raise
            case DownloadAction.SEND_RESUME:
                return self._send_resume(r)
            case DownloadAction.SCHEDULE_RETRY:
                return self._schedule_retry(r)
            case DownloadAction.ASK_DELETE_PART:
                if run.delete_part_on_cancel and r.file_name:
                    self._spawn(self._delete_part_after(r.id, r.file_name, run.work))
            case (DownloadAction.VERIFY_AND_PUBLISH | DownloadAction.SAVE_QUEUE_POSITION
                  | DownloadAction.REMOVE_FROM_QUEUE | DownloadAction.ASK_RESTART_OR_CANCEL
                  | DownloadAction.NOTIFY_USER):
                # Publication already verified before TRANSFER_COMPLETE (CONTRACTS §9); notifications from the UI.
                pass
        return None

    # ------------------------------------------------------------ actions

    async def _ensure_link(self, network_id: str) -> IrcLink | None:
        try:
            return await asyncio.wait_for(self._gateway.ensure_connected(network_id),
                                          self.cfg.connect_timeout_ms / 1000)
        except TimeoutError:
            return None

    async def _open_connection(self, r: DownloadRecord) -> None:
        link = await self._ensure_link(r.request.network_id)
        if link is None:
            await self._fire(r.id, DownloadEvent.NETWORK_ERROR,
                             mutate=lambda x: replace(x, error_code="NET-CONNECT", error_detail=r.request.server_name))
            return
        self._ensure_watcher(link)
        await self._fire(r.id, DownloadEvent.REGISTERED, mutate=_clear_error)

    async def _join_then_fire(self, r: DownloadRecord) -> None:
        ok = await self._join_channel(r)
        if ok is True:
            await self._fire(r.id, DownloadEvent.JOIN_CONFIRMED)
        elif ok is None:
            await self._fire(r.id, DownloadEvent.NETWORK_ERROR,
                             mutate=lambda x: replace(x, error_code="IRC-JOIN", error_detail=r.request.channel))
        # False: channel error already notified by the watcher (471-475, 403).

    async def _join_channel(self, r: DownloadRecord) -> bool | None:
        """True = in the channel; False = channel error; None = timeout/network."""
        channel = r.request.channel
        if channel is None:
            return True
        link = self._gateway.link_if_connected(r.request.network_id)
        if link is None:
            return None
        wanted = channel.lower()

        def joined(chans: frozenset[str]) -> bool:
            return any(c.lower() == wanted for c in chans)

        if joined(link.joined_channels.value):
            return True
        await link.send_raw(f"JOIN {channel}", origin="download")
        try:
            await asyncio.wait_for(link.joined_channels.wait_for(joined), self.cfg.join_timeout_ms / 1000)
            return True
        except TimeoutError:
            current = self.records.value.get(r.id)
            return None if current is not None and current.state is DownloadState.JOINING else False

    async def _send_request(self, download_id: int) -> None:
        r = self.records.value.get(download_id)
        if r is None:
            return
        link = await self._ensure_link(r.request.network_id)
        if link is None:
            await self._fire(download_id, DownloadEvent.DISCONNECTED, mutate=_error("NET-CONNECT"))
            return
        self._ensure_watcher(link)
        if r.request.pack <= 0:
            # Unsolicited offer accepted by the user: there is no pack to request again.
            await self._fire(download_id, DownloadEvent.INVALID_PACK_NOTICE,
                             mutate=lambda x: replace(x, error_code="DCC-NOREPEAT", error_detail=r.request.bot))
            return
        if (r.state is DownloadState.WAITING_RESUME and r.request.channel is not None
                and await self._join_channel(r) is not True):
            await self._fire(download_id, DownloadEvent.DISCONNECTED, mutate=_error("IRC-JOIN"))
            return
        # Per-bot anti-flood delay (CONTRACTS §1).
        key = _bot_key(r.request)
        async with self._lock:
            now = self._clock()
            at = max(now, self._last_request_at.get(key, 0) + self.cfg.same_bot_delay_ms)
            self._last_request_at[key] = at
            wait_ms = at - now
        if wait_ms > 0:
            await asyncio.sleep(wait_ms / 1000)
        try:
            await link.send_raw(f"PRIVMSG {r.request.bot} :xdcc send #{r.request.pack}", origin="download")
        except (OSError, ConnectionError) as e:
            await self._fire(download_id, DownloadEvent.DISCONNECTED, note=type(e).__name__,
                             mutate=lambda x: replace(x, error_code="NET-CLOSED"))
            return

        async def on_timeout(state: DownloadState) -> None:
            code = DccError.OFFER_TIMEOUT.code
            if state is DownloadState.REQUEST_SENT:
                await self._fire(download_id, DownloadEvent.OFFER_TIMEOUT, mutate=lambda x: replace(x, error_code=code))
            elif state is DownloadState.WAITING_RESUME:
                await self._fire(download_id, DownloadEvent.DISCONNECTED, mutate=lambda x: replace(x, error_code=code))

        async with self._lock:
            self._start_timer(download_id, self.cfg.offer_timeout_ms, on_timeout)

    def _validate_offer(self, r: DownloadRecord) -> _Pending:
        run = self._rt(r.id)
        offer = run.offer
        verdict: OfferVerdict
        if offer is None:
            verdict = OfferReject(DccError.BAD_SIZE, "no offer")
        elif not self._storage.destination_ready():
            verdict = OfferReject(DccError.NO_DESTINATION, "")
        else:
            verdict = validate(offer, r.request.bot, r.request.bot, self._storage.free_bytes(), self._offer_policy())
        local = self._passive_check(r, verdict)
        if local is not None:
            return _Pending(r.id, DownloadEvent.VALIDATION_FAILED, local.detail,
                            lambda x: replace(x, error_code=local.error.code, error_detail=local.detail))
        if isinstance(verdict, OfferReject):
            if verdict.error in (DccError.BLOCKED_HOST, DccError.BAD_PORT):
                self.security.emit(SecurityNotice(
                    r.request.network_id, "explain.security.dcc_blocked",
                    {"bot": r.request.bot, "detail": verdict.detail}, _describe(offer) if offer else "", self._clock()))
            return _Pending(r.id, DownloadEvent.VALIDATION_FAILED, verdict.detail,
                            lambda x: replace(x, error_code=verdict.error.code, error_detail=verdict.detail))
        assert offer is not None  # an acceptance verdict implies an offer
        if isinstance(verdict, OfferAccept):
            run.address = verdict.address
        else:
            run.passive_token = verdict.token
        name = sanitize(offer.filename)
        return _Pending(r.id, DownloadEvent.VALIDATION_OK, None, lambda x: replace(
            x, file_name=name, size=offer.size, offset=0, error_code=None, error_detail=None, queue_position=None))

    def _passive_check(self, r: DownloadRecord, verdict: OfferVerdict) -> OfferReject | None:
        """Passive DCC: the address communicated to the bot is the local one of the IRC connection.

        If it is not public (private network, CGNAT) the bot could not
        reach it: a clear `DCC-NAT` error instead of a pointless wait
        (CONTRACTS §15). IPv6 cannot be communicated in the integer format.
        """
        if not isinstance(verdict, OfferAcceptPassive):
            return None
        link = self._gateway.link_if_connected(r.request.network_id)
        raw = link.local_address if link is not None else None
        if raw is None:
            return OfferReject(DccError.NAT, "unknown local address")
        try:
            addr = ipaddress.ip_address(raw)
        except ValueError:
            return OfferReject(DccError.NAT, raw)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is None:
            return OfferReject(DccError.PASSIVE_UNSUPPORTED, f"IPv6 {addr}")
        v4 = addr.ipv4_mapped if isinstance(addr, ipaddress.IPv6Address) else addr
        assert v4 is not None
        if not address_policy.is_allowed(v4, self._offer_policy().allow_local_hosts):
            return OfferReject(DccError.NAT, f"{v4} ({address_policy.classify(v4).name})")
        self._rt(r.id).address = v4
        return None

    def _send_resume(self, r: DownloadRecord) -> _Pending | None:
        run = self._rt(r.id)
        offer = run.offer
        if offer is None:
            return None
        # Even on resume the offer goes through the security validation.
        verdict = validate(offer, r.request.bot, r.request.bot, None, self._offer_policy())
        failure = verdict if isinstance(verdict, OfferReject) else self._passive_check(r, verdict)
        if failure is not None:
            return _Pending(r.id, DownloadEvent.RESUME_REJECTED, failure.detail,
                            lambda x: replace(x, error_code=failure.error.code, error_detail=failure.detail))
        if isinstance(verdict, OfferAccept):
            run.address = verdict.address
        elif isinstance(verdict, OfferAcceptPassive):
            run.passive_token = verdict.token
        name = sanitize(offer.filename)
        offset = self._storage.part_length(r.id, name)
        self._spawn(self._resume_request(r, offer, name, offset))
        return None

    async def _resume_request(self, r: DownloadRecord, offer: dcc_messages.Send, name: str, offset: int) -> None:
        download_id = r.id
        link = self._gateway.link_if_connected(r.request.network_id)
        if link is None:
            await self._fire(download_id, DownloadEvent.DISCONNECTED)
            return
        async with self._lock:
            cur = self.records.value.get(download_id)
            if cur is not None:
                upd = replace(cur, file_name=name, size=offer.size, offset=offset)
                self._put(upd)
                await self._store.update(upd)
        # In passive mode the RESUME carries port 0 and the offer's token.
        token = f" {offer.token}" if offer.passive else ""
        body = ctcp.encode("DCC", f"RESUME {_quoted(offer.filename)} {offer.port} {offset}{token}")
        await link.send_raw(f"PRIVMSG {r.request.bot} :{body}", origin="download")

        async def on_timeout(state: DownloadState) -> None:
            if state is DownloadState.WAITING_RESUME:
                await self._fire(download_id, DownloadEvent.RESUME_REJECTED,
                                 mutate=lambda x: replace(x, error_code=DccError.RESUME_REJECTED.code))

        async with self._lock:
            self._start_timer(download_id, self.cfg.resume_timeout_ms, on_timeout)

    def _start_transfer(self, r: DownloadRecord) -> None:
        run = self._rt(r.id)
        if run.address is None or run.offer is None:
            return
        run.stop_transfer = False
        run.work = self._spawn(self._transfer(r, run, run.address, run.offer))

    async def _transfer(self, r: DownloadRecord, run: _Runtime,
                        address: ipaddress.IPv4Address | ipaddress.IPv6Address, offer: dcc_messages.Send) -> None:
        download_id = r.id
        name = r.file_name or sanitize(offer.filename)
        c = self.cfg
        rcfg = ReceiverConfig(connect_timeout_ms=c.dcc_connect_timeout_ms,
                              inactivity_timeout_ms=c.inactivity_timeout_ms, send_acks=c.send_acks)
        start = r.offset
        listener = None
        if offer.passive:
            # Passive: listening port communicated to the bot before waiting for its connection.
            listener = await asyncio.to_thread(open_listener, c.passive_port_min, c.passive_port_max)
            link = self._gateway.link_if_connected(r.request.network_id)
            ip_int = ip.dotted_to_uint32(str(address)) if isinstance(address, ipaddress.IPv4Address) else None
            if listener is None or link is None or ip_int is None:
                if listener is not None:
                    listener.close()
                code = DccError.LISTEN.code if listener is None else "NET-CLOSED"
                await self._fire(download_id, DownloadEvent.NETWORK_LOST, mutate=lambda x: replace(x, error_code=code))
                return
            size_part = f" {offer.size}" if offer.size is not None else " 0"
            port = listener.getsockname()[1]
            body = ctcp.encode("DCC", f"SEND {_quoted(offer.filename)} {ip_int} {port}{size_part} {run.passive_token}")
            await link.send_raw(f"PRIVMSG {r.request.bot} :{body}", origin="download")

        loop = asyncio.get_running_loop()
        last = {"emit": 0, "pos": start}

        def publish_progress(pos: int, speed: int) -> None:
            if self.records.value.get(download_id, r).state is DownloadState.TRANSFERRING:
                self.progress.set({**self.progress.value, download_id: DownloadProgress(pos, speed)})

        def on_progress(pos: int) -> None:  # receiver thread
            now = self._clock()
            if now - last["emit"] >= PROGRESS_INTERVAL_MS:
                speed = 0 if last["emit"] == 0 else (pos - last["pos"]) * 1000 // max(1, now - last["emit"])
                last["emit"], last["pos"] = now, pos
                loop.call_soon_threadsafe(publish_progress, pos, speed)

        def on_connected(handle: Closeable) -> None:
            run.socket = handle

        def receive() -> ReceiveResult:
            try:
                out: BinaryIO = self._storage.open_part(download_id, name, start)
            except OSError:
                if listener is not None:
                    listener.close()
                return Interrupted(start, DccError.WRITE)
            with out:
                if listener is not None:
                    return self._receiver.receive_passive(
                        listener, c.passive_accept_timeout_ms, start, offer.size, out, on_progress=on_progress,
                        cancelled=lambda: run.stop_transfer, on_connected=on_connected, cfg=rcfg)
                return self._receiver.receive(
                    address, offer.port, start, offer.size, out, on_progress=on_progress,
                    cancelled=lambda: run.stop_transfer, on_connected=on_connected, cfg=rcfg)

        result = await asyncio.to_thread(receive)
        run.socket = None
        match result:
            case Completed(position=pos, verified=verified):
                published = await asyncio.to_thread(self._storage.publish, download_id, name, offer.size)
                if isinstance(published, Published):
                    ref = published.ref
                    await self._fire(download_id, DownloadEvent.TRANSFER_COMPLETE, mutate=lambda x: replace(
                        x, offset=pos, result_ref=ref, error_code=None if verified else "DCC-UNVERIFIED",
                        error_detail=None))
                else:
                    failed: PublishFailed = published
                    await self._fire(download_id, DownloadEvent.DISK_FULL, mutate=lambda x: replace(
                        x, offset=pos, error_code=failed.code, error_detail=failed.detail))
            case Interrupted(position=pos, error=error):
                event = (DownloadEvent.DISK_FULL if error in (DccError.WRITE, DccError.NO_SPACE)
                         else DownloadEvent.NETWORK_LOST)
                await self._fire(download_id, event, mutate=lambda x: replace(x, offset=pos, error_code=error.code))
            case Cancelled(position=pos):
                async with self._lock:
                    cur = self.records.value.get(download_id)
                    if cur is not None:
                        upd = replace(cur, offset=pos)
                        self._put(upd)
                        await self._store.update(upd)

    async def _delete_part_after(self, download_id: int, name: str, transfer: asyncio.Task[None] | None) -> None:
        # A single writer per `.part`: it is deleted only after the transfer is closed.
        if transfer is not None and transfer is not asyncio.current_task():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(transfer)
        await asyncio.to_thread(self._storage.delete_part, download_id, name)

    def _schedule_retry(self, r: DownloadRecord) -> _Pending | None:
        if r.attempts >= self.cfg.max_attempts:
            # Attempts exhausted: final error; when paused by network the download stays paused and the user decides.
            if r.state is DownloadState.FAILED_RETRYABLE:
                return _Pending(r.id, DownloadEvent.RETRY, "attempts exhausted")
            return None
        backoff = self.cfg.retry_base_ms << min(r.attempts, 6)
        if r.state is DownloadState.FAILED_RETRYABLE:
            nxt = DownloadEvent.RETRY
        elif r.state is DownloadState.PAUSED_NETWORK:
            nxt = DownloadEvent.NETWORK_BACK
        else:
            return None
        expected = r.state

        async def on_fire(state: DownloadState) -> None:
            if state is expected:
                await self._fire(r.id, nxt, note="automatic retry", mutate=_next_attempt)

        self._start_timer(r.id, backoff, on_fire)
        return None

    def _start_timer(self, download_id: int, ms: int, on_fire: Callable[[DownloadState], Awaitable[None]]) -> None:
        """Call with the lock held. The expired timer is removed from `run.timer` before acting (D-034)."""
        run = self._rt(download_id)
        if run.timer is not None:
            run.timer.cancel()

        async def body() -> None:
            await asyncio.sleep(ms / 1000)
            # Expired: no longer cancellable. Otherwise _fire_locked() would cancel the task that
            # is running the transition and its actions would be lost (D-034, seen on Android).
            async with self._lock:
                if run.timer is asyncio.current_task():
                    run.timer = None
            current = self.records.value.get(download_id)
            if current is not None:
                await on_fire(current.state)

        run.timer = self._spawn(body())

    # ------------------------------------------------------------ scheduler

    async def _pump(self) -> None:
        async with self._lock:
            ordered = sorted(self.records.value.values(), key=lambda x: (x.created_at, x.id))
            active = [x for x in ordered if x.state in _ACTIVE]
            for q in ordered:
                if q.state is not DownloadState.QUEUED_LOCAL:
                    continue
                if len(active) >= self.cfg.max_active:
                    break
                if any(_bot_key(a.request) == _bot_key(q.request) for a in active):
                    continue
                await self._fire_locked(q.id, DownloadEvent.SLOT_AVAILABLE)
                now = self.records.value.get(q.id)
                if now is not None:
                    active.append(now)

    # ------------------------------------------------------------ IRC events

    def _ensure_watcher(self, link: IrcLink) -> None:
        existing = self._watchers.get(link.network_id)
        if existing is not None and not existing.done():
            return
        sub = link.events.subscribe()  # subscribe before the task: no event is lost

        async def watch() -> None:
            try:
                async for ev in sub:
                    if isinstance(ev, StateEvent):
                        if ev.transition.to is not ConnState.CONNECTED:
                            await self._on_disconnected(link.network_id)
                    elif isinstance(ev, TrafficEvent) and ev.direction is Direction.IN:
                        await self._on_incoming(link, ev.message)
            finally:
                sub.close()

        self._watchers[link.network_id] = self._spawn(watch())

    async def _on_disconnected(self, network_id: str) -> None:
        ids = [r.id for r in self.records.value.values()
               if r.request.network_id == network_id and r.state in _DISCONNECT_AFFECTED]
        for i in ids:
            await self._fire(i, DownloadEvent.DISCONNECTED, note="IRC connection lost")

    def _waiting_for(self, network_id: str, nick: str, states: frozenset[DownloadState]) -> DownloadRecord | None:
        low = nick.lower()
        return next((r for r in self.records.value.values()
                     if r.request.network_id == network_id and r.request.bot.lower() == low
                     and r.state in states), None)

    async def _on_incoming(self, link: IrcLink, m: IrcMessage) -> None:
        sender = m.prefix.nick if m.prefix is not None else None
        if not sender:
            return
        if m.command in ("PRIVMSG", "NOTICE"):
            if len(m.params) < 2:
                return
            text = m.params[1]
            c = ctcp.parse(text)
            if c is not None and c.command.upper() == "DCC":
                await self._on_dcc(link, sender, m, dcc_messages.parse(f"DCC {c.args}"))
                return
            if m.command != "NOTICE":
                return
            target = self._waiting_for(link.network_id, sender, _EXPECTING)
            if target is None:
                return
            reply = classify_reply(text)
            if isinstance(reply, XdccQueued):
                position = reply.position
                await self._fire(target.id, DownloadEvent.QUEUE_NOTICE, mutate=lambda x: replace(
                    x, queue_position=position if position is not None else x.queue_position))
            elif isinstance(reply, XdccAlreadyQueued):
                await self._fire(target.id, DownloadEvent.QUEUE_NOTICE)
            elif isinstance(reply, XdccInvalidPack):
                await self._fire(target.id, DownloadEvent.INVALID_PACK_NOTICE, mutate=lambda x: replace(
                    x, error_code=DccError.INVALID_PACK.code, error_detail=text))
        elif m.command in ("403", "471", "473", "474", "475"):
            if len(m.params) < 2:
                return
            channel = m.params[1].lower()
            joining = next((r for r in self.records.value.values()
                            if r.request.network_id == link.network_id and r.state is DownloadState.JOINING
                            and (r.request.channel or "").lower() == channel), None)
            if joining is not None:
                code, detail = f"IRC-{m.command}", m.params[1]
                await self._fire(joining.id, DownloadEvent.CHANNEL_ERROR,
                                 mutate=lambda x: replace(x, error_code=code, error_detail=detail))

    async def _on_dcc(self, link: IrcLink, sender: str, m: IrcMessage, dcc: dcc_messages.DccMessage | None) -> None:
        if isinstance(dcc, dcc_messages.Send):
            target = self._waiting_for(link.network_id, sender, _EXPECTING)
            if target is None:
                # Unsolicited offer: never accepted automatically (CONTRACTS §15); the user decides.
                self.security.emit(SecurityNotice(
                    link.network_id, "explain.security.dcc_unexpected", {"nick": sender, "file": dcc.filename},
                    m.wire_text(), self._clock()))
                self._add_unexpected(link.network_id, sender, dcc)
                return
            async with self._lock:
                self._rt(target.id).offer = dcc
            await self._fire(target.id, DownloadEvent.OFFER_RECEIVED, note=_describe(dcc))
        elif isinstance(dcc, dcc_messages.Accept):
            target = self._waiting_for(link.network_id, sender, frozenset({DownloadState.WAITING_RESUME}))
            if target is None:
                return
            async with self._lock:
                offer = self._rt(target.id).offer
            if offer is None or offer.port != dcc.port:
                return
            position = dcc.position
            await self._fire(target.id, DownloadEvent.RESUME_ACCEPTED, mutate=lambda x: replace(
                x, offset=position, error_code=None, error_detail=None))

    def _add_unexpected(self, network_id: str, nick: str, dcc: dcc_messages.Send) -> None:
        now = self._clock()
        self._unexpected_seq += 1
        oid = self._unexpected_seq
        self._unexpected_raw[oid] = dcc
        offer = UnexpectedOffer(oid, network_id, nick, sanitize(dcc.filename), dcc.size, dcc.passive,
                                now, now + self.cfg.offer_timeout_ms)
        # At most 20 waiting; expired ones disappear.
        kept = (*tuple(o for o in self.unexpected_offers.value if o.expires_at > now), offer)
        self.unexpected_offers.set(kept[-MAX_UNEXPECTED:])

        async def expire() -> None:
            await asyncio.sleep(self.cfg.offer_timeout_ms / 1000)
            self.reject_unexpected(oid)

        self._spawn(expire())
