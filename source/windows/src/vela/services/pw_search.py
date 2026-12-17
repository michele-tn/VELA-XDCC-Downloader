"""Live search on PW Search Engine (D-051): the query typed in "Global index" mode is sent to the
service and the results enter the local index, where filters, scopes and downloads already work.

Interface observed in the service's own public mIRC addon (v1.0.20, read 2026-12-16), plain text
over HTTP on port 8282, one record per line, fields separated by ``~``:

- ``nets.php``  -> ``network~irc host``
- ``chans.php`` -> ``network~#channel``
- ``find.php?q=text`` -> ``network~irc host~#channel~bot~pack~size~file name``
  (``q`` is matched as one literal substring of the file name, at most 500 lines)
  (size in human form: ``757M``, ``5.8G``; the file name may contain ``~``).

The interface is not documented for third parties: the service can change it or refuse clients at
any time. Requests leave only on an explicit search (debounced, at least ``MIN_INTERVAL_S`` apart);
there is no crawling. The networks it lists accept only plain-text IRC on 6667 (checked on
2026-12-16: no valid TLS certificate), so the profiles VELA creates for them use that port.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass

from vela.data.directory import DirectoryRepository, FeedNetwork
from vela.data.index_repository import IndexRepository, now_ms
from vela.services.global_sync import USER_AGENT, HttpCancelled, HttpFailure
from vela.services.live import (
    LiveCancelled,
    LiveHit,
    LiveHttp,
    LiveResult,
    RateGate,
    RateLimited,
    Refused,
    check_response,
    live_source_id,
    store_hits,
)  # fmt: skip

log = logging.getLogger(__name__)

BASE_URL = "http://www.pw-search-engine.wklm.it:8282/PWSearch/"
HOMEPAGE = "https://www.pw-search-engine.wklm.it/"
PUBLISHER = "PW Search Engine"
IRC_PORT = 6667
IRC_TLS = False
MIN_QUERY = 2
MIN_INTERVAL_S = 1.0
DIRECTORY_MAX_AGE_MS = 24 * 60 * 60 * 1000
MAX_BYTES = 8 * 1024 * 1024
MAX_FIELD = 512
TIMEOUT_S = 20.0
"""Deadline of one live search, shown in the interface (D-052)."""

_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_HOST = re.compile(rf"^(?=.{{1,253}}$){_LABEL}(?:\.{_LABEL})+$")
_NET = re.compile(r"^[^\s~]{1,64}$")
_SIZE = re.compile(r"^(\d+(?:[.,]\d+)?)\s*([KMGT]?)(?:i?B)?$", re.IGNORECASE)
_UNITS = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}


@dataclass(frozen=True, slots=True)
class PwHit:
    network: str
    host: str
    channel: str
    bot: str
    pack: int
    size: int | None
    name: str



def parse_size(text: str) -> int | None:
    m = _SIZE.match(text.strip())
    if m is None:
        return None
    value = float(m.group(1).replace(",", "."))
    return int(value * _UNITS[m.group(2).upper()])


def query_param(query: str) -> str | None:
    """``q`` value for the service: its longest plain word. The service matches ``q`` as one literal
    substring ("the matrix" only finds names with that space), so several words would miss names
    like ``The.Matrix``; the local filter then applies every word, exclusion and prefix of the VELA
    query to the results. ``None`` if no word has at least ``MIN_QUERY`` characters.
    """
    cleaned = query.replace('"', " ").replace("*", " ")
    words = [w for w in cleaned.split() if not w.startswith("-") and len(w) >= MIN_QUERY]
    if not words:
        return None
    return urllib.parse.quote_plus(max(words, key=len))


def _lines(body: bytes) -> list[str]:
    return [ln.strip() for ln in body.decode("utf-8", errors="replace").splitlines() if "~" in ln]


def valid_host(host: str) -> bool:
    return _HOST.match(host) is not None


def parse_nets(body: bytes) -> dict[str, str]:
    """Network name -> IRC host (invalid lines ignored)."""
    out: dict[str, str] = {}
    for ln in _lines(body):
        name, _, host = ln.partition("~")
        name, host = name.strip(), host.strip()
        if _NET.match(name) and valid_host(host):
            out[name] = host
    return out


def parse_chans(body: bytes) -> dict[str, list[str]]:
    """Network name (lowercase) -> channels in the order received."""
    out: dict[str, list[str]] = {}
    for ln in _lines(body):
        name, _, chan = ln.partition("~")
        chan = chan.strip()
        if _NET.match(name.strip()) and chan.startswith(("#", "&")) and " " not in chan and len(chan) <= 200:
            out.setdefault(name.strip().lower(), []).append(chan)
    return out


def parse_find(body: bytes) -> list[PwHit]:
    out: list[PwHit] = []
    for ln in _lines(body):
        f = ln.split("~", 6)
        if len(f) < 7:
            continue
        net, host, chan, bot, pack, size, name = (x.strip() for x in f)
        if not (_NET.match(net) and valid_host(host) and chan.startswith(("#", "&")) and " " not in chan):
            continue
        if not bot or " " in bot or not pack.isdigit() or int(pack) < 1 or not name:
            continue
        out.append(PwHit(net, host, chan[:MAX_FIELD], bot[:MAX_FIELD], int(pack), parse_size(size), name[:MAX_FIELD]))
    return out


class PwSearch:
    """Blocking client (worker threads only): one request per search, results upserted locally."""

    key = "pw"
    label = PUBLISHER
    timeout_s = TIMEOUT_S

    def __init__(
        self,
        index: IndexRepository,
        directory: DirectoryRepository,
        http: LiveHttp,
        now: Callable[[], int] = now_ms,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._index = index
        self._dir = directory
        self._http = http
        self._now = now
        self._gate = RateGate(MIN_INTERVAL_S, clock)
        self._lock = threading.Lock()
        self._directory_at = 0
        self._hosts: dict[str, str] = {}

    def source_id(self) -> int:
        """The index source holding PW results (created on first use)."""
        return live_source_id(self._index, PUBLISHER, HOMEPAGE, self._now())

    def _get(self, endpoint: str, cancel: threading.Event | None) -> bytes:
        self._gate.wait_turn(cancel)
        headers = {"User-Agent": USER_AGENT, "Accept": "text/plain"}
        try:
            res = self._http(BASE_URL + endpoint, headers, MAX_BYTES, cancel)
        except HttpCancelled as e:
            raise LiveCancelled from e
        if cancel is not None and cancel.is_set():
            raise LiveCancelled
        return check_response(res, self._gate)

    def refresh_directory(self, force: bool = False) -> LiveResult:
        """Networks and channels of the service into the channel list (at most once a day)."""
        with self._lock:
            try:
                return self._refresh_directory(force, None)
            except LiveCancelled:
                return LiveResult(0)

    def _refresh_directory(self, force: bool, cancel: threading.Event | None) -> LiveResult:
        if not force and self._directory_at and self._now() - self._directory_at < DIRECTORY_MAX_AGE_MS:
            return LiveResult(len(self._hosts))
        if self._gate.cooldown_left():
            return LiveResult(0, "IDX-RATE", self._gate.cooldown_left())
        try:
            nets = parse_nets(self._get("nets.php", cancel))
            chans = parse_chans(self._get("chans.php", cancel))
        except RateLimited as e:
            return LiveResult(0, "IDX-RATE", e.seconds)
        except Refused:
            return LiveResult(0, "IDX-AUTH")
        except HttpFailure:
            return LiveResult(0, "IDX-NET")
        if not nets:
            return LiveResult(0, "IDX-FORMAT")
        feed = [
            FeedNetwork(n, h, IRC_PORT, IRC_TLS, tuple((c, False) for c in chans.get(n.lower(), [])))
            for n, h in nets.items()
        ]
        self._dir.apply_feed(feed, full=False)
        self._hosts = nets
        self._directory_at = self._now()
        return LiveResult(len(nets))

    def search(self, query: str, cancel: threading.Event | None = None) -> LiveResult:
        """Send the query; valid results are upserted into the PW source (one transaction).

        Raises ``LiveCancelled`` if ``cancel`` is set before the results are stored.
        """
        q = query_param(query)
        if q is None:
            return LiveResult(0)
        with self._lock:
            left = self._gate.cooldown_left()
            if left:
                return LiveResult(0, "IDX-RATE", left)
            self._refresh_directory(False, cancel)
            sid = self.source_id()
            left = self._gate.cooldown_left()
            if left:  # the directory refresh was asked to wait: the search sends nothing either
                self._index.mark_failure(sid, "IDX-RATE")
                return LiveResult(0, "IDX-RATE", left)
            try:
                hits = parse_find(self._get("find.php?q=" + q, cancel))
            except RateLimited as e:
                self._index.mark_failure(sid, "IDX-RATE")
                return LiveResult(0, "IDX-RATE", e.seconds)
            except Refused:
                self._index.mark_failure(sid, "IDX-AUTH")
                return LiveResult(0, "IDX-AUTH")
            except HttpFailure as e:
                log.info("PW search failed (%s)", type(e).__name__)
                self._index.mark_failure(sid, "IDX-NET")
                return LiveResult(0, "IDX-NET")
            live = [LiveHit(h.network, h.host, IRC_PORT, IRC_TLS, h.channel, h.bot, h.pack, h.size, h.name)
                    for h in hits]  # fmt: skip
            return LiveResult(store_hits(self._index, self._dir, sid, live))


PwResult = LiveResult
"""Kept for readability of older call sites: PW returns the common live result."""


__all__ = ["BASE_URL", "HOMEPAGE", "PUBLISHER", "PwHit", "PwResult", "PwSearch", "parse_chans", "parse_find",
           "parse_nets", "parse_size", "query_param"]  # fmt: skip
