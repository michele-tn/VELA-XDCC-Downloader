"""Private `.part` files and publication after verification (CONTRACTS §15, like `AndroidPartStorage`).

Partial files live in `%LOCALAPPDATA%\\VELA\\parts` (user folder,
not shared); when the transfer completes the size is verified and
only then is the file moved to the destination folder chosen by the
user (default `Download\\VELA` of the profile). If the name already exists a
suffix " (2)", " (3)"… is added: never overwrite a user file.
Disk or removable drive removed → recoverable `FS-NODEST` error, not a crash.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from vela.core_dcc.filenames import part_name
from vela.download.model import Published, PublishFailed, PublishResult


def default_destination() -> Path:
    return Path.home() / "Downloads" / "VELA"


class WindowsPartStorage:
    def __init__(self, parts_dir: Path, destination: Callable[[], Path]) -> None:
        self._dir = parts_dir
        self._destination = destination
        self._dir.mkdir(parents=True, exist_ok=True)

    def _part(self, download_id: int, file_name: str) -> Path:
        return self._dir / f"{download_id}-{part_name(file_name)}"

    def free_bytes(self) -> int | None:
        try:
            return shutil.disk_usage(self._dir).free
        except OSError:
            return None  # space cannot be determined: the check happens on write (FS-NOSPACE)

    def part_length(self, download_id: int, file_name: str) -> int:
        p = self._part(download_id, file_name)
        return p.stat().st_size if p.exists() else 0

    def open_part(self, download_id: int, file_name: str, offset: int) -> BinaryIO:
        """Sole writer of the `.part`: truncated to `offset` (CONTRACTS §2) and positioned at the end."""
        p = self._part(download_id, file_name)
        fh = p.open("r+b") if p.exists() else p.open("w+b")
        fh.truncate(offset)
        fh.seek(offset)
        return fh

    def delete_part(self, download_id: int, file_name: str) -> None:
        self._part(download_id, file_name).unlink(missing_ok=True)

    def destination_ready(self) -> bool:
        dest = self._destination()
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        return os.access(dest, os.W_OK)

    def publish(self, download_id: int, file_name: str, expected_size: int | None) -> PublishResult:
        src = self._part(download_id, file_name)
        if not src.exists():
            return PublishFailed("FS-WRITE", "part")
        size = src.stat().st_size
        if expected_size is not None and size != expected_size:
            return PublishFailed("DCC-MISMATCH", f"{size}/{expected_size}")
        dest_dir = self._destination()
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return PublishFailed("FS-NODEST", e.strerror or type(e).__name__)
        target = _free_name(dest_dir, file_name)
        try:
            # Same volume: atomic rename; different volumes: verified copy, then removal.
            try:
                src.replace(target)
            except OSError:
                shutil.copyfile(src, target)
                copied = target.stat().st_size
                if copied != size:
                    target.unlink(missing_ok=True)
                    return PublishFailed("FS-WRITE", f"copied {copied} of {size}")
                src.unlink()
        except FileNotFoundError as e:
            return PublishFailed("FS-NODEST", e.strerror or "destination")
        except OSError as e:
            return PublishFailed("FS-WRITE", e.strerror or type(e).__name__)
        return Published(str(target))


def _free_name(directory: Path, name: str) -> Path:
    candidate = directory / name
    if not candidate.exists():
        return candidate
    stem, suffix = os.path.splitext(name)
    n = 2
    while (directory / f"{stem} ({n}){suffix}").exists():
        n += 1
    return directory / f"{stem} ({n}){suffix}"
