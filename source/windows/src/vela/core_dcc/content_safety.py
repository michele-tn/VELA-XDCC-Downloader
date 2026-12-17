"""Safety of downloaded content (port of `ContentSafety.kt`).

VELA never runs a file; before "Open" it warns about executables,
scripts, packages and macro-enabled documents, highlighting the real extension and
deceptive double extensions (`movie.mkv.exe`).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from vela.core_dcc import filenames

#: Extensions that can run code when opened (conservative, declared list).
RISKY_EXTENSIONS: frozenset[str] = frozenset(
    {
        "exe", "msi", "msp", "com", "scr", "pif", "cpl", "bat", "cmd", "ps1", "psm1", "vbs", "vbe", "js", "jse",
        "wsf", "wsh", "hta", "lnk", "reg", "jar", "apk", "apks", "xapk", "aab", "sh", "run", "bin", "app", "dmg", "pkg",
        "docm", "dotm", "xlsm", "xltm", "xlam", "pptm", "potm", "ppsm",
    }
)  # fmt: skip

#: "Harmless" extensions used to disguise executables (second-to-last extension).
_DECOY: frozenset[str] = frozenset(
    {
        "mkv", "mp4", "avi", "mov", "wmv", "mp3", "flac", "m4a", "ogg", "wav", "jpg", "jpeg", "png", "gif",
        "pdf", "txt", "doc", "docx", "srt", "zip", "rar", "7z", "iso",
    }
)  # fmt: skip

_CHUNK = 64 * 1024


class BinarySource(Protocol):
    """Readable binary stream (file opened in `rb`, `io.BytesIO`, ...)."""

    def read(self, size: int = -1, /) -> bytes: ...


@dataclass(frozen=True)
class Assessment:
    """Evaluation outcome: real lowercase extension, risk, deceptive double extension."""

    extension: str
    risky: bool
    disguised: bool


def assess(file_name: str) -> Assessment:
    """Evaluates the name of a downloaded file before offering to open it."""
    raw_ext = filenames.extension(file_name)
    ext = raw_ext.lower()
    risky = ext in RISKY_EXTENSIONS
    base = file_name[: max(len(file_name) - len(raw_ext) - 1, 0)]
    inner = filenames.extension(base).lower()
    # Double extension: "name.mkv.exe", also with spaces before the final extension.
    disguised = risky and (inner in _DECOY or base.rstrip() != base)
    return Assessment(ext, risky, disguised)


def sha256(source: BinarySource, on_progress: Callable[[int], None] | None = None) -> str:
    """Lowercase hex SHA-256 of the stream (read to the end, not closed here)."""
    md = hashlib.sha256()
    total = 0
    while True:
        chunk = source.read(_CHUNK)
        if not chunk:
            break
        md.update(chunk)
        total += len(chunk)
        if on_progress is not None:
            on_progress(total)
    return md.hexdigest()
