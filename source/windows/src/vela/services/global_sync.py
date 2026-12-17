"""Global index synchronization (CONTRACTS §11, M6_DESIGN.md §3).

User-chosen sources: endpoints with a manifest in the "VELA Global
Index" v1 format, or snapshots imported from files. No default address
(M6_DESIGN §0).

Phases per source: ``CHECKING`` (manifest with conditional requests) →
``DOWNLOADING`` (delta if applicable, otherwise full; staging on disk with
``Range``/``If-Range`` resume) → ``VALIDATING`` (size, SHA-256,
decompression with limits, schema, counts) → ``APPLYING`` (one transaction:
packs, channel list and state together) → ``IDLE``. Any error leaves the
previous index intact. Retryable errors use ``Retry-After`` and exponential
backoff with jitter, never immediate retries in a loop.

The logic is synchronous (:meth:`GlobalSync.sync_blocking`) and runs in a
worker thread; the async adapters call it with ``asyncio.to_thread``.
"""

from __future__ import annotations

import hashlib
import http.client
import logging
import random
import shutil
import sqlite3
import ssl
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.client import HTTPMessage
from pathlib import Path
from typing import IO
from urllib.parse import urlsplit

from vela import __version__
from vela.brand import NAME
from vela.core_dcc.address_policy import check_host
from vela.core_irc.flow import StateValue
from vela.data.database import Database
from vela.data.directory import DirectoryRepository, FeedNetwork
from vela.data.global_index import GlobalData, GlobalFormatError, Manifest, ManifestPart, decode_bytes, parse_data
from vela.data.global_index import parse_manifest as _parse_manifest
from vela.data.global_store import GlobalSourceState, GlobalStore, SyncState
from vela.data.index_repository import GlobalRow, IndexRepository, Source, SourceKind, now_ms

log = logging.getLogger(__name__)

MINUTE_MS = 60_000
HOUR_MS = 60 * MINUTE_MS
DAY_MS = 24 * HOUR_MS
MIN_INTERVAL_MS = 15 * MINUTE_MS
MAX_BACKOFF_MS = DAY_MS
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_SNAPSHOT_FILE = 1024 * 1024 * 1024
MAX_ATTEMPTS = 3
TIMEOUT_S = 30.0
_CHUNK = 64 * 1024
_MB = 1024 * 1024
USER_AGENT = f"{NAME}/{__version__} (XDCC client; +https://github.com/michele-tn)"


# --- HTTP ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HttpResult:
    status: int
    headers: dict[str, str]
    body: bytes
    complete: bool
    """False if the connection closed before ``Content-Length``."""


class HttpFailure(Exception):
    """Network error (DNS, connection, TLS, timeout, host not allowed)."""


class HttpCancelled(Exception):
    """The caller cancelled the request while the answer was being read."""


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects allowed only to the same host and the http/https scheme (anti-SSRF, M6_DESIGN §2)."""

    def redirect_request(  # noqa: PLR0917 - signature imposed by the standard library
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        if new.scheme not in ("http", "https") or (new.hostname or "").lower() != (old.hostname or "").lower():
            raise urllib.error.HTTPError(newurl, code, "redirect to another host refused", headers, None)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class UrllibHttp:
    """GET with size limits; no cookies, no credentials."""

    def __init__(self, allow_local_hosts: Callable[[], bool]) -> None:
        self._allow_local = allow_local_hosts
        self._opener = urllib.request.build_opener(_SameHostRedirect())

    def get(
        self,
        url: str,
        headers: dict[str, str],
        max_bytes: int,
        cancel: threading.Event | None = None,
        timeout_s: float = TIMEOUT_S,
    ) -> HttpResult:
        """``cancel`` is checked between blocks: once set, reading stops and ``HttpCancelled`` is raised."""
        host = urlsplit(url).hostname or ""
        if not check_host(host, self._allow_local()).allowed:
            raise HttpFailure(f"host not allowed: {host}")
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity", **headers})
        try:
            with self._opener.open(req, timeout=timeout_s) as resp:
                return self._read(resp.status, resp, max_bytes, cancel)
        except urllib.error.HTTPError as e:
            body = e.read(4096) if e.fp is not None else b""
            return HttpResult(e.code, {k.lower(): v for k, v in e.headers.items()} if e.headers else {}, body, True)
        except urllib.error.URLError as e:
            raise HttpFailure(type(e.reason).__name__) from e
        except (TimeoutError, ssl.SSLError, http.client.HTTPException, OSError) as e:
            raise HttpFailure(type(e).__name__) from e

    @staticmethod
    def _read(
        status: int, resp: http.client.HTTPResponse, max_bytes: int, cancel: threading.Event | None = None
    ) -> HttpResult:
        headers = {k.lower(): v for k, v in resp.headers.items()}
        buf = bytearray()
        complete = True
        try:
            while chunk := resp.read1(_CHUNK):  # what is available: cancellation is checked often
                if cancel is not None and cancel.is_set():
                    raise HttpCancelled
                buf += chunk
                if len(buf) > max_bytes:
                    raise HttpFailure("response over the limit")
        except http.client.IncompleteRead as e:
            buf += e.partial
            complete = False
        except (TimeoutError, ConnectionError):
            complete = False
        declared = headers.get("content-length")
        if complete and declared is not None and declared.isdigit() and len(buf) < int(declared):
            complete = False
        return HttpResult(status, headers, bytes(buf), complete)


Http = Callable[[str, dict[str, str], int], HttpResult]


# --- outcomes ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SyncReport:
    state: SyncState
    error: str | None = None
    busy: bool = False
    bytes: int = 0


class _Retry(Exception):
    def __init__(self, code: str, retry_after_ms: int = 0) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after_ms = retry_after_ms


class _Final(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def parse_retry_after(value: str | None, now: int) -> int:
    """``Retry-After`` in seconds or HTTP date (RFC 9110 §10.2.3) → milliseconds to wait, 0 if absent."""
    if not value:
        return 0
    v = value.strip()
    if v.isdigit():
        return int(v) * 1000
    try:
        when = parsedate_to_datetime(v)
    except (TypeError, ValueError):
        return 0
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0, int(when.timestamp() * 1000) - now)


def month_key(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m")


# --- engine ------------------------------------------------------------------------------------


class GlobalSync:
    """Single writer of the global sources. Only one active synchronization per source."""

    def __init__(
        self,
        db: Database,
        index: IndexRepository,
        directory: DirectoryRepository,
        store: GlobalStore,
        work_dir: Path,
        *,
        interval_min: Callable[[], int],
        budget_mb: Callable[[], int],
        http: Http,
        now: Callable[[], int] = now_ms,
        rand: Callable[[], float] = random.random,
    ) -> None:
        self._db = db
        self._index = index
        self._dir = directory
        self._store = store
        self._work = work_dir
        self._interval_min = interval_min
        self._budget_mb = budget_mb
        self._http = http
        self._now = now
        self._rand = rand
        self._lock = threading.Lock()
        self._active: set[int] = set()
        self.states: StateValue[dict[int, SyncState]] = StateValue({})
        """Current state per source (for the UI); updated at every phase."""

    # --- source management --------------------------------------------------------------------

    def add_endpoint(self, url: str, label: str = "") -> int:
        """New endpoint source (URL already chosen by the user, with a declaration of the right to use it)."""
        u = url.strip()
        parts = urlsplit(u)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise GlobalFormatError("IDX-URL", "address is not http/https")
        t = self._now()
        with self._db.transaction():
            sid = self._index.add_source(
                Source(SourceKind.GLOBAL_ENDPOINT, 0, parts.hostname, "", "", u, label or parts.hostname, True, t)
            )
            self._store.put(GlobalSourceState(sid, u, parts.hostname, "", SyncState.IDLE, next_check_at=t))
        return sid

    def remove(self, source_id: int) -> None:
        with self._db.transaction():
            self._index.delete_source(source_id)
            self._store.delete(source_id)
        shutil.rmtree(self._work / str(source_id), ignore_errors=True)
        self._publish(source_id, None)

    def delete_all(self) -> None:
        """"Disable and delete global index": global sources, packs, feed channels, files."""
        for src in self._index.all_sources():
            if src.kind.is_global:
                self.remove(src.id)
        self._dir.delete_feed_entries()
        shutil.rmtree(self._work, ignore_errors=True)

    def import_file(self, path: Path) -> tuple[int, SyncReport]:
        """Snapshot from a file (new ``GLOBAL_SNAPSHOT`` source). Without a manifest there is no hash to verify."""
        try:
            if path.stat().st_size > MAX_SNAPSHOT_FILE:
                return 0, SyncReport(SyncState.ERROR_FINAL, "IDX-SIZE")
            raw = path.read_bytes()
        except OSError:
            return 0, SyncReport(SyncState.ERROR_FINAL, "IDX-FILE")
        try:
            data = parse_data(decode_bytes(raw))
        except GlobalFormatError as e:
            return 0, SyncReport(SyncState.ERROR_FINAL, e.code)
        if data.is_delta:
            return 0, SyncReport(SyncState.ERROR_FINAL, "IDX-FORMAT")
        t = self._now()
        try:
            with self._db.transaction():
                sid = self._index.add_source(Source(SourceKind.GLOBAL_SNAPSHOT, 0, "", "", "", "", path.name, True, t))
                self._store.put(GlobalSourceState(sid, "", path.stem, "", SyncState.IDLE))
                self._apply(sid, data, full=True, version=data.version, extra={"last_check_at": t})
        except _Retry as e:
            return 0, SyncReport(SyncState.ERROR_FINAL, e.code)
        self._save_last_good(sid, raw)
        self._publish(sid, SyncState.IDLE)
        return sid, SyncReport(SyncState.IDLE, None, bytes=len(raw))

    # --- scheduling ---------------------------------------------------------------------------

    def interval_ms(self) -> int | None:
        m = self._interval_min()
        return None if m <= 0 else max(m * MINUTE_MS, MIN_INTERVAL_MS)

    def _jitter(self, base: int) -> int:
        spread = min(10 * MINUTE_MS, base // 6)
        return int((self._rand() * 2 - 1) * spread)

    def next_after_success(self) -> int | None:
        iv = self.interval_ms()
        return None if iv is None else self._now() + iv + self._jitter(iv)

    def next_after_error(self, error_count: int, retry_after_ms: int) -> int:
        iv = self.interval_ms() or HOUR_MS
        backoff = min(iv, MIN_INTERVAL_MS << min(max(0, error_count - 1), 16))
        wait = min(max(retry_after_ms, backoff), MAX_BACKOFF_MS)
        return self._now() + wait + abs(self._jitter(wait))

    def due_sources(self) -> list[int]:
        """Endpoints to check now (time passed, or never checked)."""
        t = self._now()
        out: list[int] = []
        for st in self._store.all():
            if not st.manifest_url or st.state in (SyncState.DISABLED, SyncState.ERROR_FINAL):
                continue
            if self.interval_ms() is None and st.last_check_at is not None:
                continue
            if st.next_check_at is None or st.next_check_at <= t:
                out.append(st.source_id)
        return out

    # --- synchronization ----------------------------------------------------------------------

    def sync_blocking(self, source_id: int, forced: bool = False) -> SyncReport:
        """One full synchronization of the source; declared no-op if one is already running."""
        with self._lock:
            if source_id in self._active:
                return SyncReport(self.states.value.get(source_id, SyncState.IDLE), busy=True)
            self._active.add(source_id)
        try:
            return self._sync(source_id, forced)
        finally:
            with self._lock:
                self._active.discard(source_id)

    def _sync(self, source_id: int, forced: bool) -> SyncReport:
        st = self._store.get(source_id)
        if st is None or not st.manifest_url:
            return SyncReport(SyncState.ERROR_FINAL, "IDX-SYNC")
        t = self._now()
        if st.month_key != month_key(t):
            st = replace(st, month_key=month_key(t), bytes_month=0, month_started_at=t)
            self._store.put(st)
        self._set(source_id, SyncState.CHECKING)
        downloaded = 0
        try:
            manifest, st = self._check(st)
            if manifest is None:
                self._store.update(
                    source_id, state=SyncState.IDLE, last_check_at=t, next_check_at=self.next_after_success(),
                    error_count=0, last_error=None,
                )  # fmt: skip
                self._publish(source_id, SyncState.IDLE)
                return SyncReport(SyncState.IDLE)
            part, full = self._choose(manifest, st.installed_version)
            if full and not forced and self._over_budget(st, part.size):
                raise _Retry("IDX-BUDGET", DAY_MS)
            self._set(source_id, SyncState.DOWNLOADING)
            raw = self._download(source_id, part)
            downloaded = len(raw)
            self._set(source_id, SyncState.VALIDATING)
            data = self._validate(raw, part, manifest, full, st.installed_version)
            self._set(source_id, SyncState.APPLYING)
            self._apply(
                source_id, data, full=full, version=manifest.version,
                extra={
                    "last_check_at": t, "next_check_at": self.next_after_success(), "error_count": 0,
                    "bytes_last": downloaded, "bytes_month": st.bytes_month + downloaded, "month_key": st.month_key,
                    "month_started_at": st.month_started_at, "publisher": manifest.publisher,
                    "homepage": manifest.homepage, "etag": st.etag, "last_modified": st.last_modified,
                },
            )  # fmt: skip
            self._save_last_good(source_id, raw)
            self._staging(source_id).unlink(missing_ok=True)
            self._publish(source_id, SyncState.IDLE)
            return SyncReport(SyncState.IDLE, bytes=downloaded)
        except _Retry as e:
            return self._fail(source_id, SyncState.ERROR_RETRYABLE, e.code, e.retry_after_ms, downloaded)
        except _Final as e:
            return self._fail(source_id, SyncState.ERROR_FINAL, e.code, 0, downloaded)

    def _fail(self, source_id: int, state: SyncState, code: str, retry_after: int, downloaded: int) -> SyncReport:
        cur = self._store.get(source_id)
        count = (cur.error_count if cur else 0) + 1
        nxt = self.next_after_error(count, retry_after) if state is SyncState.ERROR_RETRYABLE else None
        self._store.update(
            source_id, state=state, last_error=code, error_count=count, last_check_at=self._now(), next_check_at=nxt,
            bytes_last=downloaded, bytes_month=(cur.bytes_month if cur else 0) + downloaded,
        )  # fmt: skip
        self._index.mark_failure(source_id, code)
        log.info("global index: source %d %s (%s)", source_id, state.value, code)
        self._publish(source_id, state)
        return SyncReport(state, code, bytes=downloaded)

    def _status_error(self, res: HttpResult) -> Exception:
        if res.status == 401:
            return _Final("IDX-AUTH")
        if res.status == 403:
            return _Retry("IDX-AUTH")
        if res.status == 429:
            return _Retry("IDX-RATE", parse_retry_after(res.headers.get("retry-after"), self._now()))
        if res.status == 503:
            return _Retry("IDX-SYNC", parse_retry_after(res.headers.get("retry-after"), self._now()))
        return _Retry("IDX-SYNC")

    def _get(self, url: str, headers: dict[str, str], max_bytes: int) -> HttpResult:
        try:
            return self._http(url, headers, max_bytes)
        except HttpFailure as e:
            raise _Retry("IDX-SYNC") from e

    def _check(self, st: GlobalSourceState) -> tuple[Manifest | None, GlobalSourceState]:
        headers: dict[str, str] = {}
        if st.installed_version is not None:
            if st.etag:
                headers["If-None-Match"] = st.etag
            if st.last_modified:
                headers["If-Modified-Since"] = st.last_modified
        res = self._get(st.manifest_url, headers, MAX_MANIFEST_BYTES)
        if res.status == 304:
            return None, st
        if res.status != 200:
            raise self._status_error(res)
        if not res.complete:
            raise _Retry("IDX-SYNC")
        try:
            manifest = _parse_manifest(decode_bytes(res.body), st.manifest_url)
        except GlobalFormatError as e:
            raise _Final(e.code) from e
        st = replace(st, etag=res.headers.get("etag"), last_modified=res.headers.get("last-modified"))
        self._store.update(st.source_id, etag=st.etag, last_modified=st.last_modified, publisher=manifest.publisher,
                           homepage=manifest.homepage)  # fmt: skip
        if st.installed_version is not None and manifest.version == st.installed_version:
            return None, st
        return manifest, st

    @staticmethod
    def _choose(m: Manifest, installed: int | None) -> tuple[ManifestPart, bool]:
        if m.delta is not None and installed is not None and m.delta.base_version == installed:
            return m.delta, False
        return m.full, True

    def _over_budget(self, st: GlobalSourceState, size: int) -> bool:
        budget = self._budget_mb()
        return budget > 0 and st.bytes_month + size > budget * _MB

    def _staging(self, source_id: int) -> Path:
        return self._work / str(source_id) / "staging.part"

    def _download(self, source_id: int, part: ManifestPart) -> bytes:
        staging = self._staging(source_id)
        staging.parent.mkdir(parents=True, exist_ok=True)
        staging.unlink(missing_ok=True)
        validator: str | None = None
        resumable = False
        for _attempt in range(MAX_ATTEMPTS):
            have = staging.stat().st_size if staging.exists() else 0
            headers: dict[str, str] = {}
            if have and resumable:
                headers["Range"] = f"bytes={have}-"
                if validator:
                    headers["If-Range"] = validator
            res = self._get(part.url, headers, part.size + 1)
            if res.status == 206 and have and resumable:
                mode = "ab"
            elif res.status == 200:
                mode = "wb"
            else:
                raise self._status_error(res)
            with staging.open(mode) as fh:
                fh.write(res.body)
            if res.complete:
                return staging.read_bytes()
            validator = res.headers.get("etag") or res.headers.get("last-modified")
            resumable = res.headers.get("accept-ranges", "").lower() == "bytes" or validator is not None
        raise _Retry("IDX-SYNC")

    @staticmethod
    def _validate(raw: bytes, part: ManifestPart, m: Manifest, full: bool, installed: int | None) -> GlobalData:
        if len(raw) != part.size or hashlib.sha256(raw).hexdigest() != part.sha256:
            raise _Retry("IDX-HASH")
        try:
            data = parse_data(decode_bytes(raw))
        except GlobalFormatError as e:
            raise (_Final(e.code) if e.code == "IDX-SCHEMA" else _Retry(e.code)) from e
        records = len(data.packs) + data.skipped
        if data.version != m.version or data.is_delta == full:
            raise _Retry("IDX-FORMAT")
        if full:
            if part.packs is not None and records != part.packs:
                raise _Retry("IDX-FORMAT")
        else:
            if data.base_version != installed:
                raise _Retry("IDX-FORMAT")
            if (part.upserts is not None and records != part.upserts) or (
                part.deletes is not None and len(data.deletes) != part.deletes
            ):
                raise _Retry("IDX-FORMAT")
        return data

    def _apply(self, source_id: int, data: GlobalData, *, full: bool, version: int, extra: dict[str, object]) -> None:
        """Packs, channel list and state in a single transaction (CONTRACTS §11, ``APPLYING``)."""
        feed = [
            FeedNetwork(n.name, n.host, n.port, n.tls, tuple((c.name, c.removed) for c in n.channels))
            for n in data.networks
        ]
        try:
            with self._db.transaction():
                ids = self._dir.network_ids_by_name()
                ids.update(self._dir.apply_feed(feed, full))
                rows = [
                    GlobalRow(
                        -ids[p.network.lower()], p.network, p.channel, p.bot, p.pack, p.name, p.size, p.gets,
                        p.last_seen_ms,
                    )
                    for p in data.packs
                    if p.network.lower() in ids
                ]
                deletes = [
                    (-ids[k.network.lower()], k.channel, k.bot, k.pack)
                    for k in data.deletes
                    if k.network.lower() in ids
                ]
                self._index.apply_global(source_id, rows, deletes, full)
                self._store.update(source_id, state=SyncState.IDLE, installed_version=version, last_error=None, **extra)
        except sqlite3.Error as e:  # the transaction is rolled back: previous index intact
            log.warning("global index: apply rolled back for source %d (%s)", source_id, type(e).__name__)
            raise _Retry("IDX-SYNC") from e

    def _save_last_good(self, source_id: int, raw: bytes) -> None:
        """Copy of the last valid data for manual restore (M6_DESIGN §3, point 4)."""
        target = self._work / str(source_id) / "last-good.bin"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(raw)
            tmp.replace(target)
        except OSError as e:
            log.warning("global index: restore copy not saved (%s)", type(e).__name__)

    # --- state for the UI ---------------------------------------------------------------------

    def _set(self, source_id: int, state: SyncState) -> None:
        self._store.update(source_id, state=state)
        self._publish(source_id, state)

    def _publish(self, source_id: int, state: SyncState | None) -> None:
        cur = dict(self.states.value)
        if state is None:
            cur.pop(source_id, None)
        else:
            cur[source_id] = state
        self.states.set(cur)


__all__ = [
    "USER_AGENT",
    "GlobalSync",
    "HttpFailure",
    "HttpResult",
    "SyncReport",
    "UrllibHttp",
    "month_key",
    "parse_retry_after",
]
