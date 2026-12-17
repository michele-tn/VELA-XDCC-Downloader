"""Local pack index: port of `IndexRepositoryTest.kt` plus FTS5/fallback-specific checks."""

import logging
import sqlite3
import statistics
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from vela.data.database import Database, FtsMode, detect_fts_mode, fts_mode_available
from vela.data.index_repository import (
    DAY_MS,
    IndexRepository,
    SearchFilter,
    SizeRange,
    SortOrder,
    Source,
    SourceKind,
    group,
)
from vela.data.search import query_parser
from vela.data.search.announce_parser import ParsedPack
from vela.data.search.file_classifier import FileType, Quality

_log = logging.getLogger(__name__)
MODES = [m for m in (FtsMode.FTS5, FtsMode.FTS4, FtsMode.LIKE) if fts_mode_available(m)]


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000_000_000

    def __call__(self) -> int:
        return self.t


@pytest.fixture(params=MODES, ids=[m.value for m in MODES])
def env(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[tuple[IndexRepository, Clock, Database]]:
    db = Database(tmp_path, fts_mode=request.param)
    clock = Clock()
    yield IndexRepository(db, clock), clock, db
    db.close()


def add_source(repo: IndexRepository, clock: Clock, channel: str = "#bots", bot: str = "Bot") -> int:
    return repo.add_source(
        Source(SourceKind.PACKLIST_URL, 1, "net", channel, bot, "https://example.invalid/p.txt", "p", True, clock.t)
    )


def q(text: str, f: Callable[[SearchFilter], SearchFilter] = lambda x: x) -> SearchFilter:
    return f(SearchFilter(query_parser.parse(text)))


def check_fts(db: Database) -> None:
    """Check the FTS index against the `packs` table (raises DatabaseError if they do not match).

    FTS5 compares with the external content table only with ``rank = 1``
    (verified: without it, a pack missing from the index is not detected).
    """
    if db.fts_mode is FtsMode.FTS5:
        db.connection().execute("INSERT INTO packs_fts(packs_fts, rank) VALUES ('integrity-check', 1)")
    elif db.fts_mode is FtsMode.FTS4:
        db.connection().execute("INSERT INTO packs_fts(packs_fts) VALUES ('integrity-check')")


def numbers(repo: IndexRepository, flt: SearchFilter, limit: int = 50, offset: int = 0) -> list[int]:
    return [h.row.pack_number for h in repo.search(flt, limit, offset)]


def test_runtime_fts5_detection() -> None:
    # CPython's SQLite on Windows is compiled with FTS5: if it were missing, the test says so.
    assert detect_fts_mode() is FtsMode.FTS5


def test_upsert_is_idempotent_and_updates_last_seen(env: tuple[IndexRepository, Clock, Database]) -> None:
    repo, clock, db = env
    s = add_source(repo, clock)
    items = [ParsedPack(1, "Example.Show.S01E01.720p.ITA.mkv", 700 << 20, 3), ParsedPack(2, "Other.flac", 30 << 20, 0)]
    assert repo.ingest(s, items, "Bot") == 2
    clock.t += 5_000
    assert repo.ingest(s, items, "bot") == 2  # same bot, different case: same key
    hits = repo.search(q("example"), 50, 0)
    assert len(hits) == 1
    assert hits[0].row.last_seen_at == clock.t
    assert hits[0].row.first_seen_at == clock.t - 5_000
    assert hits[0].row.languages == {"IT"}
    assert hits[0].row.quality is Quality.HD720
    src = repo.source(s)
    assert src is not None and src.pack_count == 2
    assert repo.count(q("example")) == 1
    assert repo.total_packs() == 2
    check_fts(db)


def test_integrity_check_detects_unsynced_index(env: tuple[IndexRepository, Clock, Database]) -> None:
    repo, clock, db = env
    if db.fts_mode is FtsMode.LIKE:
        pytest.skip("no full-text index in the LIKE fallback")
    s = add_source(repo, clock)
    repo.ingest(s, [ParsedPack(1, "a.mkv", 1, None)], "Bot")
    db.connection().execute(
        "INSERT INTO packs (source_id, profile_id, network, channel, bot, bot_key, pack_number, name, norm_name, "
        "type, languages, first_seen_at, last_seen_at) VALUES (?, 1, 'n', '#bots', 'X', 'x', 9, 'raw', 'raw', "
        "'OTHER', '', 1, 1)",
        (s,),
    )
    with pytest.raises(sqlite3.DatabaseError):
        check_fts(db)


def test_upsert_keeps_known_size_when_new_is_unknown(env: tuple[IndexRepository, Clock, Database]) -> None:
    repo, clock, _ = env
    s = add_source(repo, clock)
    repo.ingest(s, [ParsedPack(1, "zzold.mkv", 100, 4)], "Bot")
    repo.ingest(s, [ParsedPack(1, "renamed.mkv", None, None)], "Bot")
    assert repo.count(q("zzold")) == 0
    hit = repo.search(q("renamed"), 10, 0)[0]
    assert (hit.row.size_bytes, hit.row.gets) == (100, 4)


def test_search_filters_exclusions_sort_and_staleness(env: tuple[IndexRepository, Clock, Database]) -> None:
    repo, clock, _ = env
    s = add_source(repo, clock)
    repo.ingest(
        s,
        [
            ParsedPack(1, "Some.Movie.2019.1080p.ITA.mkv", 2 << 30, None),
            ParsedPack(2, "Some.Movie.2019.720p.ENG.mkv", 900 << 20, None),
            ParsedPack(3, "Some.Movie.Soundtrack.flac", 300 << 20, None),
            ParsedPack(4, "Some.Movie.CAM.mkv", 700 << 20, None),
            ParsedPack(5, "Another.Some.Movie.mkv", None, None),
        ],
        "Bot",
    )
    assert repo.count(q("some movie")) == 5
    assert repo.count(q("some movie -cam")) == 4
    video = q("movie", lambda f: replace(f, types=frozenset({FileType.VIDEO}), sort=SortOrder.RECENT))
    assert sorted(numbers(repo, video)) == [1, 2, 4, 5]
    assert numbers(repo, q("movie", lambda f: replace(f, qualities=frozenset({Quality.HD1080})))) == [1]
    assert numbers(repo, q("movie", lambda f: replace(f, sizes=frozenset({SizeRange.FROM_1G_TO_5G})))) == [1]
    assert numbers(repo, q("movie", lambda f: replace(f, languages=frozenset({"EN"})))) == [2]
    by_size = q("movie", lambda f: replace(f, sort=SortOrder.SIZE_DESC))
    assert numbers(repo, by_size) == [1, 2, 4, 3, 5]
    assert numbers(repo, by_size, 2, 0) == [1, 2]
    assert numbers(repo, by_size, 2, 2) == [4, 3]
    assert numbers(repo, q("movie", lambda f: replace(f, sort=SortOrder.SIZE_ASC))) == [3, 4, 2, 1, 5]
    assert repo.count(q("soundt*")) == 1
    assert repo.count(q('"movie soundtrack"')) == 1
    assert q("movie", lambda f: replace(f, types=frozenset({FileType.VIDEO}))).active_count == 1
    # Relevance: the name starting with the first term comes first when freshness is equal.
    first = repo.search(q("another movie"), 50, 0)[0]
    assert first.row.pack_number == 5 and first.name_starts_with_query
    assert all(h.fresh and not h.stale for h in repo.search(q("movie"), 50, 0))
    clock.t += 8 * DAY_MS
    assert all(h.stale and not h.fresh for h in repo.search(q("movie"), 50, 0))
    assert repo.prune_older_than(30) == 0
    assert repo.prune_older_than(7) == 5


def test_phrase_requires_adjacent_words_with_fts(env: tuple[IndexRepository, Clock, Database]) -> None:
    repo, clock, _ = env
    s = add_source(repo, clock)
    repo.ingest(s, [ParsedPack(1, "Soundtrack.Of.The.Movie.flac", 1, None)], "Bot")
    assert repo.count(q('"movie soundtrack"')) == 0
    assert repo.count(q("movie soundtrack")) == 1


def test_fts_syntax_from_user_is_neutralised(env: tuple[IndexRepository, Clock, Database]) -> None:
    repo, clock, _ = env
    s = add_source(repo, clock)
    repo.ingest(s, [ParsedPack(1, "a b.mkv", 1, None)], "Bot")
    hostile = ['"', 'a" OR "b', "NEAR(a b)", "a*b*", "-", "'; DROP TABLE packs; --", "a AND", "^a", "a:b"]
    hostile += ["name:a", "{a}", "a + b", "(a"]
    for raw in hostile:
        repo.count(q(raw))  # must not raise SQLite exceptions
        repo.search(q(raw), 10, 0)
    assert repo.count(q("a")) == 1
    assert repo.total_packs() == 1


def test_failed_ingest_leaves_previous_index_intact(env: tuple[IndexRepository, Clock, Database]) -> None:
    repo, clock, _ = env
    s = add_source(repo, clock)
    repo.ingest(s, [ParsedPack(1, "old.mkv", 1, None)], "Bot")
    before = repo.source(s)
    clock.t += 1000

    def bad() -> Iterator[ParsedPack]:
        for i in range(2):
            yield ParsedPack(10 + i, f"new{i}.mkv", 1, None)
        raise OSError("source interrupted")

    with pytest.raises(OSError, match="source interrupted"):
        repo.ingest(s, bad(), "Bot")
    repo.mark_failure(s, "IDX-SYNC")
    assert repo.count(q("new0")) == 0
    assert repo.count(q("old")) == 1
    after = repo.source(s)
    assert before is not None and after is not None
    assert after.last_success_at == before.last_success_at
    assert after.last_error == "IDX-SYNC"
    assert after.last_attempt_at == clock.t


def test_packs_without_bot_are_skipped_and_declared_bot_wins(env: tuple[IndexRepository, Clock, Database]) -> None:
    repo, clock, _ = env
    s = add_source(repo, clock, bot="")
    n = repo.ingest(s, [ParsedPack(1, "x.mkv", 1, None), ParsedPack(2, "y.mkv", 1, None, bot="Decl")], None)
    assert n == 1
    assert [h.row.bot for h in repo.search(q("y"), 10, 0)] == ["Decl"]


def test_groups_same_file_across_sources(env: tuple[IndexRepository, Clock, Database]) -> None:
    repo, clock, _ = env
    a = add_source(repo, clock, bot="A")
    b = add_source(repo, clock, channel="#other", bot="B")
    repo.ingest(a, [ParsedPack(1, "Same.File.mkv", 100, None), ParsedPack(2, "Nosize.mkv", None, None)], "A")
    clock.t += 10
    repo.ingest(b, [ParsedPack(7, "same_file.mkv", 100, None), ParsedPack(8, "Nosize.mkv", None, None)], "B")
    groups = group(repo.search(q("mkv"), 50, 0))
    assert len(groups) == 3
    same = [g for g in groups if len(g) == 2]
    assert len(same) == 1
    assert same[0][0].row.bot == "B"  # recommended: freshest data


def test_delete_source_removes_its_packs_and_keeps_fts_consistent(
    env: tuple[IndexRepository, Clock, Database],
) -> None:
    repo, clock, db = env
    a = add_source(repo, clock, bot="A")
    b = add_source(repo, clock, channel="#b", bot="B")
    repo.ingest(a, [ParsedPack(1, "keep.mkv", 1, None)], "A")
    repo.ingest(b, [ParsedPack(1, "gone.mkv", 1, None)], "B")
    repo.ingest(b, [ParsedPack(1, "gone.again.mkv", 1, None)], "B")  # rename: updates the index
    repo.delete_source(b)
    assert repo.count(q("gone")) == 0
    assert repo.count(q("keep")) == 1
    assert [s.id for s in repo.all_sources()] == [a]
    check_fts(db)


def test_search_on_large_index_is_measured(tmp_path: Path) -> None:
    """Real measurement on 200 000 packs with the engine detected at runtime (CONTRACTS §7: < 300 ms)."""
    db = Database(tmp_path)
    clock = Clock()
    repo = IndexRepository(db, clock)
    try:
        s = add_source(repo, clock)
        words = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "theta", "kappa", "lambda", "omicron"]
        total = 200_000
        items = (
            ParsedPack(
                i,
                f"{words[i % 10]}.{words[(i // 10) % 10]}.{i}.{'1080p' if i % 3 == 0 else '720p'}.mkv",
                ((i % 5000) + 1) << 20,
                None,
            )
            for i in range(1, total + 1)
        )
        t0 = time.perf_counter()
        repo.ingest(s, items, "Bot")
        ingest_ms = (time.perf_counter() - t0) * 1000
        times: list[float] = []
        flt = q("alpha gamma 1080p")
        for _ in range(5):
            t = time.perf_counter()
            hits = repo.search(flt, 100, 0)
            n = repo.count(flt)
            assert hits and n > 0
            times.append((time.perf_counter() - t) * 1000)
        prefix_t = time.perf_counter()
        assert repo.count(q("omic* -beta")) > 0
        prefix_ms = (time.perf_counter() - prefix_t) * 1000
        report = (
            f"INDEX-BENCH engine={db.fts_mode.value} records={total} ingest={ingest_ms:.0f}ms "
            f"query+count(ms)={[round(x, 1) for x in times]} prefix+exclude={prefix_ms:.1f}ms"
        )
        _log.warning(report)
        assert repo.total_packs() == total
        assert statistics.median(times) < 300, report
    finally:
        db.close()


def test_mass_rename_and_duplicates_keep_fts_consistent(env: tuple[IndexRepository, Clock, Database]) -> None:
    """The bot reorders its packs: many names change on the same key, even several times in the same block."""
    repo, clock, db = env
    s = add_source(repo, clock)
    repo.ingest(s, [ParsedPack(i, f"first.{i}.mkv", 1, None) for i in range(1, 1201)], "Bot")
    clock.t += 1
    items = [ParsedPack(i, f"second.{i}.mkv", 1, None) for i in range(1, 1201)]
    items += [ParsedPack(5, "third.mkv", 1, None), ParsedPack(6, "first.6.mkv", 1, None)]
    assert repo.ingest(s, items, "Bot") == 1202
    assert repo.count(q("first")) == 1  # only pack 6, back to the original name
    assert repo.count(q("second")) == 1198
    assert repo.count(q("third")) == 1
    assert repo.total_packs() == 1200
    check_fts(db)
