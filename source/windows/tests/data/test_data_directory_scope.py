"""Channel list and global search scopes (M6_DESIGN §1, §4; CONTRACTS §12, §14)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from vela.data.database import Database
from vela.data.directory import DirectoryRepository, FeedNetwork, Origin, SearchScope
from vela.data.index_repository import (
    LOCAL_SCOPE,
    GlobalRow,
    IndexRepository,
    PackScope,
    SearchFilter,
    Source,
    SourceKind,
)
from vela.data.search import query_parser
from vela.data.search.announce_parser import ParsedPack

T = 1_765_800_000_000


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[tuple[Database, IndexRepository, DirectoryRepository]]:
    db = Database(tmp_path)
    try:
        yield db, IndexRepository(db, lambda: T), DirectoryRepository(db, lambda: T)
    finally:
        db.close()


def _flt(scope: PackScope, q: str = "doc") -> SearchFilter:
    return SearchFilter(query_parser.parse(q), scope=scope)


def _seed(index: IndexRepository, directory: DirectoryRepository) -> tuple[int, int, int]:
    """Profile 1 on irc.example.net (local pack) + feed with ExampleNet (same host) and OtherNet."""
    directory.sync_profiles([(1, "Mine", "IRC.example.net", 6697, True, ("#files",))])
    local = index.add_source(Source(SourceKind.FILE_IMPORT, 1, "Mine", "#files", "BotL", "", "f", True, T))
    index.ingest(local, [ParsedPack(1, "Local.Doc.mkv", 10, None)], "BotL")
    ids = directory.apply_feed(
        [FeedNetwork("ExampleNet", "irc.example.net", 6697, True, (("#files", False), ("#music", False))),
         FeedNetwork("OtherNet", "irc.other.example", 6667, False, (("#dl", False),))],
        full=True,
    )  # fmt: skip
    g = index.add_source(Source(SourceKind.GLOBAL_ENDPOINT, 0, "x", "", "", "https://i.example/m", "g", True, T))
    a, o = ids["examplenet"], ids["othernet"]
    rows = [
        GlobalRow(-a, "ExampleNet", "#files", "BotA", 1, "Global.Doc.A.mkv", 1, None, None),
        GlobalRow(-a, "ExampleNet", "#music", "BotM", 1, "Global.Doc.M.flac", 1, None, None),
        GlobalRow(-o, "OtherNet", "#dl", "BotO", 1, "Global.Doc.O.mp4", 1, None, None),
    ]
    index.apply_global(g, rows, [], full=True)
    return a, o, g


def test_same_host_is_one_network_and_user_origin_wins(
    repos: tuple[Database, IndexRepository, DirectoryRepository],
) -> None:
    _db, index, directory = repos
    a, _o, _g = _seed(index, directory)
    nets = directory.networks()
    assert len(nets) == 2
    mine = next(n for n in nets if n.id == a)
    assert mine.origin is Origin.USER
    assert mine.profile_id == 1
    assert mine.pack_profile_ids == frozenset({1, -a})


def test_local_mode_sees_only_own_sources(repos: tuple[Database, IndexRepository, DirectoryRepository]) -> None:
    _db, index, directory = repos
    _seed(index, directory)
    assert index.count(_flt(LOCAL_SCOPE)) == 1


def test_scopes_filter_by_network_channel_and_exclusions(
    repos: tuple[Database, IndexRepository, DirectoryRepository],
) -> None:
    _db, index, directory = repos
    a, o, _g = _seed(index, directory)
    net = directory.resolve_scope(SearchScope.GLOBALNET, None, "")
    assert net.valid
    assert (net.channels, net.networks) == (3, 2)
    assert index.count(_flt(net.scope)) == 4
    one = directory.resolve_scope(SearchScope.GLOBAL_CHANNELS, a, "")
    assert index.count(_flt(one.scope)) == 3  # local + 2 global ones of the same network
    chan = directory.resolve_scope(SearchScope.SINGLE_CHANNEL, a, "#FILES")
    assert index.count(_flt(chan.scope)) == 2
    assert not directory.resolve_scope(SearchScope.SINGLE_CHANNEL, a, "").valid
    assert not directory.resolve_scope(SearchScope.GLOBAL_CHANNELS, None, "").valid
    music = next(c for c in directory.channels(a) if c.name == "#music")
    directory.set_channel_flags(music.id, excluded=True)
    assert index.count(_flt(directory.resolve_scope(SearchScope.GLOBALNET, None, "").scope)) == 3
    directory.set_network_excluded(o, True)
    sel = directory.resolve_scope(SearchScope.GLOBALNET, None, "")
    assert (sel.channels, sel.networks) == (1, 1)
    assert index.count(_flt(sel.scope)) == 2


def test_full_feed_marks_missing_channels_removed_but_keeps_favorites(
    repos: tuple[Database, IndexRepository, DirectoryRepository],
) -> None:
    _db, index, directory = repos
    a, _o, _g = _seed(index, directory)
    music = next(c for c in directory.channels(a) if c.name == "#music")
    directory.set_channel_flags(music.id, favorite=True)
    directory.apply_feed([FeedNetwork("ExampleNet", "irc.example.net", 6697, True, (("#files", False),))], full=True)
    chans = {c.name: c for c in directory.channels(a)}
    assert chans["#music"].removed_at is not None
    assert chans["#music"].favorite
    assert chans["#files"].removed_at is None  # channel also of the profile (USER origin): never removed by the feed
    directory.delete_feed_entries()
    assert "#music" in {c.name for c in directory.channels(a)}  # favorite kept


def test_list_results_and_profile_unlink(repos: tuple[Database, IndexRepository, DirectoryRepository]) -> None:
    _db, index, directory = repos
    a, _o, _g = _seed(index, directory)
    directory.apply_list(a, [("#new", 12, "topic"), ("#files", 40, "t")], complete=True)
    net = directory.network(a)
    assert net is not None
    assert net.last_list_at == T
    users = {c.name: c.users for c in directory.channels(a)}
    assert users["#new"] == 12
    assert users["#files"] == 40
    assert [c.name for c in directory.channels(a, "NEW")] == ["#new"]
    directory.sync_profiles([])
    net = directory.network(a)
    assert net is not None
    assert net.profile_id is None


def test_delta_deletes_only_own_source_rows(repos: tuple[Database, IndexRepository, DirectoryRepository]) -> None:
    db, index, directory = repos
    a, _o, g = _seed(index, directory)
    index.apply_global(g, [], [(-a, "#music", "botm", 1)], full=False)
    assert db.connection().execute("SELECT COUNT(*) FROM packs WHERE source_id = ?", (g,)).fetchone()[0] == 2
    src = index.source(g)
    assert src is not None
    assert src.pack_count == 2
