"""Masking for log export (privacy: exported logs must not reveal who, where or what).

Nicks, user/host, channels, file names, IP addresses and credentials are
replaced by stable placeholders (`<nick1>`, `<chan2>`, `<file1>`…), so the
log stays readable (you can tell it is the same bot) without revealing who,
where and what. Credentials are never exported: even if a line escaped the
panel masking, they are removed here.

The regular expressions use `re.ASCII` because the `\\s`, `\\d`, `\\b` classes
of Java (Android version) are ASCII by default.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_CREDENTIALS = re.compile(
    r"(\b(?:PASS|AUTHENTICATE|OPER\s+\S+)\s+|\b(?:IDENTIFY|REGISTER|GHOST\s+\S+)\s+):?\S.*$",
    re.IGNORECASE | re.ASCII,
)
_DCC = re.compile(r"""(DCC\s+SEND\s+)(?:"([^"]+)"|(\S+))\s+\S+""", re.IGNORECASE | re.ASCII)
_DCC_RESUME = re.compile(r"""(DCC\s+(?:RESUME|ACCEPT)\s+)(?:"([^"]+)"|(\S+))""", re.IGNORECASE | re.ASCII)
# Only at line start: a trailing ":DCC ..." is not a prefix (RFC 2812 §2.3.1).
_PREFIX = re.compile(r"^:([^\s!@:]+)(?:(!\S*@\S+)|(?=\s))", re.ASCII)
# "#12" is an XDCC pack number, not a channel: purely numeric names are excluded.
_CHANNEL = re.compile(r"(^|[\s:,])([#&](?![0-9]+(?:[\s,]|$))[^\s,:\u0007]{1,50})", re.ASCII)
_OWN_NICK = re.compile(r"^(?:NICK\s+:?(\S+)|:\S+\s+001\s+(\S+))", re.ASCII)
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", re.ASCII)


def _replace_ignore_case(s: str, value: str, replacement: str) -> str:
    return re.sub(re.escape(value), lambda _m: replacement, s, flags=re.IGNORECASE)


class LogMasker:
    """Masker with stable placeholders for the duration of the export."""

    def __init__(self, known_secrets: Iterable[str] = ()) -> None:
        self._maps: dict[str, dict[str, str]] = {}
        self._secrets = sorted((s for s in known_secrets if len(s) >= 3), key=len, reverse=True)

    def _token(self, kind: str, value: str) -> str:
        m = self._maps.setdefault(kind, {})
        key = value.lower()
        tok = m.get(key)
        if tok is None:
            tok = f"<{kind}{len(m) + 1}>"
            m[key] = tok
        return tok

    # Known nicks, channels and files (e.g. from downloads) are registered first, for consistent masking.
    def known_nick(self, n: str) -> None:
        if n.strip():
            self._token("nick", n)

    def known_file(self, f: str) -> None:
        if f.strip():
            self._token("file", f)

    def known_server(self, h: str) -> None:
        if h.strip():
            self._token("server", h)

    def learn(self, line: str) -> None:
        """First pass: learns the user's nick from `NICK x` (sent) and from the
        target of `001` (RFC 2812 §5.1), which appear as a plain parameter and
        would otherwise remain in clear (verified on emulator)."""
        m = _OWN_NICK.search(line)
        if m is not None:
            self.known_nick(m.group(1) or m.group(2) or "")

    def mask(self, line: str) -> str:
        s = line
        for secret in self._secrets:
            s = _replace_ignore_case(s, secret, "***")
        # Credentials: arguments of PASS, AUTHENTICATE, NickServ IDENTIFY/REGISTER, OPER.
        s = _CREDENTIALS.sub(lambda m: m.group(1) + "***", s)

        # DCC: file name (also in quotes), integer IP/IPv4/IPv6, port left in place (it does not identify).
        def dcc(m: re.Match[str]) -> str:
            name = m.group(2) or m.group(3) or ""
            return m.group(1) + self._token("file", name) + " " + "<ip>"

        s = _DCC.sub(dcc, s)
        s = _DCC_RESUME.sub(lambda m: m.group(1) + self._token("file", m.group(2) or m.group(3) or ""), s)

        # Prefix :nick!user@host.
        # Without !user@host and with a dot it is a server name (RFC 2812 §2.3.1: servername / nickname).
        def prefix(m: re.Match[str]) -> str:
            name = m.group(1)
            if m.group(2):
                return ":" + self._token("nick", name) + "!<user>@<host>"
            if "." in name:
                return ":" + self._token("server", name)
            return ":" + self._token("nick", name)

        s = _PREFIX.sub(prefix, s)
        s = _CHANNEL.sub(lambda m: m.group(1) + self._token("chan", m.group(2)), s)
        s = _IPV4.sub("<ip>", s)
        # Known nicks and files present in free text.
        for kind, mapping in self._maps.items():
            if kind == "chan":
                continue
            for value, tok in sorted(mapping.items(), key=lambda e: len(e[0]), reverse=True):
                if len(value) >= 3:
                    s = _replace_ignore_case(s, value, tok)
        return s
