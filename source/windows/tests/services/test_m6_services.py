"""M6 services: automatic LIST, profile from directory to download, global search outcomes."""

from __future__ import annotations

import asyncio
from pathlib import Path

from vela.core_irc import parser
from vela.core_irc.client import TrafficEvent
from vela.core_irc.explainer import CommandExplainer, Direction
from vela.data.database import Database
from vela.data.directory import DirectoryRepository, FeedNetwork, SearchScope
from vela.data.index_repository import GlobalRow, SearchFilter, Source, SourceKind
from vela.data.search import query_parser
from vela.data.server_profile import ServerProfile
from vela.services.app_services import AppServices
from vela.services.channel_lists import AUTO_LIST_EVERY_MS, ChannelListService

T = 1_765_800_000_000


class MemorySecrets:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def set(self, key: str, value: str) -> None:
        self.values[key] = value

    def delete(self, key: str) -> None:
        self.values.pop(key, None)


class StubClient:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str | None]] = []

    async def send_raw(self, line: str, origin: str | None = None) -> None:
        self.sent.append((line, origin))


def _ev(line: str) -> TrafficEvent:
    m = parser.parse(line)
    assert m is not None
    return TrafficEvent("1", 1, Direction.IN, m, CommandExplainer().explain(m, Direction.IN, "me"), None)


def test_auto_list_once_per_day_and_partial_on_timeout(tmp_path: Path) -> None:
    db = Database(tmp_path)
    clock = [T]
    directory = DirectoryRepository(db, lambda: clock[0])
    directory.sync_profiles([(1, "Net", "irc.example.net", 6697, True, ())])
    client = StubClient()
    auto = [True]
    svc = ChannelListService(directory, lambda _p: client, lambda: auto[0], now=lambda: clock[0], idle_timeout_s=0.2)

    async def body() -> None:
        await svc.on_registered(1)
        assert client.sent == [("LIST", "auto-list")]
        for line in (":s 321 me Channel :Users Name", ":s 322 me #a 5 :topic", ":s 323 me :End of /LIST"):
            svc.on_traffic(1, _ev(line))
        await asyncio.sleep(0.05)
        assert not svc.running(1)
        assert svc.progress.value[1].complete
        await svc.on_registered(1)  # less than 24 h later: no new LIST
        assert len(client.sent) == 1
        clock[0] += AUTO_LIST_EVERY_MS + 1
        auto[0] = False
        await svc.on_registered(1)  # option disabled
        assert len(client.sent) == 1
        auto[0] = True
        await svc.on_registered(1)
        assert len(client.sent) == 2
        svc.on_traffic(1, _ev(":s 322 me #b 2 :x"))
        await asyncio.sleep(0.5)  # no lines: partial result
        prog = svc.progress.value[1]
        assert not prog.running
        assert not prog.complete
        assert prog.count == 1

    asyncio.run(body())
    net = directory.network_for_profile(1)
    assert net is not None
    assert net.last_list_at == T  # updated only by the complete LIST
    assert {c.name for c in directory.channels(net.id)} == {"#a", "#b"}
    db.close()


def test_download_of_global_hit_reuses_or_creates_profile(tmp_path: Path) -> None:
    async def body() -> None:
        s = AppServices(tmp_path / "data", MemorySecrets())
        try:
            ids = s.directory.apply_feed(
                [FeedNetwork("ExampleNet", "irc.example.net", 6697, True, (("#files", False),))], full=True
            )
            src = Source(SourceKind.GLOBAL_ENDPOINT, 0, "x", "", "", "https://i.example/", "g", True, 1)
            g = s.index.add_source(src)
            nid = ids["examplenet"]
            row = GlobalRow(-nid, "ExampleNet", "#files", "Bot", 3, "A.mkv", 10, None, None)
            s.index.apply_global(g, [row], [], True)
            scope = s.directory.resolve_scope(SearchScope.GLOBALNET, None, "").scope
            hits = s.index.search(SearchFilter(query_parser.parse("a"), scope=scope), 10, 0)
            assert [h.row.profile_id for h in hits] == [-nid]
            pid, created = await asyncio.to_thread(s._profile_for_network, nid, "#files")
            assert created == "ExampleNet"
            profile = s.servers.get(pid)
            assert profile is not None
            assert profile.host == "irc.example.net"
            assert profile.secrets.server_password is None
            pid2, created2 = await asyncio.to_thread(s._profile_for_network, nid, "#files")
            assert (pid2, created2) == (pid, None)
            assert len(s.servers.list_profiles()) == 1
            net = s.directory.network(nid)
            assert net is not None
            assert net.profile_id == pid
        finally:
            await s.stop()

    asyncio.run(body())


def test_existing_profile_with_same_host_is_linked(tmp_path: Path) -> None:
    async def body() -> None:
        s = AppServices(tmp_path / "data", MemorySecrets())
        try:
            pid = s.servers.save(ServerProfile(name="Mine", host="IRC.Example.NET"))
            ids = s.directory.apply_feed([FeedNetwork("ExampleNet", "irc.example.net", 6697, True)], full=True)
            got, created = await asyncio.to_thread(s._profile_for_network, ids["examplenet"], "#x")
            assert (got, created) == (pid, None)
        finally:
            await s.stop()

    asyncio.run(body())


def test_global_outcome_missing_unauthorized_stale_ok(tmp_path: Path) -> None:
    async def body() -> None:
        s = AppServices(tmp_path / "data", MemorySecrets())
        try:
            assert s.global_outcome() == "INDEX_MISSING"
            sid = s.global_sync.add_endpoint("https://index.example.org/manifest.json")
            s.global_store.update(sid, last_error="IDX-AUTH")
            assert s.global_outcome() == "INDEX_UNAUTHORIZED"
            ids = s.directory.apply_feed([FeedNetwork("N", "irc.n.example", 6667, False)], full=True)
            s.index.apply_global(sid, [GlobalRow(-ids["n"], "N", "#c", "B", 1, "x.mkv", 1, None, None)], [], True)
            assert s.global_outcome() == "OK"
            with s.db.transaction() as conn:
                conn.execute("UPDATE sources SET last_success_at = 1 WHERE id = ?", (sid,))
            assert s.global_outcome() == "INDEX_STALE"
        finally:
            await s.stop()

    asyncio.run(body())
