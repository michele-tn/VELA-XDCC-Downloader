"""Local pack index (CONTRACTS §2, §7; port of `IndexRepository.kt`).

- Idempotent upsert on the natural key (profile/network, channel, bot
  case-insensitive, pack number): re-syncing does not duplicate and
  updates ``last_seen_at``; ``first_seen_at`` stays that of the first sighting.
  On Windows ``INSERT ... ON CONFLICT DO UPDATE`` is used (SQLite >= 3.24,
  always present in the SQLite of Python 3.12+) instead of Android's
  ``INSERT OR IGNORE`` + ``UPDATE``: same semantics.
- Transactional synchronization per source: if the import fails halfway,
  no pack changes and the source keeps the time of its last success.
- Full-text search with terms already neutralized by
  :mod:`vela.data.search.query_parser`; filters, sorting and counting in SQL
  with bound parameters; ``LIMIT/OFFSET`` pagination.
- Deduplication only at presentation time (:func:`group`).

Threading: the repository has no state of its own; it uses the per-thread
connection of :class:`vela.data.database.Database`, so it can be called from
several worker threads at the same time.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import Enum, StrEnum

from vela.data.database import Database, FtsMode
from vela.data.search import file_classifier
from vela.data.search.announce_parser import ParsedPack
from vela.data.search.file_classifier import FileType, Quality
from vela.data.search.query_parser import (
    ParsedQuery,
    QueryTerm,
    split_loose,
    to_fts5_match,
    to_match,
    with_word_prefix,
)

DAY_MS = 24 * 60 * 60 * 1000
STALE_DAYS = 7
"""Beyond this age a record is "to be verified" (CONTRACTS §2, §7)."""
_BATCH = 500
_MB = 1024 * 1024


def now_ms() -> int:
    """Default clock: Unix milliseconds."""
    return time.time_ns() // 1_000_000


class SourceKind(StrEnum):
    """Kind of search source configured by the user."""

    CHANNEL_ANNOUNCE = "CHANNEL_ANNOUNCE"
    PACKLIST_URL = "PACKLIST_URL"
    FILE_IMPORT = "FILE_IMPORT"
    GLOBAL_ENDPOINT = "GLOBAL_ENDPOINT"
    """Global index from an endpoint configured by the user (M6_DESIGN §0)."""
    GLOBAL_SNAPSHOT = "GLOBAL_SNAPSHOT"
    """Global index imported from a file."""
    GLOBAL_LIVE = "GLOBAL_LIVE"
    """Results of live searches on PW Search Engine (D-051)."""

    @property
    def is_global(self) -> bool:
        return self in (SourceKind.GLOBAL_ENDPOINT, SourceKind.GLOBAL_SNAPSHOT, SourceKind.GLOBAL_LIVE)


@dataclass(frozen=True, slots=True)
class Source:
    """Pack source. ``channel`` "" = no channel; ``bot`` "" for announcements (bot = sender)."""

    kind: SourceKind
    profile_id: int
    network: str
    channel: str
    bot: str
    url: str
    label: str
    enabled: bool
    created_at: int
    last_attempt_at: int | None = None
    last_success_at: int | None = None
    last_error: str | None = None
    pack_count: int = 0
    id: int = 0


@dataclass(frozen=True, slots=True)
class PackRow:
    """Search result row; ``size_bytes`` is ``None`` if unknown."""

    id: int
    source_id: int
    profile_id: int
    network: str
    channel: str
    bot: str
    pack_number: int
    name: str
    norm_name: str
    size_bytes: int | None
    gets: int | None
    type: FileType
    quality: Quality | None
    languages: frozenset[str]
    first_seen_at: int
    last_seen_at: int


class SizeRange(Enum):
    """Size filter ranges: (minimum inclusive, maximum exclusive) in bytes."""

    UNDER_100M = (None, 100 * _MB)
    FROM_100M_TO_1G = (100 * _MB, 1024 * _MB)
    FROM_1G_TO_5G = (1024 * _MB, 5 * 1024 * _MB)
    OVER_5G = (5 * 1024 * _MB, None)

    @property
    def min_bytes(self) -> int | None:
        """Lower bound inclusive, ``None`` = none."""
        lo: int | None = self.value[0]
        return lo

    @property
    def max_bytes(self) -> int | None:
        """Upper bound exclusive, ``None`` = none."""
        hi: int | None = self.value[1]
        return hi


class SortOrder(StrEnum):
    """Result ordering."""

    RELEVANCE = "RELEVANCE"
    SIZE_DESC = "SIZE_DESC"
    SIZE_ASC = "SIZE_ASC"
    RECENT = "RECENT"


@dataclass(frozen=True, slots=True)
class PackScope:
    """Search corpus and scope (CONTRACTS §12, §14; M6_DESIGN §4).

    ``global_corpus`` false = "My sources": only packs of profiles
    (``profile_id > 0``). True = all packs, restricted by ``profile_ids``
    (``None`` = any network), ``channel`` (lowercase) and exclusions.
    """

    global_corpus: bool = False
    profile_ids: frozenset[int] | None = None
    channel: str | None = None
    excluded_profile_ids: frozenset[int] = field(default_factory=frozenset)
    excluded_channels: frozenset[tuple[int, str]] = field(default_factory=frozenset)


LOCAL_SCOPE = PackScope()


@dataclass(frozen=True, slots=True)
class SearchFilter:
    """Already-parsed query plus the filters of the collapsible panel (CONTRACTS §16)."""

    query: ParsedQuery
    types: frozenset[FileType] = field(default_factory=frozenset)
    sizes: frozenset[SizeRange] = field(default_factory=frozenset)
    qualities: frozenset[Quality] = field(default_factory=frozenset)
    languages: frozenset[str] = field(default_factory=frozenset)
    sort: SortOrder = SortOrder.RELEVANCE
    scope: PackScope = LOCAL_SCOPE

    @property
    def active_count(self) -> int:
        """Number of active filter groups (badge of the Filters button)."""
        return sum(1 for s in (self.types, self.sizes, self.qualities, self.languages) if s)


@dataclass(frozen=True, slots=True)
class GlobalRow:
    """Pack of a global index ready to be stored (``profile_id`` = -network id)."""

    profile_id: int
    network: str
    channel: str
    bot: str
    pack: int
    name: str
    size: int | None
    gets: int | None
    last_seen_ms: int | None


@dataclass(frozen=True, slots=True)
class SearchHit:
    """Result with the exposed ranking factors ("Why this order")."""

    row: PackRow
    stale: bool
    fresh: bool
    name_starts_with_query: bool


_ORDER: dict[SortOrder, str] = {
    SortOrder.RELEVANCE: "score DESC, p.last_seen_at DESC, p.id",
    SortOrder.SIZE_DESC: "p.size_bytes IS NULL, p.size_bytes DESC, p.id",
    SortOrder.SIZE_ASC: "p.size_bytes IS NULL, p.size_bytes ASC, p.id",
    SortOrder.RECENT: "p.last_seen_at DESC, p.id",
}

_UPSERT = (
    "INSERT INTO packs (source_id, profile_id, network, channel, bot, bot_key, pack_number, name, norm_name, "
    "size_bytes, gets, type, quality, languages, first_seen_at, last_seen_at) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
    "ON CONFLICT (profile_id, channel, bot_key, pack_number) DO UPDATE SET "
    "source_id = excluded.source_id, bot = excluded.bot, name = excluded.name, norm_name = excluded.norm_name, "
    "size_bytes = COALESCE(excluded.size_bytes, packs.size_bytes), gets = COALESCE(excluded.gets, packs.gets), "
    "type = excluded.type, quality = excluded.quality, languages = excluded.languages, "
    "last_seen_at = excluded.last_seen_at"
)

_SOURCE_COLUMNS = (
    "kind, profile_id, network, channel, bot, url, label, enabled, created_at, "
    "last_attempt_at, last_success_at, last_error, pack_count"
)


def _like_escape(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _like_prefix(term: str) -> str:
    return _like_escape(term) + "%"


def _source_from_row(r: sqlite3.Row) -> Source:
    return Source(
        id=int(r["id"]),
        kind=SourceKind(r["kind"]),
        profile_id=int(r["profile_id"]),
        network=str(r["network"]),
        channel=str(r["channel"]),
        bot=str(r["bot"]),
        url=str(r["url"]),
        label=str(r["label"]),
        enabled=bool(r["enabled"]),
        created_at=int(r["created_at"]),
        last_attempt_at=r["last_attempt_at"],
        last_success_at=r["last_success_at"],
        last_error=r["last_error"],
        pack_count=int(r["pack_count"]),
    )


def _pack_from_row(r: sqlite3.Row) -> PackRow:
    langs = str(r["languages"])
    return PackRow(
        id=int(r["id"]),
        source_id=int(r["source_id"]),
        profile_id=int(r["profile_id"]),
        network=str(r["network"]),
        channel=str(r["channel"]),
        bot=str(r["bot"]),
        pack_number=int(r["pack_number"]),
        name=str(r["name"]),
        norm_name=str(r["norm_name"]),
        size_bytes=r["size_bytes"],
        gets=r["gets"],
        type=FileType(r["type"]),
        quality=Quality(r["quality"]) if r["quality"] is not None else None,
        languages=frozenset(langs.split(",")) if langs else frozenset(),
        first_seen_at=int(r["first_seen_at"]),
        last_seen_at=int(r["last_seen_at"]),
    )


class IndexRepository:
    """Indexed sources and packs, search and count. ``now`` is injectable for tests."""

    def __init__(self, db: Database, now: Callable[[], int] = now_ms) -> None:
        self._db = db
        self._now = now

    # --- sources ----------------------------------------------------------------------------

    def all_sources(self) -> list[Source]:
        """Sources in creation order."""
        rows = self._db.connection().execute("SELECT * FROM sources ORDER BY created_at, id").fetchall()
        return [_source_from_row(r) for r in rows]

    def source(self, source_id: int) -> Source | None:
        """Source by id, ``None`` if absent."""
        r = self._db.connection().execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        return _source_from_row(r) if r is not None else None

    def add_source(self, source: Source) -> int:
        """Insert a source (``id`` ignored) and return its id."""
        with self._db.transaction() as conn:
            cur = conn.execute(
                f"INSERT INTO sources ({_SOURCE_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                self._source_values(source),
            )
            if cur.lastrowid is None:
                raise sqlite3.DatabaseError("source insert returned no id")
            return int(cur.lastrowid)

    def update_source(self, source: Source) -> None:
        """Update all fields of the source with the same id."""
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE sources SET kind = ?, profile_id = ?, network = ?, channel = ?, bot = ?, url = ?, label = ?, "
                "enabled = ?, created_at = ?, last_attempt_at = ?, last_success_at = ?, last_error = ?, "
                "pack_count = ? WHERE id = ?",
                (*self._source_values(source), source.id),
            )

    @staticmethod
    def _source_values(s: Source) -> tuple[object, ...]:
        return (
            s.kind.value, s.profile_id, s.network, s.channel, s.bot, s.url, s.label, int(s.enabled), s.created_at,
            s.last_attempt_at, s.last_success_at, s.last_error, s.pack_count,
        )  # fmt: skip

    def delete_source(self, source_id: int) -> None:
        """Delete the source and its packs (explicit user action)."""
        with self._db.transaction() as conn:
            self._fts_delete_where(conn, "source_id = ?", (source_id,))
            conn.execute("DELETE FROM packs WHERE source_id = ?", (source_id,))
            conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))

    def mark_failure(self, source_id: int, code: str) -> None:
        """Record a failed attempt (code ``AREA-NNN``) without touching the existing packs."""
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE sources SET last_attempt_at = ?, last_error = ? WHERE id = ?", (self._now(), code, source_id)
            )

    def total_packs(self) -> int:
        """Total number of indexed packs."""
        return int(self._db.connection().execute("SELECT COUNT(*) FROM packs").fetchone()[0])

    # --- importazione -----------------------------------------------------------------------

    def ingest(
        self,
        source_id: int,
        items: Iterable[ParsedPack],
        default_bot: str | None,
        mark_success: bool = True,
    ) -> int:
        """Transactional upsert of a source's packs; returns the number of packs written.

        ``default_bot`` is the source's bot (packlist) or the sender of the
        announcement; packs without a bot are discarded. If iteration or
        writing fails, the transaction is rolled back and no pack changes.
        """
        with self._db.transaction() as conn:
            r = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
            if r is None:
                return 0
            src = _source_from_row(r)
            t = self._now()
            written = 0
            batch: list[tuple[object, ...]] = []
            for p in items:
                bot = (p.bot if p.bot is not None else default_bot or "").strip()
                if not bot:
                    continue
                traits = file_classifier.classify(p.name)
                batch.append((
                    src.id, src.profile_id, src.network, src.channel, bot, bot.lower(), p.number, p.name,
                    file_classifier.normalize(p.name), p.size_bytes, p.gets, traits.type.value,
                    traits.quality.value if traits.quality is not None else None,
                    ",".join(sorted(traits.languages)), t, t,
                ))  # fmt: skip
                if len(batch) >= _BATCH:
                    written += self._write_batch(conn, batch)
                    batch.clear()
            if batch:
                written += self._write_batch(conn, batch)
            if mark_success:
                count = int(conn.execute("SELECT COUNT(*) FROM packs WHERE source_id = ?", (src.id,)).fetchone()[0])
                conn.execute(
                    "UPDATE sources SET last_attempt_at = ?, last_success_at = ?, last_error = NULL, pack_count = ? "
                    "WHERE id = ?",
                    (t, t, count, src.id),
                )
            return written

    def prune_older_than(self, days: int) -> int:
        """Explicit pruning of records not seen for more than ``days`` days (only on user action)."""
        before = self._now() - days * DAY_MS
        with self._db.transaction() as conn:
            self._fts_delete_where(conn, "last_seen_at < ?", (before,))
            cur = conn.execute("DELETE FROM packs WHERE last_seen_at < ?", (before,))
            return int(cur.rowcount)

    # --- global index (M6_DESIGN §3, point 4) ----------------------------------------------------

    def apply_global(
        self,
        source_id: int,
        rows: Iterable[GlobalRow],
        deletes: Iterable[tuple[int, str, str, int]],
        full: bool,
    ) -> int:
        """Apply a snapshot (``full``: complete replacement) or a delta (upsert + delete) in one transaction.

        ``rows``/``deletes`` already have ``profile_id = -network id`` (M6_DESIGN §4). If anything
        fails the transaction is rolled back and the previous index stays intact.
        Returns the number of packs of the source after applying.
        """
        with self._db.transaction() as conn:
            t = self._now()
            if full:
                self._fts_delete_where(conn, "source_id = ?", (source_id,))
                conn.execute("DELETE FROM packs WHERE source_id = ?", (source_id,))
            else:
                for pid, channel, bot, number in deletes:
                    cond = "profile_id = ? AND channel = ? AND bot_key = ? AND pack_number = ? AND source_id = ?"
                    key = (pid, channel, bot.lower(), number, source_id)
                    self._fts_delete_where(conn, cond, key)
                    conn.execute(f"DELETE FROM packs WHERE {cond}", key)
            batch: list[tuple[object, ...]] = []
            for r in rows:
                traits = file_classifier.classify(r.name)
                seen = r.last_seen_ms if r.last_seen_ms is not None else t
                batch.append((
                    source_id, r.profile_id, r.network, r.channel, r.bot, r.bot.lower(), r.pack, r.name,
                    file_classifier.normalize(r.name), r.size, r.gets, traits.type.value,
                    traits.quality.value if traits.quality is not None else None,
                    ",".join(sorted(traits.languages)), seen, seen,
                ))  # fmt: skip
                if len(batch) >= _BATCH:
                    self._write_batch(conn, batch)
                    batch.clear()
            if batch:
                self._write_batch(conn, batch)
            count = int(conn.execute("SELECT COUNT(*) FROM packs WHERE source_id = ?", (source_id,)).fetchone()[0])
            conn.execute(
                "UPDATE sources SET last_attempt_at = ?, last_success_at = ?, last_error = NULL, pack_count = ? "
                "WHERE id = ?",
                (t, t, count, source_id),
            )
            return count

    def global_pack_count(self) -> int:
        """Packs of the global corpus (all packs: user sources and global indexes)."""
        return self.total_packs()

    # --- full-text index maintenance ----------------------------------------------------------
    #
    # The FTS index (external content on `packs`) is updated here, in blocks and in the same
    # transaction as the writes to `packs`, instead of with per-row triggers (see database.py).
    # Rules of the two engines:
    # - FTS5: to remove a row, pass the *indexed* value with the 'delete' command;
    # - FTS4: DELETE by docid, executed *before* modifying `packs` (it reads the text from there).
    # Removals always precede the modification of `packs`, insertions follow it.

    def _fts_delete_where(self, conn: sqlite3.Connection, cond: str, args: tuple[object, ...]) -> None:
        mode = self._db.fts_mode
        if mode is FtsMode.FTS5:
            conn.execute(
                f"INSERT INTO packs_fts(packs_fts, rowid, name) SELECT 'delete', id, name FROM packs WHERE {cond}",
                args,
            )
        elif mode is FtsMode.FTS4:
            conn.execute(f"DELETE FROM packs_fts WHERE docid IN (SELECT id FROM packs WHERE {cond})", args)

    def _write_batch(self, conn: sqlite3.Connection, batch: list[tuple[object, ...]]) -> int:
        """Upsert a block, updating the full-text index only for new or renamed rows."""
        mode = self._db.fts_mode
        if mode is FtsMode.LIKE:
            conn.executemany(_UPSERT, batch)
            return len(batch)
        # Existing rows of the block with a different name: a single query with the natural keys
        # (profile_id, channel, bot_key, pack_number = positions 1, 3, 5, 6; name = position 7).
        keys: list[object] = []
        for row in batch:
            keys += (row[1], row[3], row[5], row[6], row[7])
        values = ",".join(["(?, ?, ?, ?, ?)"] * len(batch))
        renamed: dict[int, str] = {}
        for r in conn.execute(
            f"WITH k(profile_id, channel, bot_key, pack_number, name) AS (VALUES {values}) "
            "SELECT p.id, p.name FROM k JOIN packs p ON p.profile_id = k.profile_id AND p.channel = k.channel "
            "AND p.bot_key = k.bot_key AND p.pack_number = k.pack_number WHERE p.name <> k.name",
            keys,
        ):
            renamed.setdefault(int(r[0]), str(r[1]))
        max_before = int(conn.execute("SELECT COALESCE(MAX(id), 0) FROM packs").fetchone()[0])
        if renamed:
            if mode is FtsMode.FTS5:
                conn.executemany(
                    "INSERT INTO packs_fts(packs_fts, rowid, name) VALUES ('delete', ?, ?)", list(renamed.items())
                )
            else:
                conn.executemany("DELETE FROM packs_fts WHERE docid = ?", [(i,) for i in renamed])
        conn.executemany(_UPSERT, batch)
        # AUTOINCREMENT: new rows have an id greater than the previous maximum.
        conn.execute("INSERT INTO packs_fts(rowid, name) SELECT id, name FROM packs WHERE id > ?", (max_before,))
        if renamed:
            conn.executemany(
                "INSERT INTO packs_fts(rowid, name) SELECT id, name FROM packs WHERE id = ?", [(i,) for i in renamed]
            )
        return len(batch)

    # --- search -----------------------------------------------------------------------------

    def search(self, flt: SearchFilter, limit: int, offset: int) -> list[SearchHit]:
        """Page of results; empty list if the query has no included terms.

        Transparent relevance (DECISIONS D-019): +2 for data seen in the last
        24 h, +1 for a normalized name starting with the first term; ties go
        to the most recent.
        """
        if flt.query.is_empty:
            return []
        t = self._now()
        where, args = self._where(flt)
        first = flt.query.include[0].text
        sql = (
            "SELECT p.*, ((p.last_seen_at >= ?) * 2 + (p.norm_name LIKE ? ESCAPE '\\')) AS score "
            f"FROM {self._from()} WHERE {where} ORDER BY {_ORDER[flt.sort]} LIMIT ? OFFSET ?"
        )
        params: list[object] = [t - DAY_MS, _like_prefix(first), *args, limit, offset]
        rows = self._db.connection().execute(sql, params).fetchall()
        hits: list[SearchHit] = []
        for r in rows:
            row = _pack_from_row(r)
            hits.append(
                SearchHit(
                    row=row,
                    stale=row.last_seen_at < t - STALE_DAYS * DAY_MS,
                    fresh=row.last_seen_at >= t - DAY_MS,
                    name_starts_with_query=row.norm_name.startswith(first),
                )
            )
        return hits

    def count(self, flt: SearchFilter) -> int:
        """Count for the "Show N results" preview and the compact bar."""
        if flt.query.is_empty:
            return 0
        where, args = self._where(flt)
        row = self._db.connection().execute(f"SELECT COUNT(*) FROM {self._from()} WHERE {where}", args).fetchone()
        return int(row[0])

    def _from(self) -> str:
        """FTS drives the query through a JOIN (as on Android): measured on 200 000 packs, the form
        ``p.id IN (SELECT rowid ... MATCH ?)`` spent most of its time building the IN list (D-055)."""
        if self._db.fts_mode is FtsMode.LIKE:
            return "packs p"
        return "packs_fts JOIN packs p ON p.id = packs_fts.rowid"

    def _text_clause(self, terms: tuple[QueryTerm, ...], negate: bool) -> tuple[str, list[object]]:
        mode = self._db.fts_mode
        if not negate:
            terms = with_word_prefix(terms)
        if mode is FtsMode.LIKE:
            # Fallback without FTS: each term as a substring of the normalized name.
            parts = ["p.norm_name LIKE ? ESCAPE '\\'" for _ in terms]
            args: list[object] = ["%" + _like_escape(t.text) + "%" for t in terms]
            clause = "(" + " AND ".join(parts) + ")"
            return (f"NOT {clause}" if negate else clause), args
        loose: tuple[QueryTerm, ...] = ()
        if not negate:
            terms, loose = split_loose(terms)
        expr = to_fts5_match(terms) if mode is FtsMode.FTS5 else to_match(terms)
        # Included terms: the table joined by _from(); exclusions: a subquery.
        clause = "p.id NOT IN (SELECT rowid FROM packs_fts WHERE packs_fts MATCH ?)" if negate else "packs_fts MATCH ?"
        args = [expr]
        for t in loose:  # D-055: numbers and short terms inside words ("4" in "v4.8")
            clause += " AND p.norm_name LIKE ? ESCAPE '\\'"
            args.append("%" + _like_escape(t.text) + "%")
        return clause, args

    def _where(self, f: SearchFilter) -> tuple[str, list[object]]:
        parts: list[str] = []
        args: list[object] = []
        clause, a = self._text_clause(f.query.include, negate=False)
        parts.append(clause)
        args += a
        for ex in f.query.exclude:
            clause, a = self._text_clause((ex,), negate=True)
            parts.append(clause)
            args += a
        if f.types:
            values = sorted(t.value for t in f.types)
            parts.append("p.type IN (" + ",".join("?" * len(values)) + ")")
            args += values
        if f.qualities:
            values = sorted(q.value for q in f.qualities)
            parts.append("p.quality IN (" + ",".join("?" * len(values)) + ")")
            args += values
        if f.sizes:
            ranges: list[str] = []
            for rng in sorted(f.sizes, key=lambda s: s.name):
                c = ["p.size_bytes IS NOT NULL"]
                if rng.min_bytes is not None:
                    c.append("p.size_bytes >= ?")
                    args.append(rng.min_bytes)
                if rng.max_bytes is not None:
                    c.append("p.size_bytes < ?")
                    args.append(rng.max_bytes)
                ranges.append("(" + " AND ".join(c) + ")")
            parts.append("(" + " OR ".join(ranges) + ")")
        sc = f.scope
        if not sc.global_corpus:
            parts.append("p.profile_id > 0")
        else:
            if sc.profile_ids is not None:
                ids = sorted(sc.profile_ids)
                parts.append("p.profile_id IN (" + (",".join("?" * len(ids)) or "NULL") + ")")
                args += ids
            if sc.channel is not None:
                parts.append("lower(p.channel) = ?")
                args.append(sc.channel)
            if sc.excluded_profile_ids:
                ids = sorted(sc.excluded_profile_ids)
                parts.append("p.profile_id NOT IN (" + ",".join("?" * len(ids)) + ")")
                args += ids
            if sc.excluded_channels:
                pairs = sorted(sc.excluded_channels)
                rows = ",".join(["(?, ?)"] * len(pairs))
                parts.append(f"(p.profile_id, lower(p.channel)) NOT IN (VALUES {rows})")
                for pid, ch in pairs:
                    args += [pid, ch]
        if f.languages:
            langs = sorted(f.languages)
            parts.append("(" + " OR ".join("(',' || p.languages || ',') LIKE ?" for _ in langs) + ")")
            args += [f"%,{lang},%" for lang in langs]
        return " AND ".join(parts), args


def group(hits: list[SearchHit]) -> list[list[SearchHit]]:
    """Grouping "same file, N sources" (CONTRACTS §7).

    Key: normalized name + size when known; without a size the pack stays
    alone. Group order follows the first element encountered; within a group
    the recommended (first) one is the freshest data.
    """
    groups: dict[str, list[SearchHit]] = {}
    for h in hits:
        key = f"{h.row.norm_name}|{h.row.size_bytes}" if h.row.size_bytes is not None else f"id:{h.row.id}"
        groups.setdefault(key, []).append(h)
    return [sorted(g, key=lambda h: h.row.last_seen_at, reverse=True) for g in groups.values()]


__all__ = [
    "DAY_MS",
    "LOCAL_SCOPE",
    "STALE_DAYS",
    "GlobalRow",
    "IndexRepository",
    "PackRow",
    "PackScope",
    "SearchFilter",
    "SearchHit",
    "SizeRange",
    "SortOrder",
    "Source",
    "SourceKind",
    "group",
    "now_ms",
]
