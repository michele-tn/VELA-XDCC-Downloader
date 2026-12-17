"""Search state shared between Search and Results (port of `SearchController.kt`).

Search while typing (short debounce), filters applied in SQL,
pagination in blocks of `PAGE` (never the whole index in memory).
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, TypeVar

from vela.core_irc.flow import StateValue
from vela.data.index_repository import LOCAL_SCOPE, IndexRepository, PackScope, SearchFilter, SearchHit, group
from vela.data.search import query_parser
from vela.services.live import LiveCancelled, LiveProvider, LiveResult

log = logging.getLogger(__name__)

T = TypeVar("T")

PAGE = 100
DEBOUNCE_S = 0.2
LIVE_DEBOUNCE_S = 0.6
"""Extra pause before a live query leaves the PC (one request per pause in typing, D-051)."""


class LiveStatus(Enum):
    WAITING = "waiting"
    """Waiting for the pause in typing (no request sent yet)."""
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class ProviderState:
    """What one live provider is doing for the current text (D-052, visibility of system status)."""

    key: str
    label: str
    status: LiveStatus
    hits: int = 0
    error: str | None = None
    retry_after_s: int = 0
    timeout_s: float = 0.0

    @property
    def active(self) -> bool:
        return self.status in (LiveStatus.WAITING, LiveStatus.RUNNING)


@dataclass(frozen=True, slots=True)
class SearchUi:
    hits: tuple[SearchHit, ...] = ()
    total: int = 0
    loading: bool = False
    queried: bool = False
    elapsed_ms: int = 0
    outcome: str = "OK"
    """Outcome of the global mode (CONTRACTS §12): OK, INDEX_MISSING, INDEX_UNAUTHORIZED, INDEX_STALE."""
    providers: tuple[ProviderState, ...] = ()
    """Live providers of the current search, in a stable order (empty outside the global mode)."""
    wider_total: int = 0
    """With 0 results in a narrowed global scope: results in the whole global corpus (D-054)."""
    live_started: float = 0.0
    """``time.monotonic()`` when the live search started (the interface shows the elapsed time)."""

    @property
    def has_more(self) -> bool:
        return len(self.hits) < self.total

    @property
    def groups(self) -> list[list[SearchHit]]:
        return group(list(self.hits))

    @property
    def live_running(self) -> bool:
        return any(p.active for p in self.providers)

    @property
    def received_unmatched(self) -> bool:
        """Services sent records but none matches every word of the query (D-054)."""
        return self.queried and self.total == 0 and any(p.hits > 0 for p in self.providers)

    @property
    def live_error(self) -> str | None:
        """First error code among the providers (``None`` if none failed)."""
        return next((p.error for p in self.providers if p.status is LiveStatus.ERROR), None)


class SearchController:
    def __init__(
        self,
        index: IndexRepository,
        outcome: Callable[[], str] | None = None,
        providers: Callable[[], Sequence[LiveProvider]] | None = None,
    ) -> None:
        """``providers``: the live providers enabled now (global mode only; D-051, D-052)."""
        self._index = index
        self._outcome = outcome
        self._providers = providers
        self._live_done: dict[str, tuple[str, ProviderState]] = {}
        self._cancels: list[threading.Event] = []
        self._user_cancel = False
        self.scope: PackScope = LOCAL_SCOPE
        self.query = ""
        self.filter = SearchFilter(query_parser.parse(""))
        self.ui: StateValue[SearchUi] = StateValue(SearchUi())
        self._job: asyncio.Task[None] | None = None
        self._inflight: set[asyncio.Future[Any]] = set()
        self._closed = False

    async def _db(self, fn: Callable[..., T], *args: object) -> T:
        """Read the index in a thread; shielded from cancellation, so `close()` can wait for it.

        Cancelling a `to_thread` does not stop the thread: without this wait, closing the
        database at app exit could happen during a query ("database closed").
        """
        fut: asyncio.Future[T] = asyncio.ensure_future(asyncio.to_thread(fn, *args))
        self._inflight.add(fut)
        fut.add_done_callback(self._inflight.discard)
        return await asyncio.shield(fut)

    async def close(self) -> None:
        """App exit: no new searches, pending search and live requests cancelled, threads awaited."""
        self._closed = True
        for ev in self._cancels:
            ev.set()
        if self._job is not None:
            self._job.cancel()
        if self._inflight:
            await asyncio.gather(*list(self._inflight), return_exceptions=True)

    def _current(self) -> SearchFilter:
        return replace(self.filter, query=query_parser.parse(self.query), scope=self.scope)

    def set_scope(self, scope: PackScope) -> None:
        """Mode/scope changed: query and filters stay (CONTRACTS §12, §14)."""
        self.scope = scope
        self._restart(debounce=False)

    def set_query(self, text: str) -> None:
        self.query = text
        self._restart(debounce=True)
        if self.query.strip() and not self._closed:
            # Immediate feedback (< 100 ms, D-052): the field shows the spinner during the pause in
            # typing; the previous results stay visible until the new ones arrive.
            self.ui.set(replace(self.ui.value, loading=True))

    def set_filter(self, flt: SearchFilter) -> None:
        self.filter = flt
        self._restart(debounce=False)

    def refresh(self) -> None:
        self._restart(debounce=False)

    def cancel_live(self) -> None:
        """The user stops the live requests: the threads stop at the next block, nothing is stored,
        the results already shown stay usable."""
        if self._job is None or self._job.done() or not self.ui.value.live_running:
            return
        self._user_cancel = True
        for ev in self._cancels:
            ev.set()
        self._job.cancel()

    def _restart(self, debounce: bool) -> None:
        if self._closed:
            return
        if self._job is not None:
            self._job.cancel()
        for ev in self._cancels:
            ev.set()
        self._user_cancel = False
        self._job = asyncio.get_running_loop().create_task(self._run(self._current(), debounce))

    async def _run(self, flt: SearchFilter, debounce: bool) -> None:
        if debounce:
            await asyncio.sleep(DEBOUNCE_S)
        outcome = await self._outcome_for(flt)
        if flt.query.is_empty:
            self.ui.set(SearchUi(outcome=outcome))
            return
        # Local results first (previous results stay visible, marked as loading, until then).
        self.ui.set(replace(self.ui.value, loading=True, outcome=outcome))
        await self._local(flt, outcome)
        await self._run_live(flt)

    async def _outcome_for(self, flt: SearchFilter) -> str:
        if flt.scope.global_corpus and self._outcome is not None:
            return await self._db(self._outcome)
        return "OK"

    async def _local(self, flt: SearchFilter, outcome: str) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()
        if outcome in ("INDEX_MISSING", "INDEX_UNAUTHORIZED"):
            hits, total = [], 0
        else:
            hits = await self._db(self._index.search, flt, PAGE, 0)
            total = await self._db(self._index.count, flt)
        elapsed = int((loop.time() - started) * 1000)
        wider = 0
        sc = flt.scope
        if total == 0 and sc.global_corpus and (sc.profile_ids is not None or sc.channel is not None):
            # Nothing in this network/channel: how many in the whole global corpus (exclusions kept)?
            whole = replace(sc, profile_ids=None, channel=None)
            wider = await self._db(self._index.count, replace(flt, scope=whole))
        self.ui.set(
            replace(self.ui.value, hits=tuple(hits), total=total, loading=False, queried=True, elapsed_ms=elapsed,
                    outcome=outcome, wider_total=wider)
        )  # fmt: skip

    def _set_provider(self, state: ProviderState) -> None:
        cur = self.ui.value
        self.ui.set(replace(cur, providers=tuple(state if p.key == state.key else p for p in cur.providers)))

    async def _run_live(self, flt: SearchFilter) -> None:
        """Every enabled provider once per distinct text, concurrently; each answer is shown as soon
        as it arrives (results re-read from the index), without waiting for the slowest one."""
        text = " ".join(self.query.split())
        providers = list(self._providers()) if self._providers is not None and flt.scope.global_corpus else []
        cached = {p.key: self._live_done[p.key][1] for p in providers
                  if p.key in self._live_done and self._live_done[p.key][0] == text}  # fmt: skip
        todo = [p for p in providers if p.key not in cached]
        states = tuple(
            cached.get(p.key) or ProviderState(p.key, p.label, LiveStatus.WAITING, timeout_s=p.timeout_s)
            for p in providers
        )
        loop = asyncio.get_running_loop()
        self.ui.set(replace(self.ui.value, providers=states, live_started=time.monotonic() if todo else 0.0))
        if not todo:
            return
        tasks: dict[asyncio.Task[ProviderState], LiveProvider] = {}
        try:
            await asyncio.sleep(LIVE_DEBOUNCE_S)
            for p in todo:
                ev = threading.Event()
                self._cancels.append(ev)
                self._set_provider(ProviderState(p.key, p.label, LiveStatus.RUNNING, timeout_s=p.timeout_s))
                tasks[loop.create_task(self._one(p, text, ev))] = p
            for done in asyncio.as_completed(list(tasks)):
                state = await done
                if state.status is not LiveStatus.CANCELLED and state.error != "IDX-TIMEOUT":
                    self._live_done[state.key] = (text, state)
                if state.hits:  # the provider added records: outcome and results read again
                    await self._local(flt, await self._outcome_for(flt))
                # Only now "done": the UI never shows "search finished: 0 results" over stale results.
                self._set_provider(state)
        finally:
            for t in tasks:
                t.cancel()
            self._cancels = [ev for ev in self._cancels if not ev.is_set()]
            if self._user_cancel:
                cur = self.ui.value
                self.ui.set(replace(cur, providers=tuple(
                    replace(p, status=LiveStatus.CANCELLED) if p.active else p for p in cur.providers)))  # fmt: skip

    async def _one(self, p: LiveProvider, text: str, cancel: threading.Event) -> ProviderState:
        fut: asyncio.Future[LiveResult] = asyncio.ensure_future(asyncio.to_thread(p.search, text, cancel))
        self._inflight.add(fut)
        fut.add_done_callback(self._inflight.discard)
        # A replaced search no longer awaits the thread: its outcome (often LiveCancelled) is read here.
        fut.add_done_callback(lambda f: f.cancelled() or f.exception())
        try:
            res = await asyncio.wait_for(asyncio.shield(fut), p.timeout_s)
        except TimeoutError:
            cancel.set()  # the thread stops at the next block; nothing is stored
            return ProviderState(p.key, p.label, LiveStatus.ERROR, error="IDX-TIMEOUT", timeout_s=p.timeout_s)
        except asyncio.CancelledError:
            cancel.set()
            raise
        except LiveCancelled:
            return ProviderState(p.key, p.label, LiveStatus.CANCELLED, timeout_s=p.timeout_s)
        except Exception as e:  # noqa: BLE001 - a broken provider must not stop the others
            log.warning("live provider %s failed: %s", p.key, type(e).__name__)
            return ProviderState(p.key, p.label, LiveStatus.ERROR, error="IDX-SYNC", timeout_s=p.timeout_s)
        finally:
            cancel.set()
        status = LiveStatus.DONE if res.error is None else LiveStatus.ERROR
        return ProviderState(p.key, p.label, status, res.hits, res.error, res.retry_after_s, p.timeout_s)

    def forget_live(self) -> None:
        """Next search queries the live services again (manual refresh, provider switched on)."""
        self._live_done.clear()

    async def load_more(self) -> None:
        cur = self.ui.value
        if cur.loading or not cur.has_more:
            return
        self.ui.set(replace(cur, loading=True))
        more = await self._db(self._index.search, self._current(), PAGE, len(cur.hits))
        self.ui.set(replace(self.ui.value, hits=self.ui.value.hits + tuple(more), loading=False))

    async def preview_count(self, draft: SearchFilter) -> int:
        """"Show N results" preview while the filters are being edited."""
        return await self._db(self._index.count, replace(draft, query=query_parser.parse(self.query), scope=self.scope))
