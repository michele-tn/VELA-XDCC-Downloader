"""Versioned migrations, pre-migration backup, refusal of newer schemas, per-thread connections."""

import sqlite3
import threading
from pathlib import Path

import pytest

from vela.data.database import MIGRATIONS, Database, FtsMode, Migration, SchemaTooNewError
from vela.data.index_repository import IndexRepository, SearchFilter, Source, SourceKind
from vela.data.search import query_parser
from vela.data.search.announce_parser import ParsedPack


def _tables(db: Database) -> set[str]:
    rows = db.connection().execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'index', 'trigger')")
    return {str(r[0]) for r in rows}


def _seed(db: Database) -> int:
    repo = IndexRepository(db, lambda: 1)
    s = repo.add_source(Source(SourceKind.FILE_IMPORT, 1, "net", "", "Bot", "", "f", True, 1))
    repo.ingest(s, [ParsedPack(1, "before.migration.mkv", 1, None)], "Bot")
    return s


def test_fresh_database_is_at_latest_version_with_expected_schema(tmp_path: Path) -> None:
    db = Database(tmp_path)
    try:
        assert db.connection().execute("PRAGMA user_version").fetchone()[0] == MIGRATIONS[-1].version
        assert db.connection().execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        names = _tables(db)
        for t in ("meta", "server_profiles", "sources", "packs", "packs_fts", "index_packs_natural_key"):
            assert t in names
        assert "downloads" not in names  # belongs to the download store, not to this module
        cols = {str(r[1]) for r in db.connection().execute("PRAGMA table_info(server_profiles)")}
        assert not any("secret" in c and c != "has_secrets" for c in cols)
    finally:
        db.close()
    assert not list(tmp_path.glob("*.bak-*"))  # no backup for a new file


def test_reopen_is_idempotent_and_keeps_data(tmp_path: Path) -> None:
    db = Database(tmp_path)
    _seed(db)
    mode = db.fts_mode
    db.close()
    db2 = Database(tmp_path)
    try:
        assert db2.fts_mode is mode
        assert IndexRepository(db2).count(SearchFilter(query_parser.parse("migration"))) == 1
    finally:
        db2.close()


def test_new_migration_runs_once_with_backup_and_preserves_data(tmp_path: Path) -> None:
    db = Database(tmp_path)
    _seed(db)
    db.close()

    calls: list[int] = []

    def add_column(conn: sqlite3.Connection, fts: FtsMode) -> None:
        calls.append(1)
        conn.execute("ALTER TABLE sources ADD COLUMN note TEXT")

    last = MIGRATIONS[-1].version
    migrations = (*MIGRATIONS, Migration(last + 1, add_column))
    db2 = Database(tmp_path, migrations=migrations)
    try:
        assert db2.connection().execute("PRAGMA user_version").fetchone()[0] == last + 1
        assert IndexRepository(db2).count(SearchFilter(query_parser.parse("before"))) == 1
    finally:
        db2.close()
    backup = tmp_path / f"vela.db.bak-v{last}"
    assert backup.exists()
    raw = sqlite3.connect(backup)
    try:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == last
        assert raw.execute("SELECT COUNT(*) FROM packs").fetchone()[0] == 1
    finally:
        raw.close()
    Database(tmp_path, migrations=migrations).close()
    assert calls == [1]


def test_failed_migration_rolls_back_and_keeps_version(tmp_path: Path) -> None:
    Database(tmp_path).close()

    def broken(conn: sqlite3.Connection, fts: FtsMode) -> None:
        conn.execute("CREATE TABLE half_done (x INTEGER)")
        raise sqlite3.OperationalError("passo interrotto")

    with pytest.raises(sqlite3.OperationalError):
        Database(tmp_path, migrations=(*MIGRATIONS, Migration(MIGRATIONS[-1].version + 1, broken)))
    db = Database(tmp_path)
    try:
        assert db.connection().execute("PRAGMA user_version").fetchone()[0] == MIGRATIONS[-1].version
        assert "half_done" not in _tables(db)
    finally:
        db.close()


def test_newer_schema_is_refused_not_destroyed(tmp_path: Path) -> None:
    Database(tmp_path).close()
    raw = sqlite3.connect(tmp_path / "vela.db")
    raw.execute("PRAGMA user_version = 99")
    raw.close()
    with pytest.raises(SchemaTooNewError):
        Database(tmp_path)
    raw = sqlite3.connect(tmp_path / "vela.db")
    try:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 99
        assert raw.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'packs'").fetchone()[0] == 1
    finally:
        raw.close()


def test_requested_fts_mode_must_match_existing_file(tmp_path: Path) -> None:
    Database(tmp_path, fts_mode=FtsMode.LIKE).close()
    with pytest.raises(Exception, match="like"):
        Database(tmp_path, fts_mode=FtsMode.FTS5)
    db = Database(tmp_path)
    try:
        assert db.fts_mode is FtsMode.LIKE
        assert "packs_fts" not in _tables(db)
    finally:
        db.close()


def test_one_connection_per_thread_and_concurrent_reads_during_write(tmp_path: Path) -> None:
    db = Database(tmp_path)
    try:
        s = _seed(db)
        repo = IndexRepository(db, lambda: 1)
        main_conn = db.connection()
        seen: list[sqlite3.Connection] = []
        counts: list[int] = []
        errors: list[BaseException] = []

        def reader() -> None:
            try:
                seen.append(db.connection())
                counts.append(repo.count(SearchFilter(query_parser.parse("before"))))
            except sqlite3.Error as e:
                errors.append(e)

        with db.transaction():
            repo.ingest(s, [ParsedPack(2, "inside.tx.mkv", 1, None)], "Bot")
            t = threading.Thread(target=reader)
            t.start()
            t.join(10)
        assert errors == []
        assert seen and seen[0] is not main_conn
        assert counts == [1]  # the WAL reader does not see the uncommitted transaction, but does not block
        assert repo.count(SearchFilter(query_parser.parse("inside"))) == 1
    finally:
        db.close()


def test_v1_database_migrates_to_v2_keeping_packs(tmp_path: Path) -> None:
    db = Database(tmp_path, migrations=MIGRATIONS[:1])
    _seed(db)
    db.close()
    db2 = Database(tmp_path)
    try:
        assert db2.connection().execute("PRAGMA user_version").fetchone()[0] == 2
        names = _tables(db2)
        for t in ("directory_networks", "directory_channels", "global_sources", "index_packs_profile_channel"):
            assert t in names
        assert IndexRepository(db2).count(SearchFilter(query_parser.parse("before"))) == 1
    finally:
        db2.close()
    assert (tmp_path / "vela.db.bak-v1").exists()
