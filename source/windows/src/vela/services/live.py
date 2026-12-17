"""Shared pieces of the live search providers (PW Search Engine, xdcc.eu; D-051, D-052).

A provider is a blocking object used from worker threads: ``search(query, cancel)`` sends at most
one request, upserts the valid results into its own ``GLOBAL_LIVE`` source and returns a
``LiveResult``. The search controller runs the enabled providers concurrently and shows the state
of each one (D-052, Nielsen heuristic 1: visibility of system status).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from vela.data.directory import DirectoryRepository, FeedNetwork
from vela.data.index_repository import GlobalRow, IndexRepository, Source, SourceKind
from vela.services.global_sync import HttpFailure, HttpResult

MAX_COOLDOWN_S = 3600
DEFAULT_COOLDOWN_S = 60
"""Pause after a 429/403 without ``Retry-After``: the provider sends nothing until it ends."""


@dataclass(frozen=True, slots=True)
class LiveResult:
    hits: int
    """Valid records received and stored (0 is a valid answer: nothing found)."""
    error: str | None = None
    """``IDX-NET``, ``IDX-AUTH``, ``IDX-RATE``, ``IDX-FORMAT`` or ``IDX-SYNC``; ``None`` if it worked."""
    retry_after_s: int = 0
    """With ``IDX-RATE``: seconds before the provider accepts a new search."""
    invalid: int = 0
    """Records discarded by the parser (shown in diagnostics, never as results)."""


class LiveCancelled(Exception):
    """The search was cancelled or replaced: nothing is stored."""


class LiveHttp(Protocol):
    def __call__(
        self, url: str, headers: dict[str, str], max_bytes: int, cancel: threading.Event | None = None
    ) -> HttpResult: ...


class LiveProvider(Protocol):
    key: str
    label: str
    timeout_s: float

    def search(self, query: str, cancel: threading.Event) -> LiveResult: ...


def retry_after_seconds(value: str | None, default: int = DEFAULT_COOLDOWN_S) -> int:
    """``Retry-After`` in seconds (RFC 9110 §10.2.3: delay-seconds; an HTTP date counts as the default)."""
    if value is not None and value.strip().isdigit():
        return max(1, min(int(value.strip()), MAX_COOLDOWN_S))
    return default


class RateGate:
    """Minimum interval between requests and service-imposed pauses; thread-safe."""

    def __init__(self, min_interval_s: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._min = min_interval_s
        self._clock = clock
        self._lock = threading.Lock()
        self._last = -min_interval_s
        self._cooldown_until = 0.0

    def cooldown_left(self) -> int:
        with self._lock:
            return max(0, int(self._cooldown_until - self._clock() + 0.999))

    def start_cooldown(self, seconds: int) -> None:
        with self._lock:
            self._cooldown_until = self._clock() + seconds

    def wait_turn(self, cancel: threading.Event | None) -> None:
        """Sleep until the minimum interval has passed; raises ``LiveCancelled`` if cancelled meanwhile."""
        with self._lock:
            wait = self._min - (self._clock() - self._last)
        if wait > 0 and cancel is not None and cancel.wait(wait):
            raise LiveCancelled
        if wait > 0 and cancel is None:
            time.sleep(wait)
        if cancel is not None and cancel.is_set():
            raise LiveCancelled
        with self._lock:
            self._last = self._clock()


@dataclass(frozen=True, slots=True)
class LiveHit:
    """One result of a live provider, already validated."""

    network: str
    host: str
    port: int
    tls: bool
    channel: str
    bot: str
    pack: int
    size: int | None
    name: str
    gets: int | None = None


class Refused(Exception):
    """401, or 403 without ``Retry-After``: the service refuses this client."""


class RateLimited(Exception):
    """429, or 403 with ``Retry-After``: the service asks to wait (``seconds``)."""

    def __init__(self, seconds: int) -> None:
        super().__init__(seconds)
        self.seconds = seconds


def check_response(res: HttpResult, gate: RateGate) -> bytes:
    """Body of a usable answer; otherwise the typed exception (no automatic retry, D-052)."""
    retry = res.headers.get("retry-after")
    if res.status == 429 or (res.status == 403 and retry is not None):
        seconds = retry_after_seconds(retry)
        gate.start_cooldown(seconds)
        raise RateLimited(seconds)
    if res.status in (401, 403):
        raise Refused
    if res.status != 200 or not res.complete:
        raise HttpFailure(f"HTTP {res.status}")
    return res.body


def live_source_id(index: IndexRepository, label: str, url: str, now: int) -> int:
    """The ``GLOBAL_LIVE`` source of one provider, recognised by its URL (created on first use)."""
    for s in index.all_sources():
        if s.kind is SourceKind.GLOBAL_LIVE and s.url == url:
            return s.id
    return index.add_source(Source(SourceKind.GLOBAL_LIVE, 0, label, "", "", url, label, True, now))


def store_hits(index: IndexRepository, directory: DirectoryRepository, source_id: int, hits: list[LiveHit]) -> int:
    """Networks/channels into the directory (by host: a user profile with the same host keeps its own
    name, port and TLS) and results upserted into the provider's source. Returns the stored records."""
    chans: dict[tuple[str, str], tuple[int, bool, dict[str, None]]] = {}
    for h in hits:
        chans.setdefault((h.network, h.host), (h.port, h.tls, {}))[2][h.channel] = None
    feed = [
        FeedNetwork(n, host, port, tls, tuple((c, False) for c in cs))
        for (n, host), (port, tls, cs) in chans.items()
    ]
    ids = directory.apply_feed(feed, full=False)
    rows = [
        GlobalRow(-ids[h.network.lower()], h.network, h.channel, h.bot, h.pack, h.name, h.size, h.gets, None)
        for h in hits
        if h.network.lower() in ids
    ]
    index.apply_global(source_id, rows, (), full=False)
    return len(rows)


__all__ = [
    "LiveCancelled",
    "LiveHit",
    "LiveHttp",
    "LiveProvider",
    "LiveResult",
    "RateGate",
    "RateLimited",
    "Refused",
    "check_response",
    "live_source_id",
    "retry_after_seconds",
    "store_hits",
]
