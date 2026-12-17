"""Open "VELA Global Index" format v1: manifest and data (M6_DESIGN.md §2).

Format defined by VELA, no third-party format. Pure functions, no network
or database: they receive already-decoded JSON documents and return
validated structures or :class:`GlobalFormatError` with an ``AREA-NNN`` code.

Main rules:
- unknown fields are ignored; required pack fields are ``network``,
  ``channel``, ``bot``, ``pack`` (integer >= 1), ``name`` (non-empty);
- invalid records are discarded and counted; above 10% → ``IDX-FORMAT``;
- strings longer than 512 characters are truncated; limits on the number of
  networks, channels and packs (anti-bomb) → ``IDX-SIZE``;
- manifest URLs are resolved against the manifest URL, http/https only and
  same host (anti-SSRF) → ``IDX-URL``.
"""

from __future__ import annotations

import gzip
import io
import json
import zlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

SCHEMA = 1
MANIFEST_FORMAT = "vela-global-index-manifest"
DATA_FORMAT = "vela-global-index-data"
MAX_STRING = 512
MAX_NETWORKS = 1_000
MAX_CHANNELS_PER_NETWORK = 10_000
MAX_PACKS = 5_000_000
MAX_DECOMPRESSED = 1024 * 1024 * 1024
MAX_SKIPPED_RATIO = 0.10
_GZIP_MAGIC = b"\x1f\x8b"


class GlobalFormatError(Exception):
    """Invalid document; ``code`` is one of ``IDX-FORMAT``, ``IDX-SCHEMA``, ``IDX-SIZE``, ``IDX-URL``."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class ManifestPart:
    """Data file announced by the manifest (URL already resolved and verified)."""

    url: str
    sha256: str
    size: int
    packs: int | None = None
    base_version: int | None = None
    upserts: int | None = None
    deletes: int | None = None


@dataclass(frozen=True, slots=True)
class Manifest:
    version: int
    publisher: str
    homepage: str
    generated_at: str
    full: ManifestPart
    delta: ManifestPart | None


@dataclass(frozen=True, slots=True)
class GlobalChannel:
    name: str
    removed: bool


@dataclass(frozen=True, slots=True)
class GlobalNetwork:
    name: str
    host: str
    port: int
    tls: bool
    channels: tuple[GlobalChannel, ...]


@dataclass(frozen=True, slots=True)
class GlobalPack:
    network: str
    channel: str
    bot: str
    pack: int
    name: str
    size: int | None
    gets: int | None
    last_seen_ms: int | None


@dataclass(frozen=True, slots=True)
class PackKey:
    network: str
    channel: str
    bot: str
    pack: int


@dataclass(frozen=True, slots=True)
class GlobalData:
    version: int
    type: str
    base_version: int | None
    networks: tuple[GlobalNetwork, ...]
    packs: tuple[GlobalPack, ...]
    deletes: tuple[PackKey, ...]
    skipped: int

    @property
    def is_delta(self) -> bool:
        return self.type == "delta"


# --- helper ------------------------------------------------------------------------------------


def _str(v: object) -> str | None:
    if not isinstance(v, str):
        return None
    s = v.strip()
    return s[:MAX_STRING] if s else None


def _int(v: object) -> int | None:
    # bool is a subclass of int in Python: explicitly excluded.
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v


def _time_ms(v: object) -> int | None:
    if not isinstance(v, str):
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return int(dt.timestamp() * 1000)


def _check_header(doc: object, fmt: str) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise GlobalFormatError("IDX-FORMAT", "document is not an object")
    if doc.get("format") != fmt:
        raise GlobalFormatError("IDX-FORMAT", f"format differs from {fmt}")
    schema = _int(doc.get("schema"))
    if schema != SCHEMA:
        raise GlobalFormatError("IDX-SCHEMA", f"schema {doc.get('schema')!r}")
    return doc


# --- manifest ----------------------------------------------------------------------------------


def _resolve(base_url: str, raw: object) -> str:
    rel = _str(raw)
    if rel is None:
        raise GlobalFormatError("IDX-FORMAT", "missing url")
    url = urljoin(base_url, rel)
    parts, base = urlsplit(url), urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise GlobalFormatError("IDX-URL", "scheme is not http/https")
    if (parts.hostname or "").lower() != (base.hostname or "").lower():
        raise GlobalFormatError("IDX-URL", "host differs from the manifest")
    return url


def _part(base_url: str, raw: object, delta: bool) -> ManifestPart:
    if not isinstance(raw, dict):
        raise GlobalFormatError("IDX-FORMAT", "invalid manifest part")
    sha = _str(raw.get("sha256"))
    size = _int(raw.get("size"))
    if sha is None or len(sha) != 64 or size is None or size < 0:
        raise GlobalFormatError("IDX-FORMAT", "invalid sha256/size")
    try:
        int(sha, 16)
    except ValueError as e:
        raise GlobalFormatError("IDX-FORMAT", "sha256 is not hexadecimal") from e
    base = _int(raw.get("base_version")) if delta else None
    if delta and base is None:
        raise GlobalFormatError("IDX-FORMAT", "delta without base_version")
    return ManifestPart(
        url=_resolve(base_url, raw.get("url")),
        sha256=sha.lower(),
        size=size,
        packs=_int(raw.get("packs")),
        base_version=base,
        upserts=_int(raw.get("upserts")),
        deletes=_int(raw.get("deletes")),
    )


def parse_manifest(doc: object, base_url: str) -> Manifest:
    """Validate a manifest already decoded from JSON."""
    d = _check_header(doc, MANIFEST_FORMAT)
    version = _int(d.get("version"))
    if version is None or version < 0:
        raise GlobalFormatError("IDX-FORMAT", "invalid version")
    delta_raw = d.get("delta")
    return Manifest(
        version=version,
        publisher=_str(d.get("publisher")) or (urlsplit(base_url).hostname or ""),
        homepage=_str(d.get("homepage")) or "",
        generated_at=_str(d.get("generated_at")) or "",
        full=_part(base_url, d.get("full"), delta=False),
        delta=_part(base_url, delta_raw, delta=True) if delta_raw is not None else None,
    )


# --- data --------------------------------------------------------------------------------------


def _networks(raw: object) -> tuple[GlobalNetwork, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise GlobalFormatError("IDX-FORMAT", "networks is not a list")
    if len(raw) > MAX_NETWORKS:
        raise GlobalFormatError("IDX-SIZE", "too many networks")
    out: list[GlobalNetwork] = []
    for n in raw:
        if not isinstance(n, dict):
            continue
        name, host = _str(n.get("name")), _str(n.get("host"))
        if name is None or host is None:
            continue
        port = _int(n.get("port"))
        tls = n.get("tls") is True
        chans_raw = n.get("channels")
        chans: list[GlobalChannel] = []
        if isinstance(chans_raw, list):
            if len(chans_raw) > MAX_CHANNELS_PER_NETWORK:
                raise GlobalFormatError("IDX-SIZE", "too many channels")
            for c in chans_raw:
                cname = _str(c.get("name")) if isinstance(c, dict) else None
                if cname is not None and cname.startswith(("#", "&")):
                    chans.append(GlobalChannel(cname, c.get("removed") is True))
        out.append(
            GlobalNetwork(
                name=name,
                host=host,
                port=port if port is not None and 0 < port < 65536 else (6697 if tls else 6667),
                tls=tls,
                channels=tuple(chans),
            )
        )
    return tuple(out)


def _pack(raw: object) -> GlobalPack | None:
    if not isinstance(raw, dict):
        return None
    net, chan, bot, name = (_str(raw.get(k)) for k in ("network", "channel", "bot", "name"))
    number = _int(raw.get("pack"))
    if net is None or chan is None or bot is None or name is None or number is None or number < 1:
        return None
    size, gets = _int(raw.get("size")), _int(raw.get("gets"))
    return GlobalPack(
        network=net,
        channel=chan,
        bot=bot,
        pack=number,
        name=name,
        size=size if size is not None and size >= 0 else None,
        gets=gets if gets is not None and gets >= 0 else None,
        last_seen_ms=_time_ms(raw.get("last_seen")),
    )


def parse_data(doc: object) -> GlobalData:
    """Validate a full snapshot or a delta already decoded from JSON."""
    d = _check_header(doc, DATA_FORMAT)
    version = _int(d.get("version"))
    kind = d.get("type")
    if version is None or kind not in ("full", "delta"):
        raise GlobalFormatError("IDX-FORMAT", "invalid version/type")
    base = _int(d.get("base_version"))
    if kind == "delta" and base is None:
        raise GlobalFormatError("IDX-FORMAT", "delta without base_version")
    packs_raw = d.get("packs")
    if not isinstance(packs_raw, list):
        raise GlobalFormatError("IDX-FORMAT", "packs is not a list")
    if len(packs_raw) > MAX_PACKS:
        raise GlobalFormatError("IDX-SIZE", "too many packs")
    packs = [p for p in (_pack(r) for r in packs_raw) if p is not None]
    skipped = len(packs_raw) - len(packs)
    if packs_raw and skipped / len(packs_raw) > MAX_SKIPPED_RATIO:
        raise GlobalFormatError("IDX-FORMAT", f"{skipped} invalid records out of {len(packs_raw)}")
    deletes: list[PackKey] = []
    if kind == "delta":
        raw_del = d.get("deletes") or []
        if not isinstance(raw_del, list):
            raise GlobalFormatError("IDX-FORMAT", "deletes is not a list")
        for r in raw_del:
            p = _pack({**r, "name": "-"}) if isinstance(r, dict) else None
            if p is not None:
                deletes.append(PackKey(p.network, p.channel, p.bot, p.pack))
    return GlobalData(
        version=version,
        type=str(kind),
        base_version=base if kind == "delta" else None,
        networks=_networks(d.get("networks")),
        packs=tuple(packs),
        deletes=tuple(deletes),
        skipped=skipped,
    )


def decode_bytes(raw: bytes) -> object:
    """Transferred bytes → JSON document; gzip recognized by magic bytes, with an expansion limit."""
    if raw[:2] == _GZIP_MAGIC:
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                data = gz.read(MAX_DECOMPRESSED + 1)
        except (OSError, EOFError, zlib.error) as e:
            raise GlobalFormatError("IDX-FORMAT", "invalid gzip") from e
        if len(data) > MAX_DECOMPRESSED:
            raise GlobalFormatError("IDX-SIZE", "decompressed data over the limit")
    else:
        data = raw
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as e:
        raise GlobalFormatError("IDX-FORMAT", "invalid JSON") from e


__all__ = [
    "DATA_FORMAT",
    "MANIFEST_FORMAT",
    "SCHEMA",
    "GlobalChannel",
    "GlobalData",
    "GlobalFormatError",
    "GlobalNetwork",
    "GlobalPack",
    "Manifest",
    "ManifestPart",
    "PackKey",
    "decode_bytes",
    "parse_data",
    "parse_manifest",
]
