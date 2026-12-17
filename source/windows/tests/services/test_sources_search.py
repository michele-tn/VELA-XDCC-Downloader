"""Source synchronization (loopback URL, file, announcements) and search with pagination."""

import asyncio
import http.server
import threading
from pathlib import Path

from vela.core_irc import parser
from vela.core_irc.client import TrafficEvent
from vela.core_irc.explainer import CommandExplainer, Direction
from vela.data.database import Database
from vela.data.index_repository import IndexRepository, Source, SourceKind
from vela.services import search as search_mod
from vela.services.search import SearchController
from vela.services.sources import SourceSync, SyncDone, SyncFailed

LIST = "\n".join(f"#{i} {i}x [1.{i}G] Series.Trial.S01E{i:02d}.1080p.mkv" for i in range(1, 251)) + "\n"


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = LIST.encode() if self.path == "/list.txt" else b"no packs here"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


def _source(kind: SourceKind, url: str = "", channel: str = "", bot: str = "Bot") -> Source:
    return Source(kind, 1, "Network", channel, bot, url, "trial", True, 1)


def _traffic(line: str) -> TrafficEvent:
    m = parser.parse(line)
    assert m is not None
    return TrafficEvent("1", 1, Direction.IN, m, CommandExplainer().explain(m, Direction.IN, "vela"), None)


def test_url_file_and_announce_sources_feed_the_index(tmp_path: Path) -> None:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    db = Database(tmp_path)
    index = IndexRepository(db)
    sync = SourceSync(index)

    async def body() -> None:
        url_id = index.add_source(_source(SourceKind.PACKLIST_URL, url=f"{base}/list.txt"))
        assert await sync.sync_url(url_id) == SyncDone(250, 0)
        bad_id = index.add_source(_source(SourceKind.PACKLIST_URL, url=f"{base}/vuota"))
        assert await sync.sync_url(bad_id) == SyncFailed("IDX-FORMAT")
        assert sync.syncing.value == frozenset()

        f = tmp_path / "list.txt"
        f.write_text("#1 2x [700M] Film.Imported.avi\n", encoding="utf-8")
        file_id = index.add_source(_source(SourceKind.FILE_IMPORT, bot="Other"))
        assert await sync.import_file(file_id, f) == SyncDone(1, 0)
        assert await sync.import_file(file_id, tmp_path / "missing.txt") == SyncFailed("IDX-FILE")

        ann_id = index.add_source(_source(SourceKind.CHANNEL_ANNOUNCE, channel="#announcements", bot=""))
        sync.set_sources(index.all_sources())
        sync.on_traffic(1, _traffic(":Announcer!a@h PRIVMSG #announcements :#7 1x [2.0G] Documentary.mkv"))
        sync.on_traffic(1, _traffic(":Announcer!a@h PRIVMSG #other :#8 1x [2.0G] Ignored.mkv"))
        await sync.flush()
        assert index.source(ann_id) is not None

        ctl = SearchController(index)
        ctl.set_query("trial")
        ui = await asyncio.wait_for(ctl.ui.wait_for(lambda u: u.queried and not u.loading), 5)
        assert ui.total == 250
        assert len(ui.hits) == search_mod.PAGE
        await ctl.load_more()
        assert len(ctl.ui.value.hits) == 200
        ctl.set_query("documentary")
        ui = await asyncio.wait_for(ctl.ui.wait_for(lambda u: u.queried and u.total == 1), 5)
        assert ui.hits[0].row.bot == "Announcer"
        assert await ctl.preview_count(ctl.filter) == 1
        ctl.set_query("")
        await asyncio.wait_for(ctl.ui.wait_for(lambda u: not u.queried), 5)

    try:
        asyncio.run(asyncio.wait_for(body(), 30))
    finally:
        srv.shutdown()
        db.close()
