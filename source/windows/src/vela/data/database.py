"""Single SQLite database of the Windows app with versioned migrations (CONTRACTS §3, §9).

Design choices (also recorded in the milestone report):

- **A single file** (``vela.db``) in the base folder injected by the caller
  (the user data folder in production, ``tmp_path`` in tests).
- **Schema version** in ``PRAGMA user_version``. Each migration is a
  function applied in one transaction together with the ``user_version``
  update: all or nothing, safe to re-run. Never destructive: no ``DROP`` of
  user data; a database with a version newer than the known one is
  rejected (:class:`SchemaTooNewError`), never recreated.
- **Pre-migration backup** (CONTRACTS §9, Windows): if the file exists and
  already has a schema (``user_version`` > 0), it is copied before migrating
  with the SQLite backup API to ``vela.db.bak-v<version>``.
- **Full-text index**: the Windows specification requires FTS5. Availability
  is checked at runtime by creating a virtual table in an in-memory database
  (:func:`detect_fts_mode`); if FTS5 is missing it falls back to FTS4 and,
  as a last resort, to ``LIKE`` on the normalized name (slower and with
  "substring" semantics instead of "word"). The mode chosen at creation is
  stored in the ``meta`` table and stays the file's mode: if a later runtime
  does not support it, opening fails with :class:`FtsUnavailableError`
  instead of silently degrading.
- **Threads**: one connection per thread (``threading.local``), WAL mode and
  ``busy_timeout``: searches from UI threads can read while another thread
  imports a packlist. Each connection is used only by the thread that opened
  it; ``check_same_thread=False`` is only needed to let
  :meth:`Database.close` close them all. Writes are serialized by SQLite
  (``BEGIN IMMEDIATE``).
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

_log = logging.getLogger(__name__)

DB_FILE_NAME = "vela.db"
_BUSY_TIMEOUT_S = 5.0


class FtsMode(StrEnum):
    """Full-text engine actually used by the pack index."""

    FTS5 = "fts5"
    FTS4 = "fts4"
    LIKE = "like"


class DatabaseError(Exception):
    """Database open or migration error (code ``DB-OPEN``)."""


class SchemaTooNewError(DatabaseError):
    """The file has a newer schema than the known one: never overwritten."""


class FtsUnavailableError(DatabaseError):
    """The file uses a full-text engine not compiled into the current SQLite."""


def detect_fts_mode() -> FtsMode:
    """Check at runtime which full-text engine is compiled into Python's SQLite."""
    probe = sqlite3.connect(":memory:")
    try:
        for mode in (FtsMode.FTS5, FtsMode.FTS4):
            try:
                probe.execute(f"CREATE VIRTUAL TABLE probe_{mode.value} USING {mode.value}(x)")
            except sqlite3.OperationalError:
                continue
            return mode
        return FtsMode.LIKE
    finally:
        probe.close()


def fts_mode_available(mode: FtsMode) -> bool:
    """True if the current SQLite supports the given engine (LIKE is always available)."""
    if mode is FtsMode.LIKE:
        return True
    probe = sqlite3.connect(":memory:")
    try:
        probe.execute(f"CREATE VIRTUAL TABLE probe USING {mode.value}(x)")
    except sqlite3.OperationalError:
        return False
    finally:
        probe.close()
    return True


@dataclass(frozen=True, slots=True)
class Migration:
    """Schema step: takes the database from ``version - 1`` to ``version``."""

    version: int
    apply: Callable[[sqlite3.Connection, FtsMode], None]


# --- Migration 1: server profiles, sources, packs and full-text index -------------------------

_V1_TABLES: tuple[str, ...] = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL)",
    # Server profiles: no secrets here (Credential Manager), only the has_secrets flag.
    "CREATE TABLE server_profiles ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, name TEXT NOT NULL, host TEXT NOT NULL, "
    "port INTEGER NOT NULL, tls INTEGER NOT NULL, nick TEXT, alt_nick TEXT, username TEXT NOT NULL, "
    "realname TEXT NOT NULL, sasl_account TEXT, auto_join TEXT NOT NULL, has_secrets INTEGER NOT NULL, "
    "created_at INTEGER NOT NULL)",
    "CREATE TABLE sources ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, kind TEXT NOT NULL, profile_id INTEGER NOT NULL, "
    "network TEXT NOT NULL, channel TEXT NOT NULL, bot TEXT NOT NULL, url TEXT NOT NULL, label TEXT NOT NULL, "
    "enabled INTEGER NOT NULL, created_at INTEGER NOT NULL, last_attempt_at INTEGER, last_success_at INTEGER, "
    "last_error TEXT, pack_count INTEGER NOT NULL)",
    "CREATE TABLE packs ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, source_id INTEGER NOT NULL, profile_id INTEGER NOT NULL, "
    "network TEXT NOT NULL, channel TEXT NOT NULL, bot TEXT NOT NULL, bot_key TEXT NOT NULL, "
    "pack_number INTEGER NOT NULL, name TEXT NOT NULL, norm_name TEXT NOT NULL, size_bytes INTEGER, "
    "gets INTEGER, type TEXT NOT NULL, quality TEXT, languages TEXT NOT NULL, first_seen_at INTEGER NOT NULL, "
    "last_seen_at INTEGER NOT NULL)",
    "CREATE UNIQUE INDEX index_packs_natural_key ON packs (profile_id, channel, bot_key, pack_number)",
    "CREATE INDEX index_packs_source_id ON packs (source_id)",
    "CREATE INDEX index_packs_last_seen_at ON packs (last_seen_at)",
)

# External-content full-text index on `packs` (the text lives only in `packs`, the index holds the tokens).
# No sync triggers: measured on this machine, a trigger writing into the FTS5 table costs ~50 µs per
# row (the index is flushed to disk at every sub-transaction of the statement), so 200 000 packs take
# ~45 s. The index is maintained by IndexRepository with block statements in the same transaction as
# the writes to `packs` (see index_repository, "Full-text index maintenance"):
# `packs` must therefore be written only through IndexRepository.
_V1_FTS5: tuple[str, ...] = (
    "CREATE VIRTUAL TABLE packs_fts USING fts5(name, content='packs', content_rowid='id', tokenize='unicode61')",
)

# FTS4 fallback with external content (like the Room table on Android, docid = id of packs).
_V1_FTS4: tuple[str, ...] = ("CREATE VIRTUAL TABLE packs_fts USING fts4(name, tokenize=unicode61, content='packs')",)


def _migrate_1(conn: sqlite3.Connection, fts: FtsMode) -> None:
    for sql in _V1_TABLES:
        conn.execute(sql)
    if fts is FtsMode.FTS5:
        statements = _V1_FTS5
    elif fts is FtsMode.FTS4:
        statements = _V1_FTS4
    else:
        statements = ()
    for sql in statements:
        conn.execute(sql)
    conn.execute("INSERT INTO meta(key, value) VALUES ('fts_mode', ?)", (fts.value,))


# --- Migration 2: network/channel directory and global index source state (M6_DESIGN §3, §4) ---
# New tables only: `packs` is unchanged (global packs use profile_id = -network id, M6_DESIGN §4).
_V2_TABLES: tuple[str, ...] = (
    "CREATE TABLE directory_networks ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, name TEXT NOT NULL, host TEXT NOT NULL, "
    "host_key TEXT NOT NULL, port INTEGER NOT NULL, tls INTEGER NOT NULL, origin TEXT NOT NULL, "
    "profile_id INTEGER, excluded INTEGER NOT NULL DEFAULT 0, last_list_at INTEGER, created_at INTEGER NOT NULL)",
    "CREATE UNIQUE INDEX index_directory_networks_host_key ON directory_networks (host_key)",
    "CREATE INDEX index_directory_networks_profile_id ON directory_networks (profile_id)",
    "CREATE TABLE directory_channels ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, network_id INTEGER NOT NULL, name TEXT NOT NULL, "
    "name_key TEXT NOT NULL, topic TEXT NOT NULL DEFAULT '', users INTEGER, origin TEXT NOT NULL, "
    "favorite INTEGER NOT NULL DEFAULT 0, excluded INTEGER NOT NULL DEFAULT 0, removed_at INTEGER, "
    "updated_at INTEGER NOT NULL)",
    "CREATE UNIQUE INDEX index_directory_channels_key ON directory_channels (network_id, name_key)",
    "CREATE TABLE global_sources ("
    "source_id INTEGER PRIMARY KEY NOT NULL, manifest_url TEXT NOT NULL, publisher TEXT NOT NULL, "
    "homepage TEXT NOT NULL, state TEXT NOT NULL, installed_version INTEGER, etag TEXT, last_modified TEXT, "
    "last_check_at INTEGER, next_check_at INTEGER, error_count INTEGER NOT NULL DEFAULT 0, "
    "bytes_last INTEGER NOT NULL DEFAULT 0, bytes_month INTEGER NOT NULL DEFAULT 0, month_key TEXT NOT NULL "
    "DEFAULT '', month_started_at INTEGER, last_error TEXT)",
    # Reading packs by network/channel filters on profile_id (M6 scopes).
    "CREATE INDEX index_packs_profile_channel ON packs (profile_id, channel)",
)


def _migrate_2(conn: sqlite3.Connection, _fts: FtsMode) -> None:
    for sql in _V2_TABLES:
        conn.execute(sql)


MIGRATIONS: tuple[Migration, ...] = (Migration(1, _migrate_1), Migration(2, _migrate_2))
"""Ordered list of migrations. A new schema is appended at the end, never by modifying existing steps."""


class Database:
    """SQLite file access with per-thread connections and explicit transactions.

    ``base_dir`` is the folder of the file (created if missing). ``fts_mode`` forces
    the full-text engine at file *creation* (used by tests to verify the
    fallbacks); ``None`` = automatic detection. For an existing file the mode
    stored in the file applies.
    """

    def __init__(
        self,
        base_dir: Path,
        *,
        file_name: str = DB_FILE_NAME,
        fts_mode: FtsMode | None = None,
        migrations: Sequence[Migration] = MIGRATIONS,
    ) -> None:
        base_dir.mkdir(parents=True, exist_ok=True)
        self.path = base_dir / file_name
        self._local = threading.local()
        self._lock = threading.Lock()
        self._connections: list[sqlite3.Connection] = []
        self._closed = False
        self._migrations = tuple(sorted(migrations, key=lambda m: m.version))
        self.schema_version = self._migrations[-1].version if self._migrations else 0
        try:
            self.fts_mode = self._open_and_migrate(fts_mode)
        except BaseException:
            self.close()
            raise

    # --- connections ------------------------------------------------------------------------

    def _new_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.path, timeout=_BUSY_TIMEOUT_S, isolation_level=None, check_same_thread=False
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def connection(self) -> sqlite3.Connection:
        """Connection of the current thread (opened on first use, in autocommit)."""
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        with self._lock:
            if self._closed:
                raise DatabaseError("database closed")
            conn = self._new_connection()
            self._connections.append(conn)
        self._local.conn = conn
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """``BEGIN IMMEDIATE`` transaction on the current thread; rollback on any exception.

        If the thread is already inside a transaction, the block joins it
        (no nested transaction): the outer block decides commit or rollback.
        """
        conn = self.connection()
        if conn.in_transaction:
            yield conn
            return
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")

    def close(self) -> None:
        """Close all connections opened by any thread."""
        with self._lock:
            self._closed = True
            conns, self._connections = self._connections, []
        for c in conns:
            c.close()
        self._local = threading.local()

    # --- migrations -------------------------------------------------------------------------

    def _open_and_migrate(self, requested: FtsMode | None) -> FtsMode:
        existed = self.path.exists() and self.path.stat().st_size > 0
        conn = self.connection()
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if current > self.schema_version:
            raise SchemaTooNewError(
                f"database schema v{current} is newer than the supported v{self.schema_version}"
            )
        conn.execute("PRAGMA journal_mode = WAL")
        if current == 0:
            fts = requested if requested is not None else detect_fts_mode()
            if not fts_mode_available(fts):
                raise FtsUnavailableError(f"full-text engine {fts.value} not available")
        else:
            fts = self._stored_fts_mode(conn)
            if requested is not None and requested is not fts:
                raise DatabaseError(f"the file uses {fts.value}, {requested.value} requested")
            if not fts_mode_available(fts):
                raise FtsUnavailableError(
                    f"the file uses {fts.value}, not compiled into SQLite {sqlite3.sqlite_version}"
                )
        pending = [m for m in self._migrations if m.version > current]
        if pending and existed and current > 0:
            self._backup(conn, current)
        for m in pending:
            with self.transaction() as tx:
                m.apply(tx, fts)
                # PRAGMA does not accept bound parameters: the value is an int from code, not external input.
                tx.execute(f"PRAGMA user_version = {int(m.version)}")
            _log.info("database migrated to v%d (%s)", m.version, fts.value)
        return fts

    @staticmethod
    def _stored_fts_mode(conn: sqlite3.Connection) -> FtsMode:
        row = conn.execute("SELECT value FROM meta WHERE key = 'fts_mode'").fetchone()
        if row is None:
            raise DatabaseError("meta table without fts_mode")
        try:
            return FtsMode(str(row[0]))
        except ValueError as e:
            raise DatabaseError(f"unknown fts_mode: {row[0]}") from e

    def _backup(self, conn: sqlite3.Connection, version: int) -> Path:
        target = self.path.with_name(f"{self.path.name}.bak-v{version}")
        dest = sqlite3.connect(target)
        try:
            conn.backup(dest)
        finally:
            dest.close()
        _log.info("pre-migration backup: %s", target.name)
        return target
