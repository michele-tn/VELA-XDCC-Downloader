"""Feeding the local index from the user's sources (port of `SourceSync.kt`).

Packlist URLs (synchronized on request: on Windows there is no periodic
refresh, D-046), imported files and announcements in channels
read from the IRC traffic already received (no additional requests to bots).
Every synchronization is transactional per source (CONTRACTS §7). SQL and
network run in worker threads, never on the loop or the GUI.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections import defaultdict
from collections.abc import Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vela.core_irc.client import TrafficEvent
from vela.core_irc.explainer import Direction
from vela.core_irc.flow import StateValue
from vela.data.index_repository import IndexRepository, Source, SourceKind
from vela.data.search import announce_parser, packlist_parser
from vela.data.search.announce_parser import ParsedPack
from vela.services import packlist

FLUSH_S = 3.0


@dataclass(frozen=True, slots=True)
class SyncDone:
    packs: int
    skipped: int


@dataclass(frozen=True, slots=True)
class SyncFailed:
    code: str


SyncOutcome = SyncDone | SyncFailed


class SourceSync:
    def __init__(self, index: IndexRepository) -> None:
        self._index = index
        self.syncing: StateValue[frozenset[int]] = StateValue(frozenset())
        self.last: StateValue[dict[int, SyncOutcome]] = StateValue({})
        self._announce_sources: tuple[Source, ...] = ()
        self._pending: dict[int, list[tuple[str, ParsedPack]]] = defaultdict(list)
        self._flush_task: asyncio.Task[None] | None = None

    async def sync_url(self, source_id: int) -> SyncOutcome:
        src = await asyncio.to_thread(self._index.source, source_id)
        if src is None or src.kind is not SourceKind.PACKLIST_URL:
            return SyncFailed("IDX-SYNC")
        url = src.url
        return await self._track(source_id, self._fetch_and_ingest(src, url))

    async def _fetch_and_ingest(self, src: Source, url: str) -> SyncOutcome:
        result = await asyncio.to_thread(packlist.fetch, url)
        if isinstance(result, packlist.FetchError):
            return await self._fail(src.id, result.code)
        return await self._ingest_text(src, result.text)

    async def import_file(self, source_id: int, path: Path) -> SyncOutcome:
        """Import a file chosen by the user (one-time read, with a size limit)."""
        src = await asyncio.to_thread(self._index.source, source_id)
        if src is None:
            return SyncFailed("IDX-SYNC")
        return await self._track(source_id, self._read_and_ingest(src, path))

    async def _read_and_ingest(self, src: Source, path: Path) -> SyncOutcome:
        def read() -> str | None:
            try:
                with path.open("rb") as fh:
                    data = fh.read(packlist.MAX_BYTES + 1)
            except OSError:
                return None
            return None if len(data) > packlist.MAX_BYTES else packlist.decode(data)

        text = await asyncio.to_thread(read)
        if text is None:
            return await self._fail(src.id, "IDX-FILE")
        return await self._ingest_text(src, text)

    async def _ingest_text(self, src: Source, text: str) -> SyncOutcome:
        parsed = await asyncio.to_thread(packlist_parser.parse, text)
        if not parsed.packs:
            return await self._fail(src.id, "IDX-FORMAT")
        try:
            n = await asyncio.to_thread(self._index.ingest, src.id, parsed.packs, src.bot or None)
        except sqlite3.Error:
            return await self._fail(src.id, "IDX-SYNC")
        return SyncDone(n, parsed.skipped_lines)

    async def _fail(self, source_id: int, code: str) -> SyncOutcome:
        await asyncio.to_thread(self._index.mark_failure, source_id, code)
        return SyncFailed(code)

    async def _track(self, source_id: int, work: Coroutine[Any, Any, SyncOutcome]) -> SyncOutcome:
        self.syncing.set(self.syncing.value | {source_id})
        try:
            result = await work
            self.last.set({**self.last.value, source_id: result})
            return result
        finally:
            self.syncing.set(self.syncing.value - {source_id})

    # ------------------------------------------------------------ announcements

    def set_sources(self, sources: list[Source]) -> None:
        """Update the list of active "channel announcements" sources."""
        self._announce_sources = tuple(s for s in sources if s.enabled and s.kind is SourceKind.CHANNEL_ANNOUNCE)

    def on_traffic(self, profile_id: int, ev: TrafficEvent) -> None:
        """PRIVMSG/NOTICE in a channel configured as an announcement source: the pack is queued.

        Written in blocks every `FLUSH_S` seconds (bots announce in bursts).
        """
        if ev.direction is not Direction.IN:
            return
        m = ev.message
        if m.command not in ("PRIVMSG", "NOTICE") or len(m.params) < 2:
            return
        target = m.params[0]
        if not target.startswith(("#", "&")) or m.prefix is None or not m.prefix.nick:
            return
        low = target.lower()
        src = next((s for s in self._announce_sources if s.profile_id == profile_id and s.channel.lower() == low), None)
        if src is None:
            return
        pack = announce_parser.parse_line(m.params[1])
        if pack is None:
            return
        self._pending[src.id].append((m.prefix.nick, pack))
        if self._flush_task is None or self._flush_task.done():
            self._flush_task = asyncio.get_running_loop().create_task(self._flush_later())

    async def _flush_later(self) -> None:
        await asyncio.sleep(FLUSH_S)
        await self.flush()

    async def flush(self) -> None:
        batch, self._pending = dict(self._pending), defaultdict(list)
        for source_id, items in batch.items():
            by_bot: dict[str, list[ParsedPack]] = defaultdict(list)
            for bot, pack in items:  # the bot of each pack is the announcement sender
                by_bot[bot].append(pack)
            try:
                for bot, packs in by_bot.items():
                    await asyncio.to_thread(self._index.ingest, source_id, packs, bot)
            except sqlite3.Error:
                await asyncio.to_thread(self._index.mark_failure, source_id, "IDX-SYNC")
