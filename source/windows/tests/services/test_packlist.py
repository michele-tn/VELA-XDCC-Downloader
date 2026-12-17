"""Packlist over HTTP on loopback: validation, limits, decoding, HTTP errors."""

import http.server
import threading
from collections.abc import Iterator

import pytest

from vela.services import packlist


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/ok":
            body = b"#1 3x [1.0M] Example.mkv\n"
        elif self.path == "/latin":
            body = "#1 3x [1.0M] Caf\xe9.mkv\n".encode("iso-8859-1")
        elif self.path == "/big":
            self.send_response(200)
            self.send_header("Content-Length", str(packlist.MAX_BYTES + 1))
            self.end_headers()
            return
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def server() -> Iterator[str]:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_validate_accepts_only_http_urls() -> None:
    assert packlist.validate("https://example.org/list.txt")
    assert not packlist.validate("ftp://example.org/list.txt")
    assert not packlist.validate("file:///C:/x.txt")
    assert not packlist.validate("http://")


def test_fetch_ok_and_latin1_fallback(server: str) -> None:
    assert packlist.fetch(f"{server}/ok") == packlist.FetchOk("#1 3x [1.0M] Example.mkv\n")
    assert packlist.fetch(f"{server}/latin") == packlist.FetchOk("#1 3x [1.0M] Café.mkv\n")


def test_fetch_errors(server: str) -> None:
    assert packlist.fetch(f"{server}/missing") == packlist.FetchError("NET-HTTP", "404")
    assert packlist.fetch(f"{server}/big") == packlist.FetchError("IDX-SIZE", str(packlist.MAX_BYTES + 1))
    assert packlist.fetch("ftp://x/y") == packlist.FetchError("IDX-URL", "ftp://x/y")
