"""Network/channel directory and global search scopes (M6_DESIGN.md §1, §4).

- One network per host (``host_key`` = lowercase host, unique). The networks of
  user profiles (origin ``USER``, ``profile_id`` set) and those learned from
  feeds or from ``LIST`` with the same host are the same row.
- The packs of a network have ``profile_id`` in ``{-id} ∪ {profile_id}``
  (M6_DESIGN §4, pack key and network mapping).
- Channels removed from a feed are marked (``removed_at``), never silently
  deleted: the user's favorites and exclusions are kept.

Threading: like :class:`vela.data.index_repository.IndexRepository`, no state
of its own; per-thread connection of the :class:`Database`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum

from vela.data.database import Database
from vela.data.index_repository import PackScope, now_ms


class Origin(StrEnum):
    USER = "USER"
    LIST = "LIST"
    FEED = "FEED"


class SearchScope(StrEnum):
    """Scopes of the advanced mode (CONTRACTS §14)."""

    SINGLE_CHANNEL = "SINGLE_CHANNEL"
    GLOBAL_CHANNELS = "GLOBAL_CHANNELS"
    GLOBALNET = "GLOBALNET"


@dataclass(frozen=True, slots=True)
class DirNetwork:
    id: int
    name: str
    host: str
    port: int
    tls: bool
    origin: Origin
    profile_id: int | None
    excluded: bool
    last_list_at: int | None
    channel_count: int = 0

    @property
    def pack_profile_ids(self) -> frozenset[int]:
        """Values of ``packs.profile_id`` that belong to this network."""
        ids = {-self.id}
        if self.profile_id is not None:
            ids.add(self.profile_id)
        return frozenset(ids)


@dataclass(frozen=True, slots=True)
class DirChannel:
    id: int
    network_id: int
    name: str
    topic: str
    users: int | None
    origin: Origin
    favorite: bool
    excluded: bool
    removed_at: int | None


@dataclass(frozen=True, slots=True)
class ScopeSelection:
    """Chosen scope and the result of resolving it: SQL filter and counts to display."""

    scope: PackScope
    channels: int
    networks: int
    valid: bool


@dataclass(frozen=True, slots=True)
class FeedNetwork:
    """Network announced by a feed or by a profile, to be recorded in the directory."""

    name: str
    host: str
    port: int
    tls: bool
    channels: tuple[tuple[str, bool], ...] = ()
    """(channel name, removed)."""


def _net(r: sqlite3.Row) -> DirNetwork:
    return DirNetwork(
        id=int(r["id"]),
        name=str(r["name"]),
        host=str(r["host"]),
        port=int(r["port"]),
        tls=bool(r["tls"]),
        origin=Origin(r["origin"]),
        profile_id=r["profile_id"],
        excluded=bool(r["excluded"]),
        last_list_at=r["last_list_at"],
        channel_count=int(r["channel_count"]) if "channel_count" in r.keys() else 0,  # noqa: SIM118
    )


def _chan(r: sqlite3.Row) -> DirChannel:
    return DirChannel(
        id=int(r["id"]),
        network_id=int(r["network_id"]),
        name=str(r["name"]),
        topic=str(r["topic"]),
        users=r["users"],
        origin=Origin(r["origin"]),
        favorite=bool(r["favorite"]),
        excluded=bool(r["excluded"]),
        removed_at=r["removed_at"],
    )


class DirectoryRepository:
    def __init__(self, db: Database, now: Callable[[], int] = now_ms) -> None:
        self._db = db
        self._now = now

    # --- reading ------------------------------------------------------------------------------

    def networks(self) -> list[DirNetwork]:
        rows = self._db.connection().execute(
            "SELECT n.*, (SELECT COUNT(*) FROM directory_channels c WHERE c.network_id = n.id "
            "AND c.removed_at IS NULL) AS channel_count FROM directory_networks n ORDER BY lower(n.name), n.id"
        ).fetchall()
        return [_net(r) for r in rows]

    def network(self, network_id: int) -> DirNetwork | None:
        r = self._db.connection().execute("SELECT * FROM directory_networks WHERE id = ?", (network_id,)).fetchone()
        return _net(r) if r is not None else None

    def network_for_profile(self, profile_id: int) -> DirNetwork | None:
        r = self._db.connection().execute(
            "SELECT * FROM directory_networks WHERE profile_id = ?", (profile_id,)
        ).fetchone()
        return _net(r) if r is not None else None

    def channels(self, network_id: int, text: str = "") -> list[DirChannel]:
        sql = "SELECT * FROM directory_channels WHERE network_id = ?"
        args: list[object] = [network_id]
        if text.strip():
            sql += " AND (name_key LIKE ? ESCAPE '\\' OR lower(topic) LIKE ? ESCAPE '\\')"
            like = "%" + text.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            args += [like, like]
        sql += " ORDER BY favorite DESC, removed_at IS NOT NULL, users IS NULL, users DESC, name_key"
        return [_chan(r) for r in self._db.connection().execute(sql, args).fetchall()]

    # --- writing ------------------------------------------------------------------------------

    def upsert_network(self, net: FeedNetwork, origin: Origin, profile_id: int | None = None) -> int:
        """Insert or update the network by host; returns the id. A ``USER`` network stays ``USER``."""
        with self._db.transaction() as conn:
            key = net.host.strip().lower()
            r = conn.execute("SELECT * FROM directory_networks WHERE host_key = ?", (key,)).fetchone()
            t = self._now()
            if r is None:
                cur = conn.execute(
                    "INSERT INTO directory_networks (name, host, host_key, port, tls, origin, profile_id, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (net.name, net.host.strip(), key, net.port, int(net.tls), origin.value, profile_id, t),
                )
                if cur.lastrowid is None:
                    raise sqlite3.DatabaseError("network insert returned no id")
                net_id = int(cur.lastrowid)
            else:
                net_id = int(r["id"])
                if origin is Origin.USER:
                    conn.execute(
                        "UPDATE directory_networks SET name = ?, host = ?, port = ?, tls = ?, origin = 'USER', "
                        "profile_id = ? WHERE id = ?",
                        (net.name, net.host.strip(), net.port, int(net.tls), profile_id, net_id),
                    )
                elif r["origin"] != Origin.USER.value and r["profile_id"] is None:
                    conn.execute(
                        "UPDATE directory_networks SET name = ?, port = ?, tls = ? WHERE id = ?",
                        (net.name, net.port, int(net.tls), net_id),
                    )
            for name, removed in net.channels:
                self._upsert_channel(conn, net_id, name, origin, removed=removed, t=t)
            return net_id

    def _upsert_channel(
        self,
        conn: sqlite3.Connection,
        network_id: int,
        name: str,
        origin: Origin,
        *,
        removed: bool = False,
        topic: str | None = None,
        users: int | None = None,
        t: int,
    ) -> None:
        key = name.lower()
        r = conn.execute(
            "SELECT id, origin FROM directory_channels WHERE network_id = ? AND name_key = ?", (network_id, key)
        ).fetchone()
        removed_at = t if removed else None
        if r is None:
            conn.execute(
                "INSERT INTO directory_channels (network_id, name, name_key, topic, users, origin, removed_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (network_id, name, key, topic or "", users, origin.value, removed_at, t),
            )
            return
        # The "strongest" origin wins: USER > LIST > FEED. Removal from a feed only applies to FEED channels.
        rank = {Origin.USER.value: 3, Origin.LIST.value: 2, Origin.FEED.value: 1}
        new_origin = origin.value if rank[origin.value] > rank[str(r["origin"])] else str(r["origin"])
        mark_removed = removed and new_origin == Origin.FEED.value
        conn.execute(
            "UPDATE directory_channels SET name = ?, origin = ?, topic = COALESCE(?, topic), "
            "users = COALESCE(?, users), removed_at = CASE WHEN ? THEN COALESCE(removed_at, ?) ELSE NULL END, "
            "updated_at = ? WHERE id = ?",
            (name, new_origin, topic, users, int(mark_removed), t, t, int(r["id"])),
        )

    def sync_profiles(self, profiles: Iterable[tuple[int, str, str, int, bool, tuple[str, ...]]]) -> None:
        """User-profile networks: (id, name, host, port, tls, autojoin channels). Removed profiles are unlinked."""
        seen: set[int] = set()
        with self._db.transaction() as conn:
            for pid, name, host, port, tls, chans in profiles:
                seen.add(pid)
                # Another host already linked to this profile (host changed): unlink it.
                conn.execute(
                    "UPDATE directory_networks SET profile_id = NULL, origin = 'LIST' "
                    "WHERE profile_id = ? AND host_key <> ?",
                    (pid, host.strip().lower()),
                )
                self.upsert_network(
                    FeedNetwork(name, host, port, tls, tuple((c, False) for c in chans)), Origin.USER, pid
                )
            for r in conn.execute("SELECT id, profile_id FROM directory_networks WHERE profile_id IS NOT NULL"):
                if int(r["profile_id"]) not in seen:
                    conn.execute(
                        "UPDATE directory_networks SET profile_id = NULL, origin = 'LIST' WHERE id = ?", (r["id"],)
                    )

    def link_profile(self, network_id: int, profile_id: int) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE directory_networks SET profile_id = ? WHERE id = ?", (profile_id, network_id))

    def apply_feed(self, networks: Iterable[FeedNetwork], full: bool) -> dict[str, int]:
        """Networks/channels of a feed; returns lowercase network name -> id.

        In a full feed, absent FEED channels are removed.
        """
        ids: dict[str, int] = {}
        with self._db.transaction() as conn:
            t = self._now()
            for n in networks:
                net_id = self.upsert_network(n, Origin.FEED)
                ids[n.name.lower()] = net_id
                if full:
                    present = [c.lower() for c, _ in n.channels]
                    marks = ",".join("?" * len(present)) or "''"
                    conn.execute(
                        "UPDATE directory_channels SET removed_at = COALESCE(removed_at, ?) "
                        f"WHERE network_id = ? AND origin = 'FEED' AND name_key NOT IN ({marks})",
                        (t, net_id, *present),
                    )
        return ids

    def network_ids_by_name(self) -> dict[str, int]:
        """Lowercase network name -> id (for deltas that cite already-known networks)."""
        rows = self._db.connection().execute("SELECT id, name FROM directory_networks ORDER BY id").fetchall()
        return {str(r["name"]).lower(): int(r["id"]) for r in rows}

    def apply_list(self, network_id: int, channels: Iterable[tuple[str, int | None, str]], complete: bool) -> int:
        """Channels received with LIST (name, users, topic); ``last_list_at`` is updated only if complete."""
        n = 0
        with self._db.transaction() as conn:
            t = self._now()
            for name, users, topic in channels:
                self._upsert_channel(conn, network_id, name, Origin.LIST, topic=topic, users=users, t=t)
                n += 1
            if complete:
                conn.execute("UPDATE directory_networks SET last_list_at = ? WHERE id = ?", (t, network_id))
        return n

    def set_network_excluded(self, network_id: int, excluded: bool) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE directory_networks SET excluded = ? WHERE id = ?", (int(excluded), network_id))

    def set_channel_flags(self, channel_id: int, *, favorite: bool | None = None, excluded: bool | None = None) -> None:
        with self._db.transaction() as conn:
            if favorite is not None:
                conn.execute("UPDATE directory_channels SET favorite = ? WHERE id = ?", (int(favorite), channel_id))
            if excluded is not None:
                conn.execute("UPDATE directory_channels SET excluded = ? WHERE id = ?", (int(excluded), channel_id))

    def delete_feed_entries(self) -> None:
        """"Disable and delete": channels and networks learned only from feeds (the user's favorites are kept)."""
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM directory_channels WHERE origin = 'FEED' AND favorite = 0")
            conn.execute(
                "DELETE FROM directory_networks WHERE origin = 'FEED' AND profile_id IS NULL AND NOT EXISTS "
                "(SELECT 1 FROM directory_channels c WHERE c.network_id = directory_networks.id)"
            )

    # --- scopes -------------------------------------------------------------------------------

    def resolve_scope(self, scope: SearchScope, network_id: int | None, channel: str) -> ScopeSelection:
        """SQL filter and "N channels on M networks" counts for the chosen scope (M6_DESIGN §1, §4)."""
        conn = self._db.connection()
        nets = [n for n in self.networks() if not n.excluded]
        excluded_rows = conn.execute(
            "SELECT network_id, name_key FROM directory_channels WHERE excluded = 1"
        ).fetchall()
        by_id = {n.id: n for n in self.networks()}
        excl_pairs: set[tuple[int, str]] = set()
        for r in excluded_rows:
            n = by_id.get(int(r["network_id"]))
            if n is not None:
                excl_pairs |= {(pid, str(r["name_key"])) for pid in n.pack_profile_ids}

        def active_channels(ids: list[int]) -> int:
            if not ids:
                return 0
            marks = ",".join("?" * len(ids))
            row = conn.execute(
                f"SELECT COUNT(*) FROM directory_channels WHERE network_id IN ({marks}) "
                "AND excluded = 0 AND removed_at IS NULL",
                ids,
            ).fetchone()
            return int(row[0])

        if scope is SearchScope.GLOBALNET:
            excl_ids = frozenset(pid for n in by_id.values() if n.excluded for pid in n.pack_profile_ids)
            return ScopeSelection(
                PackScope(global_corpus=True, excluded_profile_ids=excl_ids, excluded_channels=frozenset(excl_pairs)),
                channels=active_channels([n.id for n in nets]),
                networks=len(nets),
                valid=True,
            )
        net = by_id.get(network_id) if network_id is not None else None
        if net is None:
            return ScopeSelection(PackScope(global_corpus=True, profile_ids=frozenset()), 0, 0, valid=False)
        if scope is SearchScope.GLOBAL_CHANNELS:
            return ScopeSelection(
                PackScope(
                    global_corpus=True, profile_ids=net.pack_profile_ids, excluded_channels=frozenset(excl_pairs)
                ),
                channels=active_channels([net.id]),
                networks=1,
                valid=True,
            )
        if not channel.strip():
            return ScopeSelection(PackScope(global_corpus=True, profile_ids=frozenset()), 0, 1, valid=False)
        return ScopeSelection(
            PackScope(global_corpus=True, profile_ids=net.pack_profile_ids, channel=channel.strip().lower()),
            channels=1,
            networks=1,
            valid=True,
        )


__all__ = [
    "DirChannel",
    "DirNetwork",
    "DirectoryRepository",
    "FeedNetwork",
    "Origin",
    "ScopeSelection",
    "SearchScope",
]
