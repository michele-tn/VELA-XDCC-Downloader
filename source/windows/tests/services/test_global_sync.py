"""Shared scenarios for global index synchronization against a local fake HTTP server.

Fixture: ``fixtures/global_sync.json`` (M6_DESIGN §3, CONTRACTS §11). No real
service: ``http.server`` on 127.0.0.1, random port.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from conftest import FIXTURES
from vela.data.database import Database
from vela.data.directory import DirectoryRepository
from vela.data.global_index import parse_data
from vela.data.global_store import GlobalStore, SyncState
from vela.data.index_repository import IndexRepository
from vela.services.global_sync import GlobalSync, UrllibHttp

DOC = json.loads((FIXTURES / "global_sync.json").read_text(encoding="utf-8"))
DATASETS: dict[str, Any] = DOC["datasets"]
CASES: list[dict[str, Any]] = DOC["cases"]
NOW = 1_765_800_000_000


def _gz(name: str) -> bytes:
    return gzip.compress(json.dumps(DATASETS[name]).encode(), mtime=0)


class FakeIndexServer:
    """Serve the case's manifest and datasets; responses are consumed in the fixture's order."""

    def __init__(self, case_input: dict[str, Any]) -> None:
        self.case = case_input
        self.responses = list(case_input["responses"])
        self.requests: list[str] = []
        self.errors: list[str] = []
        self.sent_partial = 0
        m = case_input["manifest"]
        self.bodies: dict[str, bytes] = {}
        for kind in ("full", "delta"):
            name = m.get(kind)
            if name is None:
                continue
            corrupt = any(r["expect"] == kind and r.get("body") == "corrupt" for r in self.responses)
            self.bodies[kind] = b"not json" if corrupt else _gz(name)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def manifest_bytes(self, sha_override: str | None) -> bytes:
        m = self.case["manifest"]

        def part(kind: str) -> dict[str, Any] | None:
            name = m.get(kind)
            if name is None:
                return None
            body = self.bodies[kind]
            ds = DATASETS[name]
            p: dict[str, Any] = {
                "url": f"data/{name}.json.gz",
                "sha256": "0" * 64 if sha_override == "wrong" else hashlib.sha256(body).hexdigest(),
                "size": len(body),
            }
            if kind == "full":
                p["packs"] = m.get("full_packs", len(ds["packs"]))
            else:
                p["base_version"] = ds["base_version"]
                p["upserts"] = len(ds["packs"])
                p["deletes"] = len(ds.get("deletes", []))
            return p

        doc = {
            "format": "vela-global-index-manifest",
            "schema": m["schema"],
            "publisher": "Example Index",
            "homepage": "https://index.example.org/",
            "generated_at": "2026-12-15T10:00:00Z",
            "version": m["version"],
            "full": part("full"),
            "delta": part("delta"),
        }
        return json.dumps(doc).encode()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                kind = "manifest" if self.path.endswith("manifest.json") else (
                    "delta" if "delta" in self.path else "full"
                )
                outer.requests.append(kind)
                if not outer.responses:
                    outer.errors.append(f"richiesta non prevista: {kind}")
                    self.send_error(500)
                    return
                r = outer.responses.pop(0)
                if r["expect"] != kind:
                    outer.errors.append(f"attesa {r['expect']}, ricevuta {kind}")
                for h, v in r.get("require_headers", {}).items():
                    want = v.replace("{offset}", str(outer.sent_partial))
                    if self.headers.get(h) != want:
                        outer.errors.append(f"{h}: atteso {want!r}, ricevuto {self.headers.get(h)!r}")
                status = int(r["status"])
                body = outer.manifest_bytes(r.get("manifest_sha256")) if kind == "manifest" else outer.bodies[kind]
                if status == 206:
                    body = body[outer.sent_partial:]
                if status not in (200, 206):
                    body = b""
                self.send_response(status)
                for h, v in r.get("headers", {}).items():
                    self.send_header(h, v)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                frac = r.get("truncate_after_fraction")
                if frac is not None:
                    cut = int(len(body) * frac)
                    outer.sent_partial = cut
                    self.wfile.write(body[:cut])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                self.wfile.write(body)

        return Handler

    def __enter__(self) -> FakeIndexServer:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def env(tmp_path: Path) -> Iterator[tuple[Database, IndexRepository, DirectoryRepository, GlobalStore, GlobalSync]]:
    db = Database(tmp_path / "db")
    index = IndexRepository(db, lambda: NOW)
    directory = DirectoryRepository(db, lambda: NOW)
    store = GlobalStore(db)
    http = UrllibHttp(lambda: True)
    sync = GlobalSync(
        db, index, directory, store, tmp_path / "global",
        interval_min=lambda: 60, budget_mb=lambda: 0, http=http.get, now=lambda: NOW, rand=lambda: 0.5,
    )  # fmt: skip
    try:
        yield db, index, directory, store, sync
    finally:
        db.close()


def _key_exists(db: Database, key: dict[str, Any]) -> bool:
    row = db.connection().execute(
        "SELECT COUNT(*) FROM packs p JOIN directory_networks n ON p.profile_id = -n.id "
        "WHERE lower(n.name) = lower(?) AND p.channel = ? AND p.bot_key = lower(?) AND p.pack_number = ?",
        (key["network"], key["channel"], key["bot"], key["pack"]),
    ).fetchone()
    return int(row[0]) > 0


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_global_sync_fixture(case: dict[str, Any], env: Any) -> None:
    db, index, directory, store, sync = env
    inp, exp = case["input"], case["expected"]
    with FakeIndexServer(inp) as srv:
        sid = sync.add_endpoint(f"{srv.base}/manifest.json")
        if inp.get("installed"):
            data = parse_data(DATASETS[inp["installed"]])
            sync._apply(sid, data, full=True, version=data.version, extra={"etag": inp.get("installed_etag")})
        report = sync.sync_blocking(sid)
        assert srv.errors == []
        assert srv.requests == exp["requests"]
        assert srv.responses == []
    st = store.get(sid)
    assert st is not None
    assert report.state.value == exp["state"]
    assert report.error == exp["error"]
    assert st.state.value == exp["state"]
    assert st.installed_version == exp["installed_version"]
    src = index.source(sid)
    assert src is not None
    count = db.connection().execute("SELECT COUNT(*) FROM packs WHERE source_id = ?", (sid,)).fetchone()[0]
    assert count == exp["packs"]
    for key in exp.get("has_pack", []):
        assert _key_exists(db, key)
    for key in exp.get("lacks_pack", []):
        assert not _key_exists(db, key)
    if "networks" in exp:
        assert len(directory.networks()) == exp["networks"]
    if "min_next_check_s" in exp:
        assert st.next_check_at is not None
        assert st.next_check_at - NOW >= exp["min_next_check_s"] * 1000
    if exp["error"] is not None and exp["installed_version"] is not None:
        assert src.last_error == exp["error"]


def test_busy_source_is_a_declared_noop(env: Any) -> None:
    _db, _index, _dir, _store, sync = env
    sid = sync.add_endpoint("http://127.0.0.1:9/manifest.json")
    sync._active.add(sid)
    report = sync.sync_blocking(sid)
    assert report.busy


def test_budget_postpones_full_download(env: Any) -> None:
    db, index, directory, store, _ = env
    case = next(c for c in CASES if c["id"] == "first_sync_full")
    inp = {**case["input"], "responses": [case["input"]["responses"][0]]}
    with FakeIndexServer(inp) as srv:
        sync = GlobalSync(
            db, index, directory, store, Path(db.path.parent) / "g",
            interval_min=lambda: 60, budget_mb=lambda: 1, http=UrllibHttp(lambda: True).get, now=lambda: NOW,
        )  # fmt: skip
        sid = sync.add_endpoint(f"{srv.base}/manifest.json")
        store.update(sid, bytes_month=1024 * 1024, month_key="2025-12")
        report = sync.sync_blocking(sid)
        assert srv.requests == ["manifest"]
    assert report.error == "IDX-BUDGET"
    assert report.state is SyncState.ERROR_RETRYABLE


def test_local_hosts_blocked_unless_allowed(env: Any) -> None:
    db, index, directory, store, _ = env
    sync = GlobalSync(
        db, index, directory, store, Path(db.path.parent) / "g",
        interval_min=lambda: 60, budget_mb=lambda: 0, http=UrllibHttp(lambda: False).get, now=lambda: NOW,
    )  # fmt: skip
    sid = sync.add_endpoint("http://127.0.0.1:9/manifest.json")
    report = sync.sync_blocking(sid)
    assert report.state is SyncState.ERROR_RETRYABLE
    assert report.error == "IDX-SYNC"


def test_import_snapshot_file(env: Any, tmp_path: Path) -> None:
    db, _index, directory, _store, sync = env
    f = tmp_path / "snap.json.gz"
    f.write_bytes(_gz("v3_full"))
    sid, report = sync.import_file(f)
    assert report.state is SyncState.IDLE
    assert db.connection().execute("SELECT COUNT(*) FROM packs WHERE source_id = ?", (sid,)).fetchone()[0] == 4
    assert len(directory.networks()) == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert sync.import_file(bad)[1].error == "IDX-FORMAT"
    sync.delete_all()
    assert db.connection().execute("SELECT COUNT(*) FROM packs").fetchone()[0] == 0
