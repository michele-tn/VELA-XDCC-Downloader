"""Live search on PW Search Engine (D-051): parsers on the shared fixture, ingestion into the local
index and directory, errors and the automatic announcement sources. No real service is contacted:
HTTP is a fake callable."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path

import pytest

from conftest import FIXTURES
from vela.core_irc import parser
from vela.core_irc.client import TrafficEvent
from vela.core_irc.connection_sm import ConnState
from vela.core_irc.explainer import CommandExplainer, Direction
from vela.data.database import Database
from vela.data.directory import DirectoryRepository, SearchScope
from vela.data.index_repository import IndexRepository, SearchFilter, SourceKind
from vela.data.search import query_parser
from vela.data.settings import CONSENT_VERSION, SearchMode
from vela.services import pw_search
from vela.services.app_services import AppServices
from vela.services.connections import ConnectionInfo
from vela.services.global_sync import HttpFailure, HttpResult

DOC = json.loads((FIXTURES / "pw_search.json").read_text(encoding="utf-8"))


def _hit_dict(h: pw_search.PwHit) -> dict[str, object]:
    return {"network": h.network, "host": h.host, "channel": h.channel, "bot": h.bot, "pack": h.pack,
            "size": h.size, "name": h.name}  # fmt: skip


def test_parse_nets_and_chans() -> None:
    assert pw_search.parse_nets(DOC["nets"]["body"].encode()) == DOC["nets"]["expected"]
    assert pw_search.parse_chans(DOC["chans"]["body"].encode()) == DOC["chans"]["expected"]


def test_parse_find_keeps_only_valid_records() -> None:
    hits = pw_search.parse_find(DOC["find"]["body"].encode())
    assert [_hit_dict(h) for h in hits] == DOC["find"]["expected"]


@pytest.mark.parametrize(("text", "expected"), DOC["sizes"])
def test_parse_size(text: str, expected: int | None) -> None:
    assert pw_search.parse_size(text) == expected


@pytest.mark.parametrize(("text", "expected"), DOC["queries"])
def test_query_param(text: str, expected: str | None) -> None:
    assert pw_search.query_param(text) == expected


class FakeHttp:
    def __init__(self, status: int = 200, fail: bool = False) -> None:
        self.urls: list[str] = []
        self.headers: list[dict[str, str]] = []
        self.status = status
        self.fail = fail

    def __call__(
        self, url: str, headers: dict[str, str], max_bytes: int, cancel: threading.Event | None = None
    ) -> HttpResult:
        self.urls.append(url)
        self.headers.append(headers)
        if self.fail:
            raise HttpFailure("offline")
        name = url.rsplit("/", 1)[1].split(".php", maxsplit=1)[0]
        body = DOC[name]["body"].encode() if self.status == 200 else b""
        return HttpResult(self.status, {}, body, True)


@pytest.fixture
def repos(tmp_path: Path) -> tuple[IndexRepository, DirectoryRepository]:
    db = Database(tmp_path)
    return IndexRepository(db), DirectoryRepository(db)


def _client(repos: tuple[IndexRepository, DirectoryRepository], http: FakeHttp) -> pw_search.PwSearch:
    clock = iter(range(0, 10_000, 5))
    return pw_search.PwSearch(repos[0], repos[1], http, clock=lambda: float(next(clock)))


def test_search_ingests_results_and_networks(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    index, directory = repos
    http = FakeHttp()
    res = _client(repos, http).search("ubuntu -beta")
    assert res == pw_search.PwResult(5)
    assert [u.rsplit("/", 1)[1] for u in http.urls] == ["nets.php", "chans.php", "find.php?q=ubuntu"]
    assert all(u.startswith(pw_search.BASE_URL) for u in http.urls)
    assert all(h["User-Agent"].startswith("VELA/") for h in http.headers)
    nets = {n.name: n for n in directory.networks()}
    assert set(nets) == {"NetAlpha", "NetBeta", "NetDelta"}
    assert all(n.port == 6667 and not n.tls for n in nets.values())
    assert {c.name for c in directory.channels(nets["NetAlpha"].id)} == {"#films", "#music"}
    src = [s for s in index.all_sources() if s.kind is SourceKind.GLOBAL_LIVE]
    assert len(src) == 1 and src[0].pack_count == 5 and src[0].kind.is_global
    sel = directory.resolve_scope(SearchScope.GLOBALNET, None, "")
    hits = index.search(SearchFilter(query_parser.parse("ubuntu"), scope=sel.scope), 50, 0)
    assert [(h.row.network, h.row.bot, h.row.pack_number) for h in hits] == [("NetBeta", "SW|LINUX|05", 5)]
    assert hits[0].row.profile_id == -nets["NetBeta"].id
    # Local sources never see the global results.
    assert index.search(SearchFilter(query_parser.parse("ubuntu")), 50, 0) == []


def test_second_search_reuses_directory_and_upserts(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    index, _ = repos
    http = FakeHttp()
    client = _client(repos, http)
    client.search("ubuntu")
    client.search("documentary")
    assert [u.rsplit("/", 1)[1] for u in http.urls][-1] == "find.php?q=documentary"
    assert sum(1 for u in http.urls if "nets.php" in u) == 1
    assert index.total_packs() == 5  # same records: updated, not duplicated


def test_short_query_sends_nothing(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    http = FakeHttp()
    assert _client(repos, http).search(" x ") == pw_search.PwResult(0)
    assert http.urls == []


@pytest.mark.parametrize(("http", "code"), [(FakeHttp(fail=True), "IDX-NET"), (FakeHttp(status=403), "IDX-AUTH"),
                                            (FakeHttp(status=500), "IDX-NET")])  # fmt: skip
def test_errors_are_typed_and_keep_the_index(
    repos: tuple[IndexRepository, DirectoryRepository], http: FakeHttp, code: str
) -> None:
    index, _ = repos
    res = _client(repos, http).search("ubuntu")
    assert res.hits == 0 and res.error == code
    assert index.total_packs() == 0


# --- wiring in AppServices -------------------------------------------------------------------------

class _Secrets:
    def __init__(self) -> None:
        self.v: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.v.get(key)

    def set(self, key: str, value: str) -> None:
        self.v[key] = value

    def delete(self, key: str) -> None:
        self.v.pop(key, None)


def _ev(line: str) -> TrafficEvent:
    m = parser.parse(line)
    assert m is not None
    return TrafficEvent("1", 1, Direction.IN, m, CommandExplainer().explain(m, Direction.IN, "me"), None)


def test_own_join_creates_one_announcement_source(tmp_path: Path) -> None:
    async def body() -> None:
        s = AppServices(tmp_path / "data", _Secrets())
        try:
            s.connections.connections.set({1: ConnectionInfo(1, "MyNet", ConnState.CONNECTED, "Me", None)})
            s._on_traffic(1, _ev(":Other!u@h JOIN #files"))  # someone else: ignored
            s._on_traffic(1, _ev(":me!u@h JOIN :#Files"))
            s._on_traffic(1, _ev(":Me!u@h JOIN #files"))  # same channel again: no duplicate
            await asyncio.sleep(0.3)
            own = [x for x in s.index.all_sources() if x.kind is SourceKind.CHANNEL_ANNOUNCE]
            assert [(x.profile_id, x.network, x.channel, x.enabled) for x in own] == [(1, "MyNet", "#Files", True)]
            assert s.sources_changed.value == 1
            s.update_settings(auto_sources=False)
            s._on_traffic(1, _ev(":me!u@h JOIN #other"))
            await asyncio.sleep(0.2)
            assert len([x for x in s.index.all_sources() if x.kind is SourceKind.CHANNEL_ANNOUNCE]) == 1
        finally:
            await s.stop()

    asyncio.run(body())


def test_global_mode_runs_live_search_once_per_text(tmp_path: Path) -> None:
    async def body() -> None:
        s = AppServices(tmp_path / "data", _Secrets())
        try:
            http = FakeHttp()
            s.pw = pw_search.PwSearch(s.index, s.directory, http, clock=lambda: 1000.0 + len(http.urls) * 5)
            s.update_settings(search_mode=SearchMode.GLOBAL_INDEX, global_consent_at=1,
                              global_consent_version=CONSENT_VERSION)  # fmt: skip
            await s.apply_scope()
            s.search.set_query("ubuntu")
            for _ in range(100):
                await asyncio.sleep(0.05)
                v = s.search.ui.value
                if v.queried and not v.loading and v.providers and not v.live_running:
                    break
            ui = s.search.ui.value
            assert ui.outcome == "OK" and ui.live_error is None
            assert [h.row.name for h in ui.hits] == ["ubuntu-25.04-desktop-amd64.iso"]
            finds = sum(1 for u in http.urls if "find.php" in u)
            s.search.refresh()  # same text: no new request
            await asyncio.sleep(0.5)
            assert sum(1 for u in http.urls if "find.php" in u) == finds == 1
            s.update_settings(pw_live=False)
            s.search.forget_live()
            s.search.refresh()
            await asyncio.sleep(0.5)
            assert sum(1 for u in http.urls if "find.php" in u) == 1
        finally:
            await s.stop()

    asyncio.run(body())


def test_local_mode_never_contacts_the_service(tmp_path: Path) -> None:
    async def body() -> None:
        s = AppServices(tmp_path / "data", _Secrets())
        try:
            http = FakeHttp()
            s.pw = pw_search.PwSearch(s.index, s.directory, http)
            await s.apply_scope()
            s.search.set_query("ubuntu")
            await asyncio.sleep(1.2)
            assert http.urls == []
        finally:
            await s.stop()

    asyncio.run(body())


def test_rate_limited_directory_stops_the_search(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    http = FakeHttp(status=429)
    res = _client(repos, http).search("ubuntu")
    assert res.error == "IDX-RATE" and res.retry_after_s > 0
    assert [u.rsplit("/", 1)[1] for u in http.urls] == ["nets.php"]  # nothing after the 429
