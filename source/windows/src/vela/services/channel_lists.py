"""Server channel list: automatic or on-demand ``LIST`` (M6_DESIGN.md §4, D-048).

- Automatic after registration if ``auto_channel_list`` is on and the last
  complete LIST of the network is older than 24 hours (good neighbor policy).
- On user request ("Load channel list" button, with confirmation in the UI).
- Only one LIST at a time per connection; 60 s without 321/322/323 lines =
  partial result (``IRC-LIST``); the channels received are saved anyway.

Runs on the network asyncio loop; database writes in a thread.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from vela.core_irc.channel_list import ChannelListCollector
from vela.core_irc.client import IrcClient, NotConnectedError, TrafficEvent
from vela.core_irc.explainer import Direction
from vela.core_irc.flow import StateValue
from vela.data.directory import DirectoryRepository
from vela.data.index_repository import now_ms

log = logging.getLogger(__name__)

LIST_IDLE_TIMEOUT_S = 60.0
AUTO_LIST_EVERY_MS = 24 * 60 * 60 * 1000


@dataclass(frozen=True, slots=True)
class ListProgress:
    count: int
    running: bool
    complete: bool


class ChannelListService:
    def __init__(
        self,
        directory: DirectoryRepository,
        client_for: Callable[[int], IrcClient | None],
        auto_enabled: Callable[[], bool],
        now: Callable[[], int] = now_ms,
        idle_timeout_s: float = LIST_IDLE_TIMEOUT_S,
    ) -> None:
        self._dir = directory
        self._client_for = client_for
        self._auto = auto_enabled
        self._now = now
        self._timeout = idle_timeout_s
        self._collectors: dict[int, ChannelListCollector] = {}
        self._watchdogs: dict[int, asyncio.Task[None]] = {}
        self._last_line: dict[int, float] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self.progress: StateValue[dict[int, ListProgress]] = StateValue({})
        """Progress per profile (for the channel list UI)."""

    def running(self, profile_id: int) -> bool:
        return profile_id in self._collectors

    async def on_registered(self, profile_id: int) -> None:
        """Connection registered: automatic LIST if enabled and due for this network."""
        if not self._auto():
            return
        net = await asyncio.to_thread(self._dir.network_for_profile, profile_id)
        if net is None:
            return
        if net.last_list_at is not None and self._now() - net.last_list_at < AUTO_LIST_EVERY_MS:
            return
        await self.request(profile_id, origin="auto-list")

    async def request(self, profile_id: int, origin: str = "list") -> bool:
        """Send LIST on the profile's connection; false if not connected or already running."""
        client = self._client_for(profile_id)
        if client is None or profile_id in self._collectors:
            return False
        self._collectors[profile_id] = ChannelListCollector()
        self._last_line[profile_id] = asyncio.get_running_loop().time()
        self._publish(profile_id, 0, running=True, complete=False)
        try:
            await client.send_raw("LIST", origin=origin)
        except (NotConnectedError, OSError):
            self._collectors.pop(profile_id, None)
            self._publish(profile_id, 0, running=False, complete=False)
            return False
        self._watchdogs[profile_id] = asyncio.get_running_loop().create_task(self._watch(profile_id))
        return True

    def on_traffic(self, profile_id: int, ev: TrafficEvent) -> None:
        col = self._collectors.get(profile_id)
        if col is None or ev.direction is not Direction.IN:
            return
        if not col.feed(ev.message):
            return
        self._last_line[profile_id] = asyncio.get_running_loop().time()
        if col.complete:
            self._spawn(self._finish(profile_id))
        elif len(col.channels) % 200 == 0:
            self._publish(profile_id, len(col.channels), running=True, complete=False)

    def on_disconnected(self, profile_id: int) -> None:
        if profile_id in self._collectors:
            self._spawn(self._finish(profile_id))

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _watch(self, profile_id: int) -> None:
        loop = asyncio.get_running_loop()
        while profile_id in self._collectors:
            await asyncio.sleep(min(5.0, self._timeout))
            if loop.time() - self._last_line.get(profile_id, loop.time()) >= self._timeout:
                await self._finish(profile_id)
                return

    async def _finish(self, profile_id: int) -> None:
        col = self._collectors.pop(profile_id, None)
        task = self._watchdogs.pop(profile_id, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        if col is None:
            return
        channels = col.channels
        net = await asyncio.to_thread(self._dir.network_for_profile, profile_id)
        if net is not None and channels:
            rows = [(c.name, c.users, c.topic) for c in channels]
            await asyncio.to_thread(self._dir.apply_list, net.id, rows, col.complete)
        if not col.complete:
            log.info("incomplete LIST on profile %d: %d channels (IRC-LIST)", profile_id, len(channels))
        self._publish(profile_id, len(channels), running=False, complete=col.complete)

    def _publish(self, profile_id: int, count: int, *, running: bool, complete: bool) -> None:
        self.progress.set({**self.progress.value, profile_id: ListProgress(count, running, complete)})


__all__ = ["AUTO_LIST_EVERY_MS", "ChannelListService", "ListProgress"]
