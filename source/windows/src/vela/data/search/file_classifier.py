"""Type, quality and languages inferred from the file name (port of `FileClassifier.kt`).

Declared heuristics, never presented as certain: extension for the type,
common markers in the name for resolution and language.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class FileType(StrEnum):
    """File type derived from the extension ("Type" filter)."""

    VIDEO = "VIDEO"
    AUDIO = "AUDIO"
    DOCUMENT = "DOCUMENT"
    ARCHIVE = "ARCHIVE"
    OTHER = "OTHER"


class Quality(StrEnum):
    """Quality/resolution recognized in the name ("Quality" filter)."""

    SD = "SD"
    HD720 = "HD720"
    HD1080 = "HD1080"
    UHD4K = "UHD4K"


@dataclass(frozen=True, slots=True)
class FileTraits:
    """Inferred characteristics: type, quality (if recognized), language codes."""

    type: FileType
    quality: Quality | None
    languages: frozenset[str]


_VIDEO = frozenset(
    {"mkv", "mp4", "avi", "m4v", "mov", "wmv", "mpg", "mpeg", "ts", "m2ts", "webm", "flv", "ogm", "divx", "vob"}
)
_AUDIO = frozenset({"mp3", "flac", "m4a", "aac", "ogg", "opus", "wav", "wma", "ape", "alac", "aiff"})
_DOCUMENT = frozenset(
    {"pdf", "epub", "mobi", "azw3", "djvu", "cbr", "cbz", "txt", "doc", "docx", "odt", "rtf", "nfo"}
)
_ARCHIVE = frozenset({"zip", "rar", "7z", "tar", "gz", "bz2", "xz", "tgz", "iso"})

# Quality expressions are applied to the name already in lowercase ASCII (equivalent to Kotlin's `(?i)`
# for these markers, and avoids repeating the case-insensitive comparison on every regex).
_F = re.ASCII
_UHD = re.compile(r"(?<![a-z0-9])(2160p|4k|uhd)(?![a-z0-9])", _F)
_FHD = re.compile(r"(?<![a-z0-9])1080[pi](?![a-z0-9])", _F)
_HD = re.compile(r"(?<![a-z0-9])720p(?![a-z0-9])", _F)
_SD = re.compile(r"(?<![a-z0-9])(480p|576p|360p|dvdrip|sd)(?![a-z0-9])", _F)
_MULTI_PART = re.compile(r"\.(part\d+\.rar|r\d{2}|\d{3})$", re.IGNORECASE | re.ASCII)

_LANG_TOKENS: dict[str, str] = {
    "ita": "IT", "italian": "IT", "eng": "EN", "english": "EN", "ger": "DE", "deu": "DE", "german": "DE",
    "fre": "FR", "fra": "FR", "french": "FR", "spa": "ES", "esp": "ES", "spanish": "ES",
    "jap": "JA", "jpn": "JA", "japanese": "JA", "multi": "MULTI",
}  # fmt: skip
_TOKEN = re.compile(r"[a-z0-9]+")
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_NORMALIZE = re.compile(r"[._\-\s]+", re.ASCII)


def extension(name: str) -> str:
    """Lowercase extension without the dot; "" if absent or if the name ends with a dot."""
    dot = name.rfind(".")
    return "" if dot < 0 or dot == len(name) - 1 else name[dot + 1 :].lower()


def classify(name: str) -> FileTraits:
    """Classify a file name with the declared heuristics."""
    ext = extension(name)
    if ext in _VIDEO:
        ftype = FileType.VIDEO
    elif ext in _AUDIO:
        ftype = FileType.AUDIO
    elif ext in _DOCUMENT:
        ftype = FileType.DOCUMENT
    elif ext in _ARCHIVE or _MULTI_PART.search(name):
        ftype = FileType.ARCHIVE
    else:
        ftype = FileType.OTHER
    # ASCII-only lowercase: non-ASCII letters stay as they are and do not become markers.
    low = name.translate(_ASCII_LOWER)
    quality: Quality | None
    if _UHD.search(low):
        quality = Quality.UHD4K
    elif _FHD.search(low):
        quality = Quality.HD1080
    elif _HD.search(low):
        quality = Quality.HD720
    elif _SD.search(low):
        quality = Quality.SD
    else:
        quality = None
    langs = frozenset(code for tok in _TOKEN.findall(low) if (code := _LANG_TOKENS.get(tok)))
    return FileTraits(ftype, quality, langs)


def normalize(name: str) -> str:
    """Normalized name for the "same file" grouping (CONTRACTS §7)."""
    return _NORMALIZE.sub(" ", name.lower()).strip()
