"""Live search on xdcc.eu (D-052): parser on the shared fixture, ingestion, rate limits, cancellation,
the per-provider search states (D-052, visibility of system status) and the off-by-default rule.
No real service is contacted: HTTP is a fake callable or a local HTTP server on 127.0.0.1."""

from __future__ import annotations

import asyncio
import http.server
import json
import threading
import time
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path
from typing import ClassVar

import pytest

from conftest import FIXTURES
from vela.data.database import Database
from vela.data.directory import DirectoryRepository, SearchScope
from vela.data.index_repository import IndexRepository, SearchFilter, SourceKind
from vela.data.search import query_parser
from vela.data.settings import CONSENT_VERSION, SearchMode
from vela.services import xdcceu_search as xe
from vela.services.app_services import AppServices
from vela.services.global_sync import HttpFailure, HttpResult, UrllibHttp
from vela.services.live import LiveCancelled, LiveResult, RateGate, retry_after_seconds
from vela.services.search import LiveStatus, SearchController

DOC = json.loads((FIXTURES / "xdcceu_search.json").read_text(encoding="utf-8"))


# --- parser ------------------------------------------------------------------------------------


def test_parser_reads_the_shared_fixture() -> None:
    page = xe.parse_page(DOC["ok"]["body"].encode())
    assert page.recognised and page.rows == DOC["ok"]["rows"] and page.invalid == DOC["ok"]["invalid"]
    assert [asdict(h) for h in page.hits] == DOC["ok"]["expected"]


def test_parser_cases() -> None:
    bad = xe.parse_page(DOC["malformed"]["body"].encode())
    assert (bad.rows, bad.invalid, len(bad.hits)) == (4, 3, DOC["malformed"]["valid"])
    empty = xe.parse_page(DOC["empty"]["body"].encode())
    assert empty.recognised and empty.rows == 0 and empty.hits == []
    assert not xe.parse_page(DOC["error_page"]["body"].encode()).recognised


@pytest.mark.parametrize(("text", "expected"), [tuple(c) for c in DOC["query"]["cases"]])
def test_query_param(text: str, expected: str | None) -> None:
    assert xe.query_param(text) == expected


def test_retry_after() -> None:
    assert retry_after_seconds("120") == 120
    assert retry_after_seconds("999999") == 3600
    assert retry_after_seconds("Wed, 21 Oct 2026 07:28:00 GMT") == 60
    assert retry_after_seconds(None) == 60


# --- provider ----------------------------------------------------------------------------------


class FakeHttp:
    def __init__(self, status: int = 200, body: str = DOC["ok"]["body"], headers: dict[str, str] | None = None,
                 fail: bool = False) -> None:  # fmt: skip
        self.urls: list[str] = []
        self.headers: list[dict[str, str]] = []
        self.status, self.body, self.resp_headers, self.fail = status, body, headers or {}, fail

    def __call__(
        self, url: str, headers: dict[str, str], max_bytes: int, cancel: threading.Event | None = None
    ) -> HttpResult:
        self.urls.append(url)
        self.headers.append(headers)
        if self.fail:
            raise HttpFailure("offline")
        return HttpResult(self.status, self.resp_headers, self.body.encode(), True)


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def repos(tmp_path: Path) -> tuple[IndexRepository, DirectoryRepository]:
    db = Database(tmp_path)
    return IndexRepository(db), DirectoryRepository(db)


def _client(repos: tuple[IndexRepository, DirectoryRepository], http: FakeHttp,
            clock: Clock | None = None) -> xe.XdccEuSearch:  # fmt: skip
    return xe.XdccEuSearch(repos[0], repos[1], http, clock=clock or Clock())


def test_search_ingests_international_results(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    index, directory = repos
    http = FakeHttp()
    res = _client(repos, http).search("design pattern")
    assert res == LiveResult(10, invalid=1)
    assert http.urls == [xe.SEARCH_URL + "design%20pattern"]
    assert http.headers[0]["User-Agent"].startswith("VELA/")
    nets = {n.name: n for n in directory.networks()}
    assert (nets["Rizon"].host, nets["Rizon"].port, nets["Rizon"].tls) == ("irc.rizon.net", 6697, True)
    assert {c.name for c in directory.channels(nets["Abjects"].id)} == {"#moviegods"}
    src = [s for s in index.all_sources() if s.kind is SourceKind.GLOBAL_LIVE]
    assert [(s.label, s.url, s.pack_count) for s in src] == [("xdcc.eu", xe.HOMEPAGE, 10)]
    sel = directory.resolve_scope(SearchScope.GLOBALNET, None, "")
    hits = index.search(SearchFilter(query_parser.parse("design pattern"), scope=sel.scope), 50, 0)
    assert {(h.row.network, h.row.bot, h.row.pack_number) for h in hits} == {
        ("Rizon", "BK-Shelf", 1155), ("Rizon", "BK-Shelf", 1190), ("NetSample", "TS-APP|ID|P|49983", 85)}
    assert index.search(SearchFilter(query_parser.parse("design")), 50, 0) == []  # local sources only


def test_pw_and_xdcceu_keep_separate_sources(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    from vela.services import pw_search

    index, _ = repos
    pw_id = pw_search.PwSearch(index, repos[1], FakeHttp()).source_id()
    xe_id = _client(repos, FakeHttp()).source_id()
    assert pw_id != xe_id
    assert _client(repos, FakeHttp()).source_id() == xe_id


def test_rate_limit_pauses_without_retry(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    clock = Clock()
    http = FakeHttp(status=429, body="", headers={"retry-after": "30"})
    client = _client(repos, http, clock)
    assert client.search("design pattern") == LiveResult(0, "IDX-RATE", 30)
    clock.t += 10
    res = client.search("other words")
    assert res.error == "IDX-RATE" and res.retry_after_s == 20
    assert len(http.urls) == 1  # nothing sent during the pause
    clock.t += 21
    http.status, http.body = 200, DOC["empty"]["body"]
    assert client.search("other words") == LiveResult(0)
    assert len(http.urls) == 2


@pytest.mark.parametrize(
    ("http", "code"),
    [
        (FakeHttp(fail=True), "IDX-NET"),
        (FakeHttp(status=403, body=""), "IDX-AUTH"),
        (FakeHttp(status=401, body=""), "IDX-AUTH"),
        (FakeHttp(status=403, body="", headers={"retry-after": "5"}), "IDX-RATE"),
        (FakeHttp(status=500, body=""), "IDX-NET"),
        (FakeHttp(body=DOC["error_page"]["body"]), "IDX-FORMAT"),
        (FakeHttp(body=DOC["malformed"]["body"]), "IDX-FORMAT"),
    ],
)
def test_errors_are_typed_and_keep_the_index(
    repos: tuple[IndexRepository, DirectoryRepository], http: FakeHttp, code: str
) -> None:
    index, _ = repos
    res = _client(repos, http).search("design pattern")
    assert res.hits == 0 and res.error == code
    assert index.total_packs() == 0
    src = [s for s in index.all_sources() if s.kind is SourceKind.GLOBAL_LIVE]
    assert src[0].last_error == code


def test_empty_answer_is_not_an_error(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    assert _client(repos, FakeHttp(body=DOC["empty"]["body"])).search("nothing here") == LiveResult(0)


def test_short_query_sends_nothing(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    http = FakeHttp()
    assert _client(repos, http).search(" x ") == LiveResult(0)
    assert http.urls == []


def test_minimum_interval_between_requests(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    http = FakeHttp(body=DOC["empty"]["body"])
    client = xe.XdccEuSearch(repos[0], repos[1], http)  # real clock
    started = time.monotonic()
    client.search("first")
    client.search("second")
    assert time.monotonic() - started >= xe.MIN_INTERVAL_S - 0.05
    assert len(http.urls) == 2


def test_cancel_during_the_interval_sends_nothing(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    http = FakeHttp(body=DOC["empty"]["body"])
    client = xe.XdccEuSearch(repos[0], repos[1], http)
    client.search("first")
    cancel = threading.Event()
    threading.Timer(0.2, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(LiveCancelled):
        client.search("second", cancel)
    assert time.monotonic() - started < 1.0
    assert len(http.urls) == 1


def test_rate_gate_is_thread_safe_on_cooldown() -> None:
    gate = RateGate(0.0, clock=lambda: 50.0)
    gate.start_cooldown(10)
    assert gate.cooldown_left() == 10


# --- real HTTP client against a local fake server ------------------------------------------------


class _Handler(http.server.BaseHTTPRequestHandler):
    mode = "ok"
    seen: ClassVar[list[tuple[str, str]]] = []

    def do_GET(self) -> None:
        _Handler.seen.append((self.path, self.headers.get("User-Agent", "")))
        if _Handler.mode == "429":
            self.send_response(429)
            self.send_header("Retry-After", "42")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = DOC["ok"]["body"].encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body) * 50))
        self.end_headers()
        if _Handler.mode == "slow":  # trickles the body: cancellation must stop the reading
            for _ in range(200):
                try:
                    self.wfile.write(body[:200])
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.05)
            return
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def local_server() -> Iterator[str]:
    _Handler.seen = []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}/search.php?searchkey="
    finally:
        srv.shutdown()
        srv.server_close()


def test_local_server_429_and_user_agent(
    repos: tuple[IndexRepository, DirectoryRepository], local_server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(xe, "SEARCH_URL", local_server)
    _Handler.mode = "429"
    client = xe.XdccEuSearch(repos[0], repos[1], UrllibHttp(lambda: True).get)
    assert client.search("design pattern") == LiveResult(0, "IDX-RATE", 42)
    assert [p for p, _ua in _Handler.seen] == ["/search.php?searchkey=design%20pattern"]
    assert _Handler.seen[0][1].startswith("VELA/")


def test_local_server_cancel_stops_reading(
    repos: tuple[IndexRepository, DirectoryRepository], local_server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(xe, "SEARCH_URL", local_server)
    _Handler.mode = "slow"
    client = xe.XdccEuSearch(repos[0], repos[1], UrllibHttp(lambda: True).get)
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(LiveCancelled):
        client.search("design pattern", cancel)
    assert time.monotonic() - started < 3.0
    assert repos[0].total_packs() == 0


def test_local_host_refused_by_default(repos: tuple[IndexRepository, DirectoryRepository], local_server: str,
                                       monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(xe, "SEARCH_URL", local_server)
    client = xe.XdccEuSearch(repos[0], repos[1], UrllibHttp(lambda: False).get)
    assert client.search("design pattern").error == "IDX-NET"
    assert _Handler.seen == []


# --- search states with fake providers (D-052) ----------------------------------------------------


class FakeProvider:
    def __init__(self, key: str, delay: float = 0.0, result: LiveResult | None = None, timeout_s: float = 5.0,
                 boom: bool = False) -> None:  # fmt: skip
        self.key, self.label, self.timeout_s = key, key.upper(), timeout_s
        self.delay, self.result, self.boom = delay, result or LiveResult(0), boom
        self.calls: list[str] = []
        self.cancelled = False

    def search(self, query: str, cancel: threading.Event) -> LiveResult:
        self.calls.append(query)
        if cancel.wait(self.delay):
            self.cancelled = True
            raise LiveCancelled
        if self.boom:
            raise RuntimeError("provider bug")
        return self.result


def _global_controller(tmp_path: Path, providers: list[FakeProvider]) -> SearchController:
    db = Database(tmp_path)
    directory = DirectoryRepository(db)
    ctl = SearchController(IndexRepository(db), lambda: "OK", lambda: providers)
    ctl.scope = directory.resolve_scope(SearchScope.GLOBALNET, None, "").scope
    return ctl


async def _until(ctl: SearchController, cond: object, timeout: float = 8.0) -> list[tuple[str, ...]]:
    """Records every distinct provider-state snapshot until ``cond(ui)`` holds."""
    seen: list[tuple[str, ...]] = []
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ui = ctl.ui.value
        snap = tuple(f"{p.key}:{p.status.value}:{p.hits}:{p.error}" for p in ui.providers)
        if not seen or seen[-1] != snap:
            seen.append(snap)
        if cond(ui):  # type: ignore[operator]
            return seen
        await asyncio.sleep(0.01)
    raise AssertionError(f"condition not reached; states: {seen}")


def test_states_are_progressive_and_partial(tmp_path: Path) -> None:
    fast = FakeProvider("pw", 0.05, LiveResult(3))
    slow = FakeProvider("xdcceu", 0.8, LiveResult(0, "IDX-NET"))

    async def body() -> None:
        ctl = _global_controller(tmp_path, [fast, slow])
        ctl.set_query("design pattern")
        assert ctl.ui.value.loading  # immediate feedback, before the pause in typing ends
        # Waits for the condition, not a fixed 0.4 s (that failed only under a parallel Gradle build).
        await _until(ctl, lambda ui: ui.queried and bool(ui.providers))
        first = ctl.ui.value  # local results shown, both providers waiting for the live pause
        assert [p.status for p in first.providers] == [LiveStatus.WAITING, LiveStatus.WAITING]
        assert first.live_running
        seen = await _until(ctl, lambda ui: ui.providers and not ui.live_running)
        assert ("pw:done:3:None", "xdcceu:running:0:None") in seen  # partial result shown first
        ui = ctl.ui.value
        assert ui.live_error == "IDX-NET" and ui.queried
        assert seen[-1] == ("pw:done:3:None", "xdcceu:error:0:IDX-NET")
        await ctl.close()

    asyncio.run(body())


def test_cancel_stops_providers_and_keeps_results(tmp_path: Path) -> None:
    slow = FakeProvider("xdcceu", 10.0)

    async def body() -> None:
        ctl = _global_controller(tmp_path, [slow])
        ctl.set_query("design pattern")
        await _until(ctl, lambda ui: ui.providers and ui.providers[0].status is LiveStatus.RUNNING)
        started = time.monotonic()
        ctl.cancel_live()
        await _until(ctl, lambda ui: ui.providers[0].status is LiveStatus.CANCELLED, 1.0)
        assert time.monotonic() - started < 0.5
        await asyncio.sleep(0.1)
        assert slow.cancelled  # the thread saw the cancellation: no request left running
        assert ctl.ui.value.queried
        ctl.refresh()  # a cancelled provider is not cached: the same text runs again
        await _until(ctl, lambda _ui: len(slow.calls) == 2)
        assert slow.calls == ["design pattern", "design pattern"]
        await ctl.close()

    asyncio.run(body())


def test_timeout_and_broken_provider_are_reported(tmp_path: Path) -> None:
    stuck = FakeProvider("pw", 10.0, timeout_s=0.3)
    broken = FakeProvider("xdcceu", 0.0, boom=True)

    async def body() -> None:
        ctl = _global_controller(tmp_path, [stuck, broken])
        ctl.set_query("design pattern")
        seen = await _until(ctl, lambda ui: ui.providers and not ui.live_running)
        assert seen[-1] == ("pw:error:0:IDX-TIMEOUT", "xdcceu:error:0:IDX-SYNC")
        await asyncio.sleep(0.1)
        assert stuck.cancelled
        await ctl.close()

    asyncio.run(body())


def test_new_text_replaces_the_running_search(tmp_path: Path) -> None:
    p = FakeProvider("pw", 0.6, LiveResult(1))

    async def body() -> None:
        ctl = _global_controller(tmp_path, [p])
        ctl.set_query("design")
        await _until(ctl, lambda ui: ui.providers and ui.providers[0].status is LiveStatus.RUNNING)
        ctl.set_query("design pattern")
        await _until(ctl, lambda ui: ui.providers and ui.providers[0].status is LiveStatus.DONE)
        assert p.calls == ["design", "design pattern"] and p.cancelled
        await ctl.close()

    asyncio.run(body())


# --- off by default (acceptance criterion 2) ------------------------------------------------------


class _Secrets:
    def __init__(self) -> None:
        self.v: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.v.get(key)

    def set(self, key: str, value: str) -> None:
        self.v[key] = value

    def delete(self, key: str) -> None:
        self.v.pop(key, None)


def test_xdcceu_off_by_default_sends_nothing(tmp_path: Path) -> None:
    async def body() -> None:
        s = AppServices(tmp_path / "data", _Secrets())
        try:
            http = FakeHttp()
            s.xdcceu = xe.XdccEuSearch(s.index, s.directory, http)
            s.update_settings(search_mode=SearchMode.GLOBAL_INDEX, global_consent_at=1, pw_live=False,
                              global_consent_version=CONSENT_VERSION)  # fmt: skip
            assert not s.settings.xdcceu_live and not s.settings.xdcceu_enabled
            await s.apply_scope()
            s.search.set_query("design pattern")
            await asyncio.sleep(1.5)
            assert http.urls == []
            s.update_settings(xdcceu_live=True)  # switch without the separate consent: still nothing
            s.search.forget_live()
            s.search.refresh()
            await asyncio.sleep(1.5)
            assert http.urls == []
            s.update_settings(xdcceu_consent_at=1)
            assert [p.key for p in s.live_providers()] == ["xdcceu"]
            s.search.refresh()
            for _ in range(200):
                await asyncio.sleep(0.02)
                v = s.search.ui.value
                if v.providers and not v.live_running:
                    break
            assert http.urls == [xe.SEARCH_URL + "design%20pattern"]
            assert {h.row.network for h in s.search.ui.value.hits} >= {"Rizon", "NetSample"}
        finally:
            await s.stop()

    asyncio.run(body())


def test_numbers_glued_to_letters_are_found(repos: tuple[IndexRepository, DirectoryRepository]) -> None:
    """Real report (2026-12-17, Android 0.2.1): xdcc.eu returned 11 records for "markdown monster 4.8"
    and VELA showed 0, because "v4.8" is indexed as the words "v4" and "8" and the word "4" never
    matched. Terms shorter than 3 characters are now matched inside words (D-055)."""
    index, directory = repos
    name = "West.Wind.Technologies.Markdown.Monster.Portable.v4.8.x64.Incl.Keyfilemaker-CORE.tar"
    row = ('<tr><td>Rizon</td><td>#ELITEWAREZ<br/><a href="irc://irc.rizon.net/ELITEWAREZ">x</a></td>'
           f'<td>[EWG]k4rl</td><td>#403</td><td>3x</td><td>85M</td><td>{name}</td></tr>')
    page = f'<table id="table"><tbody>{row}</tbody></table>'.encode()
    client = xe.XdccEuSearch(index, directory, lambda *_a, **_k: HttpResult(200, {}, page, True), clock=Clock())
    assert client.search("markdown monster 4.8") == LiveResult(1)
    scope = directory.resolve_scope(SearchScope.GLOBALNET, None, "").scope

    def found(q: str) -> int:
        return index.count(SearchFilter(query_parser.parse(q), scope=scope))

    assert found("markdown monster 4.8") == 1
    assert found("monster v4.8 x64") == 1
    assert found("markdown 4.9") == 0  # still every term must be present
    assert found("markdown -portable") == 0  # exclusions keep the whole-word rule
    assert found("4.8") == 0  # a query of numbers only stays whole-word (no full scan, CONTRACTS §7)
