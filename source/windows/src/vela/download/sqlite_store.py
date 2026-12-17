"""Download persistence on SQLite (port of `RoomDownloadStore`, CONTRACTS §2).

Separate `downloads.sqlite3` file with versioned migrations (`PRAGMA
user_version`, never destructive). Writes only on state change,
pause and completion, never per chunk. The async calls run SQL in
a thread (`asyncio.to_thread`) with a single lock-protected connection,
so the network loop does not block on disk.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path

from vela.core_dcc.state_machine import DownloadState
from vela.download.model import DownloadRecord, DownloadRequest, TransitionLog

_MIGRATIONS: tuple[str, ...] = (
    # v1
    """
    CREATE TABLE downloads (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      network_id TEXT NOT NULL, server_name TEXT NOT NULL, channel TEXT, bot TEXT NOT NULL,
      pack INTEGER NOT NULL, listed_name TEXT, listed_size INTEGER,
      state TEXT NOT NULL, file_name TEXT, size INTEGER, offset INTEGER NOT NULL DEFAULT 0,
      queue_position INTEGER, error_code TEXT, error_detail TEXT, attempts INTEGER NOT NULL DEFAULT 0,
      created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, result_ref TEXT
    );
    CREATE TABLE transitions (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      download_id INTEGER NOT NULL, from_state TEXT NOT NULL, event TEXT NOT NULL,
      to_state TEXT, at_ms INTEGER NOT NULL, note TEXT
    );
    CREATE INDEX transitions_download ON transitions(download_id);
    """,
)
_LOG_LIMIT = 200  # transitions kept per download (diagnostics, not an endless history)

_COLUMNS = (
    "network_id, server_name, channel, bot, pack, listed_name, listed_size, state, file_name, size, offset, "
    "queue_position, error_code, error_detail, attempts, created_at, updated_at, result_ref"
)


def _values(r: DownloadRecord) -> tuple[object, ...]:
    q = r.request
    return (
        q.network_id, q.server_name, q.channel, q.bot, q.pack, q.listed_name, q.listed_size, r.state.name,
        r.file_name, r.size, r.offset, r.queue_position, r.error_code, r.error_detail, r.attempts,
        r.created_at, r.updated_at, r.result_ref,
    )


def _record(row: sqlite3.Row) -> DownloadRecord:
    return DownloadRecord(
        id=row["id"],
        request=DownloadRequest(
            row["network_id"], row["server_name"], row["channel"], row["bot"], row["pack"],
            row["listed_name"], row["listed_size"],
        ),
        state=DownloadState[row["state"]],
        file_name=row["file_name"], size=row["size"], offset=row["offset"], queue_position=row["queue_position"],
        error_code=row["error_code"], error_detail=row["error_detail"], attempts=row["attempts"],
        created_at=row["created_at"], updated_at=row["updated_at"], result_ref=row["result_ref"],
    )


class SqliteDownloadStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._migrate()

    def _migrate(self) -> None:
        with self._lock:
            version = int(self._db.execute("PRAGMA user_version").fetchone()[0])
            for target, script in enumerate(_MIGRATIONS[version:], start=version + 1):
                self._db.executescript(f"BEGIN; {script} PRAGMA user_version={target}; COMMIT;")

    def schema_version(self) -> int:
        with self._lock:
            return int(self._db.execute("PRAGMA user_version").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---------------------------------------------------------------- synchronous

    def _create(self, r: DownloadRecord) -> int:
        with self._lock:
            cur = self._db.execute(
                f"INSERT INTO downloads ({_COLUMNS}) VALUES ({','.join('?' * 18)})", _values(r)
            )
            return int(cur.lastrowid or 0)

    def _update(self, r: DownloadRecord) -> None:
        sets = ", ".join(f"{c.strip()}=?" for c in _COLUMNS.split(","))
        with self._lock:
            self._db.execute(f"UPDATE downloads SET {sets} WHERE id=?", (*_values(r), r.id))

    def _load_all(self) -> list[DownloadRecord]:
        with self._lock:
            return [_record(row) for row in self._db.execute("SELECT * FROM downloads ORDER BY id")]

    def _log(self, e: TransitionLog) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO transitions (download_id, from_state, event, to_state, at_ms, note) VALUES (?,?,?,?,?,?)",
                (e.download_id, e.from_state.name, e.event, e.to_state.name if e.to_state else None, e.at_ms, e.note),
            )
            self._db.execute(
                "DELETE FROM transitions WHERE download_id=? AND id NOT IN "
                "(SELECT id FROM transitions WHERE download_id=? ORDER BY id DESC LIMIT ?)",
                (e.download_id, e.download_id, _LOG_LIMIT),
            )

    def _delete(self, download_id: int) -> None:
        with self._lock:
            self._db.execute("BEGIN")
            self._db.execute("DELETE FROM transitions WHERE download_id=?", (download_id,))
            self._db.execute("DELETE FROM downloads WHERE id=?", (download_id,))
            self._db.execute("COMMIT")

    def log_for(self, download_id: int) -> list[TransitionLog]:
        """Transitions of a download, most recent first (diagnostics)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM transitions WHERE download_id=? ORDER BY id DESC", (download_id,)
            ).fetchall()
        return [_log_entry(r) for r in rows]

    def all_log(self) -> list[TransitionLog]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM transitions ORDER BY id").fetchall()
        return [_log_entry(r) for r in rows]

    # ---------------------------------------------------------------- DownloadStore (async)

    async def create(self, record: DownloadRecord) -> int:
        return await asyncio.to_thread(self._create, record)

    async def update(self, record: DownloadRecord) -> None:
        await asyncio.to_thread(self._update, record)

    async def load_all(self) -> list[DownloadRecord]:
        return await asyncio.to_thread(self._load_all)

    async def log(self, entry: TransitionLog) -> None:
        await asyncio.to_thread(self._log, entry)

    async def delete(self, download_id: int) -> None:
        await asyncio.to_thread(self._delete, download_id)


def _log_entry(r: sqlite3.Row) -> TransitionLog:
    return TransitionLog(
        r["download_id"], DownloadState[r["from_state"]], r["event"],
        DownloadState[r["to_state"]] if r["to_state"] else None, r["at_ms"], r["note"],
    )
