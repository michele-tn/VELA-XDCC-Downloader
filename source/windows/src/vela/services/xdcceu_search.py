"""Live search on xdcc.eu (D-052): off by default, enabled only with the user's separate consent.

The service publishes no API and no terms of use (checked 2026-12-17); its only contact is a web
form. Its search page is HTML: ``GET https://www.xdcc.eu/search.php?searchkey=<query>`` answers a
table whose rows have seven cells: network, channel (text plus a link ``irc://host/channel``),
bot, slot ``#N``, gets ``Nx``, size (``1.8M``), file name (with ``<span>`` highlights and HTML
entities). VELA reads only that table as text: it never runs the page's scripts nor loads its
images, styles, analytics or advertising.

Requests leave only on an explicit search, at least ``MIN_INTERVAL_S`` apart, with VELA's own
User-Agent; 429 (or 403 with ``Retry-After``) pauses the provider for the requested time and
nothing is retried automatically.
"""

from __future__ import annotations

import html
import logging
import re
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass

from vela.data.directory import DirectoryRepository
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
)
from vela.services.pw_search import parse_size, valid_host

log = logging.getLogger(__name__)

SEARCH_URL = "https://www.xdcc.eu/search.php?searchkey="
HOMEPAGE = "https://www.xdcc.eu/"
PUBLISHER = "xdcc.eu"
MIN_INTERVAL_S = 2.0
TIMEOUT_S = 20.0
MAX_BYTES = 4 * 1024 * 1024
MAX_FIELD = 512
MAX_INVALID_RATIO = 0.10
"""Same rule as the global index format: more than 10% invalid records = unreadable answer."""
DEFAULT_PORT, DEFAULT_TLS = 6697, True
"""Networks not in ``KNOWN_NETWORKS``: VELA's secure default (TLS with certificate checks)."""

# IRC port/TLS of networks seen in results, keyed by host (lowercase). Checked with a real
# connection on 2026-12-17: TLS only where port 6697 presented a valid certificate; the others
# answer only in plain text on 6667. Facts about public servers, written here from that check.
KNOWN_NETWORKS: dict[str, tuple[int, bool]] = {
    "irc.rizon.net": (6697, True),
    "irc.abjects.net": (6697, True),
    "irc.abandoned-irc.net": (6697, True),
    "irc.coreirc.net": (6697, True),
    "irc.simosnap.org": (6697, True),
    "irc.xertion.org": (6697, True),
    "irc.irchighway.net": (6667, False),
    "irc.azzurra.org": (6667, False),
    "irc.globalirc.it": (6667, False),
    "irc.openjoke.biz": (6667, False),
    "us.undernet.org": (6667, False),
    "irc.quakenet.org": (6667, False),
    "irc.irc-files.org": (6667, False),
    "irc.arabaphenix.it": (6667, False),
    "eu.terrachat.cl": (6667, False),
    "irc.williamgattone.it": (6667, False),
    "irc.devilirc.net": (6667, False),
    "irc.italian-amici.org": (6667, False),
}

_TBODY = re.compile(r"<tbody[^>]*>(.*?)</tbody>", re.S | re.I)
_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_IRC_LINK = re.compile(r"""href\s*=\s*["']irc://([^/"'\s:]+)(?::(\d{1,5}))?/([^"'\s]*)["']""", re.I)
_TAG = re.compile(r"<[^>]+>")
_BR = re.compile(r"<br\s*/?>", re.I)
_NET = re.compile(r"^[^\s<>]{1,64}$")
_SLOT = re.compile(r"^#?(\d{1,7})$")
_GETS = re.compile(r"^(\d{1,9})x?$", re.I)
_RESULTS_MARK = re.compile(r"class\s*=\s*['\"]rescount['\"]|<table[^>]*id\s*=\s*['\"]table['\"]", re.I)


@dataclass(frozen=True, slots=True)
class ParsedPage:
    hits: list[LiveHit]
    rows: int
    invalid: int
    recognised: bool
    """False if the page has neither a result table nor a result count (error or changed page)."""


def query_param(query: str) -> str | None:
    """The whole query, URL-encoded (the service matches several words). Quotes and prefix stars of
    VELA's syntax are dropped; ``-word`` exclusions are kept (the service supports them). ``None``
    if fewer than 2 characters remain."""
    text = " ".join(query.replace('"', " ").replace("*", " ").split())
    return urllib.parse.quote(text, safe="") if len(text.replace("-", "").replace(" ", "")) >= 2 else None


def _text(fragment: str) -> str:
    return " ".join(html.unescape(_TAG.sub("", fragment)).split())


def network_port_tls(host: str) -> tuple[int, bool]:
    return KNOWN_NETWORKS.get(host.lower(), (DEFAULT_PORT, DEFAULT_TLS))


def _row(cells: list[str]) -> LiveHit | None:
    if len(cells) < 7:
        return None
    network = _text(cells[0])
    link = _IRC_LINK.search(cells[1])
    if not _NET.match(network) or link is None:
        return None
    host = link.group(1)
    if not valid_host(host):
        return None
    label = _text(_BR.split(cells[1], 1)[0])
    channel = label if label.startswith(("#", "&")) else "#" + urllib.parse.unquote(link.group(3))
    if len(channel) < 2 or " " in channel:
        return None
    bot = _text(cells[2])
    slot = _SLOT.match(_text(cells[3]))
    name = _text(cells[6])
    if not bot or " " in bot or slot is None or int(slot.group(1)) < 1 or not name:
        return None
    gets = _GETS.match(_text(cells[4]))
    port, tls = network_port_tls(host)
    if link.group(2) is not None:  # an explicit port in the link wins; TLS stays from the table
        port = int(link.group(2))
    return LiveHit(
        network[:MAX_FIELD], host.lower(), port, tls, channel[:MAX_FIELD], bot[:MAX_FIELD], int(slot.group(1)),
        parse_size(_text(cells[5])), name[:MAX_FIELD], int(gets.group(1)) if gets else None,
    )  # fmt: skip


def parse_page(body: bytes) -> ParsedPage:
    page = body.decode("utf-8", errors="replace")
    tbody = _TBODY.search(page)
    if tbody is None:
        return ParsedPage([], 0, 0, _RESULTS_MARK.search(page) is not None)
    hits: list[LiveHit] = []
    rows = invalid = 0
    for row in _ROW.findall(tbody.group(1)):
        rows += 1
        hit = _row(_CELL.findall(row))
        if hit is None:
            invalid += 1
        else:
            hits.append(hit)
    return ParsedPage(hits, rows, invalid, True)


class XdccEuSearch:
    """Blocking client (worker threads only), same contract as ``PwSearch``."""

    key = "xdcceu"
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

    def source_id(self) -> int:
        return live_source_id(self._index, PUBLISHER, HOMEPAGE, self._now())

    def search(self, query: str, cancel: threading.Event | None = None) -> LiveResult:
        """Send the query; valid results are upserted into the xdcc.eu source (one transaction).

        Raises ``LiveCancelled`` if ``cancel`` is set before the results are stored.
        """
        q = query_param(query)
        if q is None:
            return LiveResult(0)
        with self._lock:
            left = self._gate.cooldown_left()
            if left:
                return LiveResult(0, "IDX-RATE", left)
            sid = self.source_id()
            self._gate.wait_turn(cancel)
            headers = {"User-Agent": USER_AGENT, "Accept": "text/html"}
            try:
                res = self._http(SEARCH_URL + q, headers, MAX_BYTES, cancel)
                if cancel is not None and cancel.is_set():
                    raise LiveCancelled
                body = check_response(res, self._gate)
            except HttpCancelled as e:
                raise LiveCancelled from e
            except RateLimited as e:
                self._index.mark_failure(sid, "IDX-RATE")
                return LiveResult(0, "IDX-RATE", e.seconds)
            except Refused:
                self._index.mark_failure(sid, "IDX-AUTH")
                return LiveResult(0, "IDX-AUTH")
            except HttpFailure as e:
                log.info("xdcc.eu search failed (%s)", type(e).__name__)
                self._index.mark_failure(sid, "IDX-NET")
                return LiveResult(0, "IDX-NET")
            page = parse_page(body)
            if not page.recognised or (page.rows and page.invalid / page.rows > MAX_INVALID_RATIO):
                self._index.mark_failure(sid, "IDX-FORMAT")
                return LiveResult(0, "IDX-FORMAT", invalid=page.invalid)
            return LiveResult(store_hits(self._index, self._dir, sid, page.hits), invalid=page.invalid)


__all__ = ["HOMEPAGE", "KNOWN_NETWORKS", "PUBLISHER", "SEARCH_URL", "ParsedPage", "XdccEuSearch",
           "network_port_tls", "parse_page", "query_param"]  # fmt: skip
