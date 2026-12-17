"""Private `.part` files, verified publication and download persistence (CONTRACTS §2, §9, §15)."""

import asyncio
from dataclasses import replace
from pathlib import Path

from vela.core_dcc.state_machine import DownloadState
from vela.download.model import DownloadRecord, DownloadRequest, Published, PublishFailed, TransitionLog
from vela.download.part_storage import WindowsPartStorage
from vela.download.sqlite_store import SqliteDownloadStore


def _storage(tmp_path: Path) -> WindowsPartStorage:
    return WindowsPartStorage(tmp_path / "parts", lambda: tmp_path / "dest")


def test_open_part_truncates_to_offset_and_appends(tmp_path: Path) -> None:
    s = _storage(tmp_path)
    with s.open_part(1, "a.bin", 0) as f:
        f.write(b"0123456789")
    with s.open_part(1, "a.bin", 4) as f:
        f.write(b"XY")
    assert s.part_length(1, "a.bin") == 6
    assert len(list((tmp_path / "parts").glob("1-*"))) == 1


def test_publish_verifies_size_and_never_overwrites(tmp_path: Path) -> None:
    s = _storage(tmp_path)
    with s.open_part(1, "film.mkv", 0) as f:
        f.write(b"x" * 10)
    assert s.publish(1, "film.mkv", 11) == PublishFailed("DCC-MISMATCH", "10/11")
    first = s.publish(1, "film.mkv", 10)
    assert isinstance(first, Published)
    assert Path(first.ref).read_bytes() == b"x" * 10
    assert s.part_length(1, "film.mkv") == 0
    with s.open_part(2, "film.mkv", 0) as f:
        f.write(b"y" * 3)
    second = s.publish(2, "film.mkv", 3)
    assert isinstance(second, Published)
    assert Path(second.ref).name == "film (2).mkv"
    assert Path(first.ref).read_bytes() == b"x" * 10


def test_missing_part_is_reported(tmp_path: Path) -> None:
    assert _storage(tmp_path).publish(9, "none.bin", None) == PublishFailed("FS-WRITE", "part")


def _record(state: DownloadState = DownloadState.QUEUED_LOCAL) -> DownloadRecord:
    req = DownloadRequest("1", "Rete", "#canale", "Bot", 7, "file.bin", 5_000_000_000)
    return DownloadRecord(0, req, state, "file.bin", 5_000_000_000, 4_294_967_296, None, None, None, 0, 1, 1)


def test_store_roundtrip_with_offsets_beyond_32_bit(tmp_path: Path) -> None:
    async def run() -> None:
        store = SqliteDownloadStore(tmp_path / "downloads.sqlite3")
        rid = await store.create(_record())
        loaded = (await store.load_all())[0]
        assert loaded.id == rid
        assert loaded.offset == 4_294_967_296
        await store.update(replace(loaded, state=DownloadState.PAUSED_USER, error_code="DCC-CLOSED"))
        again = (await store.load_all())[0]
        assert again.state is DownloadState.PAUSED_USER
        assert again.error_code == "DCC-CLOSED"
        q, c = DownloadState.QUEUED_LOCAL, DownloadState.CONNECTING
        await store.log(TransitionLog(rid, q, "SLOT_AVAILABLE", c, 5, None))
        await store.log(TransitionLog(rid, DownloadState.CONNECTING, "X", None, 6, "ignored"))
        log = store.log_for(rid)
        assert [e.event for e in log] == ["X", "SLOT_AVAILABLE"]
        assert log[0].to_state is None
        await store.delete(rid)
        assert await store.load_all() == []
        assert store.log_for(rid) == []
        store.close()
        reopened = SqliteDownloadStore(tmp_path / "downloads.sqlite3")
        assert reopened.schema_version() == 1
        reopened.close()

    asyncio.run(run())
