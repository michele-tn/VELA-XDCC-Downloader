"""Wiring of the Windows app services (equivalent of `VelaApplication.kt`), without Qt.

A single owner for each resource: the download engine mutates downloads,
the connection manager owns the IRC clients, `SourceSync` writes the index.
All async methods must run on the network asyncio loop (`AsyncRuntime`).
Data in `%LOCALAPPDATA%\\VELA` (overridable with `VELA_DATA_DIR` for tests
and manual trials), secrets in the Credential Manager through keyring.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from dataclasses import replace
from pathlib import Path

from vela.core_dcc.validator import OfferPolicy
from vela.core_irc.client import TrafficEvent
from vela.core_irc.connection_sm import ConnState
from vela.core_irc.explainer import Direction
from vela.core_irc.flow import StateValue
from vela.core_irc.log_masker import LogMasker
from vela.data.database import Database
from vela.data.directory import DirectoryRepository, SearchScope
from vela.data.global_store import GlobalStore
from vela.data.index_repository import LOCAL_SCOPE, IndexRepository, PackScope, SearchHit, Source, SourceKind, now_ms
from vela.data.secret_store import KeyringSecretStore, SecretStore
from vela.data.server_profile import ServerProfile
from vela.data.server_repository import ServerRepository
from vela.data.settings import AppSettings, SearchMode, SettingsRepository
from vela.download.engine import DownloadEngine
from vela.download.model import DownloadRequest, EngineConfig
from vela.download.part_storage import WindowsPartStorage, default_destination
from vela.download.sqlite_store import SqliteDownloadStore
from vela.services.channel_lists import ChannelListService
from vela.services.connections import CommandLog, ConnectionInfo, ConnectionManager, ConnectOptions
from vela.services.global_sync import GlobalSync, UrllibHttp
from vela.services.live import LiveProvider
from vela.services.pw_search import PwSearch
from vela.services.search import SearchController
from vela.services.sources import SourceSync
from vela.services.xdcceu_search import XdccEuSearch

GLOBAL_TICK_S = 60.0
"""How often to check whether a source (global or packlist) is due for refresh."""
STALE_MIN_MS = 24 * 60 * 60 * 1000

log = logging.getLogger(__name__)


def data_dir() -> Path:
    override = os.environ.get("VELA_DATA_DIR")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA")
    return (Path(local) if local else Path.home() / "AppData" / "Local") / "VELA"


def engine_config(s: AppSettings) -> EngineConfig:
    return EngineConfig(
        max_active=s.max_parallel,
        same_bot_delay_ms=s.same_bot_delay_sec * 1000,
        offer_timeout_ms=s.offer_timeout_sec * 1000,
        inactivity_timeout_ms=s.inactivity_timeout_sec * 1000,
        send_acks=not s.turbo_ack,
        passive_port_min=s.passive_port_min,
        passive_port_max=s.passive_port_max,
    )


def offer_policy(s: AppSettings) -> OfferPolicy:
    return OfferPolicy(allow_local_hosts=s.allow_local_dcc_hosts, allow_passive=s.passive_dcc)


def destination(s: AppSettings) -> Path:
    return Path(s.download_tree_uri) if s.download_tree_uri else default_destination()


SHUTDOWN_WAIT_S = 10.0
"""Longest wait for worker threads at exit (a live request stops at its next block or socket timeout)."""


class AppServices:
    def __init__(self, base_dir: Path | None = None, secrets: SecretStore | None = None) -> None:
        self.base_dir = base_dir or data_dir()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.settings_repo = SettingsRepository(self.base_dir)
        self.settings_repo.ensure_global_nick()
        self.settings: AppSettings = self.settings_repo.load()
        self.db = Database(self.base_dir)
        self.index = IndexRepository(self.db)
        self.servers = ServerRepository(self.db, secrets or KeyringSecretStore())
        self.download_store = SqliteDownloadStore(self.base_dir / "downloads.sqlite3")
        self.storage = WindowsPartStorage(self.base_dir / "parts", lambda: destination(self.settings))
        self.command_log = CommandLog()
        self.masker = LogMasker()
        self.sync = SourceSync(self.index)
        self.directory = DirectoryRepository(self.db)
        self.global_store = GlobalStore(self.db)
        self.http = UrllibHttp(lambda: self.settings.allow_local_dcc_hosts)
        self.global_sync = GlobalSync(
            self.db, self.index, self.directory, self.global_store, self.base_dir / "global",
            interval_min=lambda: self.settings.global_interval_min,
            budget_mb=lambda: self.settings.global_budget_mb,
            http=self.http.get,
        )  # fmt: skip
        self.pw = PwSearch(self.index, self.directory, self.http.get)
        self.xdcceu = XdccEuSearch(self.index, self.directory, self.http.get)
        self.search = SearchController(self.index, self.global_outcome, self.live_providers)
        self.connections = ConnectionManager(
            self.command_log,
            lambda: ConnectOptions(self.settings.global_nick, self.settings.invisible_mode),
            self._load_profile,
            on_traffic=self._on_traffic,
        )
        self.channel_lists = ChannelListService(
            self.directory, self.connections.client, lambda: self.settings.auto_channel_list
        )
        self._conn_states: dict[int, ConnState] = {}
        self.sources_changed: StateValue[int] = StateValue(0)
        """Incremented when a source is added automatically (the Sources screen reloads)."""
        self._tick_task: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._last_packlist_run: dict[int, int] = {}
        self.engine = DownloadEngine(
            self.connections, self.storage, self.download_store,
            lambda: offer_policy(self.settings), config=lambda: engine_config(self.settings),
        )
        self.engine.security.add_listener(
            lambda n: self.command_log.record_notice(n, self.connections.server_name(n.network_id)))

    @property
    def log_dir(self) -> Path:
        return self.base_dir / "logs"

    async def _load_profile(self, profile_id: int) -> ServerProfile | None:
        return await asyncio.to_thread(self.servers.get, profile_id)

    def rebuild_masker(self) -> None:
        """Known secrets of all profiles: none appears in the file logs (CONTRACTS §15)."""
        secrets: list[str] = []
        masker_hosts: list[str] = []
        for p in self.servers.list_profiles():
            full = self.servers.get(p.id)
            if full is None:
                continue
            s = full.secrets
            secrets += [x for x in (s.server_password, s.sasl_password) if x]
            secrets += list(s.channel_keys.values())
            secrets += list(s.perform_commands)
            masker_hosts.append(full.host)
        masker = LogMasker(secrets)
        for h in masker_hosts:
            masker.known_server(h)
        self.masker = masker

    def mask(self, line: str) -> str:
        return self.masker.mask(line)

    def update_settings(self, **changes: object) -> AppSettings:
        """Update and save the settings (atomic write); they apply from the next operation."""
        self.settings = self.settings_repo.update(lambda s: replace(s, **changes))  # type: ignore[arg-type]
        return self.settings

    # --- global index, channel list, scopes (M6) ----------------------------------------------

    def _on_traffic(self, profile_id: int, ev: TrafficEvent) -> None:
        self.sync.on_traffic(profile_id, ev)
        self.channel_lists.on_traffic(profile_id, ev)
        self._auto_source(profile_id, ev)

    def live_providers(self) -> list[LiveProvider]:
        """Live providers enabled now (D-051, D-052). With xdcc.eu off, no request reaches it."""
        s = self.settings
        out: list[LiveProvider] = []
        if s.pw_live:
            out.append(self.pw)
        if s.xdcceu_enabled:
            out.append(self.xdcceu)
        return out

    def _auto_source(self, profile_id: int, ev: TrafficEvent) -> None:
        """Our own JOIN: the channel's announcements become a source automatically (D-051).

        Nothing is preloaded: only channels the user joins (auto-join of their profiles, the
        console, a download) are recorded, and the source can be disabled or deleted as usual.
        """
        m = ev.message
        if ev.direction is not Direction.IN or m.command != "JOIN" or not m.params or m.prefix is None:
            return
        info = self.connections.connections.value.get(profile_id)
        if info is None or info.nick is None or m.prefix.nick is None or m.prefix.nick.lower() != info.nick.lower():
            return
        if not self.settings.auto_sources:
            return
        channel = m.params[0].split(",")[0]
        if not channel.startswith(("#", "&")):
            return
        work = self._ensure_announce_source(profile_id, info.server_name, channel)
        task = asyncio.get_running_loop().create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _ensure_announce_source(self, profile_id: int, network: str, channel: str) -> None:
        def ensure() -> bool:
            low = channel.lower()
            for s in self.index.all_sources():
                if s.kind is SourceKind.CHANNEL_ANNOUNCE and s.profile_id == profile_id and s.channel.lower() == low:
                    return False
            self.index.add_source(
                Source(SourceKind.CHANNEL_ANNOUNCE, profile_id, network, channel, "", "", channel, True, now_ms())
            )
            return True

        try:
            if await asyncio.to_thread(ensure):
                await self.refresh_sources()
                self.sources_changed.set(self.sources_changed.value + 1)
        except sqlite3.Error as e:
            log.warning("automatic source not recorded (%s)", type(e).__name__)

    def _on_connections(self, infos: dict[int, ConnectionInfo]) -> None:
        loop = asyncio.get_running_loop()
        for pid, info in infos.items():
            before = self._conn_states.get(pid)
            self._conn_states[pid] = info.state
            if info.state is ConnState.CONNECTED and before is not ConnState.CONNECTED:
                task = loop.create_task(self.channel_lists.on_registered(pid))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
            elif info.state is not ConnState.CONNECTED and before is ConnState.CONNECTED:
                self.channel_lists.on_disconnected(pid)

    def refresh_directory(self) -> None:
        """Networks of user profiles in the channel list (worker thread)."""
        rows = [(p.id, p.name, p.host, p.port, p.tls, p.auto_join) for p in self.servers.list_profiles()]
        self.directory.sync_profiles(rows)

    def global_outcome(self) -> str:
        """Typed outcome of the global mode (CONTRACTS §12; M6_DESIGN §1). Worker thread."""
        sources = [s for s in self.index.all_sources() if s.kind.is_global]
        if self.index.total_packs() == 0:
            errors = {st.last_error for st in self.global_store.all()}
            return "INDEX_UNAUTHORIZED" if "IDX-AUTH" in errors else "INDEX_MISSING"
        if sources:
            iv = self.global_sync.interval_ms() or STALE_MIN_MS
            limit = now_ms() - max(3 * iv, STALE_MIN_MS)
            if all(s.last_success_at is None or s.last_success_at < limit for s in sources):
                return "INDEX_STALE"
        return "OK"

    def current_scope(self) -> PackScope:
        """Scope to apply to the search according to mode and saved settings. Worker thread."""
        s = self.settings
        if s.search_mode is not SearchMode.GLOBAL_INDEX or not s.has_global_consent:
            return LOCAL_SCOPE
        sel = self.directory.resolve_scope(
            SearchScope(s.search_scope.value), s.scope_network_id or None, s.scope_channel
        )
        return sel.scope

    async def apply_scope(self) -> None:
        """Recompute the scope and restart the search (query and filters stay)."""
        s = self.settings
        if s.search_mode is SearchMode.GLOBAL_INDEX and s.has_global_consent and s.pw_live:
            await asyncio.to_thread(self.pw.refresh_directory)  # networks/channels for the scope row
        scope = await asyncio.to_thread(self.current_scope)
        self.search.set_scope(scope)

    async def download_hit(self, h: SearchHit) -> tuple[int, str | None]:
        """Enqueue the download; for a global pack, use or create the network's profile (M6_DESIGN §4).

        Returns (download id, name of the created profile or ``None``).
        """
        r = h.row
        created: str | None = None
        pid = r.profile_id
        if pid < 0:
            pid, created = await asyncio.to_thread(self._profile_for_network, -pid, r.channel)
        req = DownloadRequest(
            network_id=str(pid), server_name=r.network, channel=r.channel or None, bot=r.bot,
            pack=r.pack_number, listed_name=r.name, listed_size=r.size_bytes,
        )  # fmt: skip
        return await self.engine.enqueue(req), created

    def _profile_for_network(self, network_id: int, channel: str) -> tuple[int, str | None]:
        net = self.directory.network(network_id)
        if net is None:
            raise LookupError("network not found")
        if net.profile_id is not None and self.servers.get(net.profile_id) is not None:
            return net.profile_id, None
        host = net.host.lower()
        for p in self.servers.list_profiles():
            if p.host.lower() == host:
                self.directory.link_profile(net.id, p.id)
                return p.id, None
        profile = ServerProfile(name=net.name, host=net.host, port=net.port, tls=net.tls)
        pid = self.servers.save(profile)
        self.directory.link_profile(net.id, pid)
        self.refresh_directory()
        return pid, net.name

    async def _tick(self) -> None:
        """Periodic checks: global index endpoint and packlist URLs (own crawler)."""
        while True:
            try:
                for sid in await asyncio.to_thread(self.global_sync.due_sources):
                    await asyncio.to_thread(self.global_sync.sync_blocking, sid)
                await self._packlists_due()
            except (OSError, sqlite3.Error) as e:
                log.warning("periodic refresh failed (%s)", type(e).__name__)
            await asyncio.sleep(GLOBAL_TICK_S)

    async def _packlists_due(self) -> None:
        s = self.settings
        if not s.periodic_sync:
            return
        every = s.sync_interval_hours * 60 * 60 * 1000
        t = now_ms()
        for src in await asyncio.to_thread(self.index.all_sources):
            if src.kind is not SourceKind.PACKLIST_URL or not src.enabled:
                continue
            last = max(src.last_attempt_at or 0, self._last_packlist_run.get(src.id, 0))
            if t - last >= every:
                self._last_packlist_run[src.id] = t
                await self.sync.sync_url(src.id)

    async def start(self) -> None:
        await asyncio.to_thread(self.rebuild_masker)
        self.sync.set_sources(await asyncio.to_thread(self.index.all_sources))
        await asyncio.to_thread(self.refresh_directory)
        self.connections.connections.add_listener(self._on_connections)
        await self.apply_scope()
        await self.engine.restore()
        self._tick_task = asyncio.get_running_loop().create_task(self._tick())

    async def refresh_sources(self) -> None:
        self.sync.set_sources(await asyncio.to_thread(self.index.all_sources))

    async def stop(self) -> None:
        if self._tick_task is not None:
            self._tick_task.cancel()
        await self.engine.shutdown()
        await self.search.close()
        await self.sync.flush()
        await self.connections.disconnect_all()
        # Worker threads (UI reads, live providers) finish their current job before SQLite closes:
        # closing a connection while another thread runs a query on it crashes the process
        # (access violation seen in a UI test, D-052). New jobs are refused from here on.
        try:
            await asyncio.wait_for(asyncio.get_running_loop().shutdown_default_executor(), SHUTDOWN_WAIT_S)
        except TimeoutError:
            log.warning("worker threads still running after %.0f s at exit", SHUTDOWN_WAIT_S)
        self.download_store.close()
        self.db.close()
