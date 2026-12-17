"""Persistent state of the global index sources (table ``global_sources``, M6_DESIGN §3).

One row per ``GLOBAL_ENDPOINT``/``GLOBAL_SNAPSHOT`` source (key = id of the
source in ``sources``). No in-memory state: per-thread connection of
:class:`vela.data.database.Database`, writes in a transaction (also nested
in the one that applies the data, so state and packs change together).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, fields, replace
from enum import StrEnum

from vela.data.database import Database


class SyncState(StrEnum):
    """States per source (CONTRACTS §11)."""

    IDLE = "IDLE"
    CHECKING = "CHECKING"
    DOWNLOADING = "DOWNLOADING"
    VALIDATING = "VALIDATING"
    APPLYING = "APPLYING"
    ERROR_RETRYABLE = "ERROR_RETRYABLE"
    ERROR_FINAL = "ERROR_FINAL"
    DISABLED = "DISABLED"


@dataclass(frozen=True, slots=True)
class GlobalSourceState:
    source_id: int
    manifest_url: str
    publisher: str
    homepage: str
    state: SyncState
    installed_version: int | None = None
    etag: str | None = None
    last_modified: str | None = None
    last_check_at: int | None = None
    next_check_at: int | None = None
    error_count: int = 0
    bytes_last: int = 0
    bytes_month: int = 0
    month_key: str = ""
    month_started_at: int | None = None
    last_error: str | None = None


_COLUMNS = tuple(f.name for f in fields(GlobalSourceState))


def _row(r: sqlite3.Row) -> GlobalSourceState:
    values = {c: r[c] for c in _COLUMNS}
    values["state"] = SyncState(values["state"])
    return GlobalSourceState(**values)


class GlobalStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get(self, source_id: int) -> GlobalSourceState | None:
        r = self._db.connection().execute("SELECT * FROM global_sources WHERE source_id = ?", (source_id,)).fetchone()
        return _row(r) if r is not None else None

    def all(self) -> list[GlobalSourceState]:
        rows = self._db.connection().execute("SELECT * FROM global_sources ORDER BY source_id").fetchall()
        return [_row(r) for r in rows]

    def put(self, st: GlobalSourceState) -> None:
        """Insert or replace the source row."""
        with self._db.transaction() as conn:
            marks = ",".join("?" * len(_COLUMNS))
            values = [getattr(st, c) for c in _COLUMNS]
            values[_COLUMNS.index("state")] = st.state.value
            conn.execute(f"INSERT OR REPLACE INTO global_sources ({','.join(_COLUMNS)}) VALUES ({marks})", values)

    def update(self, source_id: int, **changes: object) -> GlobalSourceState | None:
        cur = self.get(source_id)
        if cur is None:
            return None
        nxt = replace(cur, **changes)  # type: ignore[arg-type]
        self.put(nxt)
        return nxt

    def delete(self, source_id: int) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM global_sources WHERE source_id = ?", (source_id,))


__all__ = ["GlobalSourceState", "GlobalStore", "SyncState"]
