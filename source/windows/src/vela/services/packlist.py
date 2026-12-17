"""Download of packlists from URLs chosen by the user (port of `PacklistFetcher.kt`).

The only place in the app that opens HTTP connections: http/https only, one GET
per synchronization, no cookies, generic User-Agent without personal data,
time and size limits. No scraping.
"""

from __future__ import annotations

import socket
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

from vela import __version__
from vela.brand import NAME

MAX_BYTES = 20 * 1024 * 1024
CONNECT_TIMEOUT_S = 15.0
_CHUNK = 32 * 1024


@dataclass(frozen=True, slots=True)
class FetchOk:
    text: str


@dataclass(frozen=True, slots=True)
class FetchError:
    code: str
    detail: str


FetchResult = FetchOk | FetchError


def validate(url: str) -> bool:
    """http/https scheme and host present."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def decode(data: bytes) -> str:
    """Strict UTF-8, otherwise ISO-8859-1 (common in bot lists)."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("iso-8859-1")


def fetch(url: str, timeout: float = CONNECT_TIMEOUT_S) -> FetchResult:
    """Blocking GET: call it from a worker thread, never from the GUI thread."""
    if not validate(url):
        return FetchError("IDX-URL", url)
    request = urllib.request.Request(
        url.strip(),
        headers={
            "User-Agent": f"{NAME}/{__version__}",
            "Accept": "text/plain, text/html, application/json;q=0.9, */*;q=0.5",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            declared = resp.headers.get("Content-Length")
            if declared is not None and declared.isdigit() and int(declared) > MAX_BYTES:
                return FetchError("IDX-SIZE", declared)
            buf = bytearray()
            while chunk := resp.read(_CHUNK):
                buf += chunk
                if len(buf) > MAX_BYTES:
                    return FetchError("IDX-SIZE", f">{MAX_BYTES}")
            return FetchOk(decode(bytes(buf)))
    except urllib.error.HTTPError as e:
        return FetchError("NET-HTTP", str(e.code))
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, ssl.SSLError):
            return FetchError("NET-TLS", str(reason))
        if isinstance(reason, socket.gaierror):
            return FetchError("NET-DNS", str(reason))
        if isinstance(reason, TimeoutError | socket.timeout):
            return FetchError("NET-TIMEOUT", "timeout")
        return FetchError("NET-CONNECT", str(reason))
    except TimeoutError:
        return FetchError("NET-TIMEOUT", "timeout")
    except ssl.SSLError as e:
        return FetchError("NET-TLS", str(e))
    except OSError as e:
        return FetchError("NET-CONNECT", e.strerror or type(e).__name__)
