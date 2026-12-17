"""Tolerant IRC line parser.

Grammar: RFC 1459 §2.3.1 / RFC 2812 §2.3.1
  message = [ "@" tags SPACE ] [ ":" prefix SPACE ] command [ params ] crlf
with IRCv3 message tags (https://ircv3.net/specs/extensions/message-tags,
section "Escaping values"). Declared tolerances: multiple spaces between
fields collapsed, trailing CR/LF removed, command normalized to uppercase.
Empty lines or lines without a command return None, never exceptions.
"""

from __future__ import annotations

from vela.core_irc.message import IrcMessage, IrcPrefix

_TAG_ESCAPES = {":": ";", "s": " ", "\\": "\\", "r": "\r", "n": "\n"}


def parse(line: str) -> IrcMessage | None:
    original = line.rstrip("\r\n")
    s = original
    if not s.strip():
        return None
    tags: dict[str, str] = {}
    if s.startswith("@"):
        sp = s.find(" ")
        if sp < 0:
            return None
        tags = parse_tags(s[1:sp])
        s = s[sp + 1 :].lstrip(" ")
    prefix: IrcPrefix | None = None
    if s.startswith(":"):
        sp = s.find(" ")
        if sp < 0:
            return None
        raw = s[1:sp]
        if not raw:
            return None
        prefix = IrcPrefix.parse(raw)
        s = s[sp + 1 :].lstrip(" ")
    if not s:
        return None
    cmd_end = s.find(" ")
    if cmd_end < 0:
        cmd_end = len(s)
    command = s[:cmd_end].upper()
    if not command or command.startswith(":"):
        return None
    params: list[str] = []
    rest = s[cmd_end:]
    while rest:
        rest = rest.lstrip(" ")
        if not rest:
            break
        if rest.startswith(":"):
            params.append(rest[1:])
            break
        sp = rest.find(" ")
        if sp < 0:
            params.append(rest)
            break
        params.append(rest[:sp])
        rest = rest[sp:]
    return IrcMessage(tags, prefix, command, tuple(params), original)


def parse_tags(raw: str) -> dict[str, str]:
    """IRCv3 message-tags, "Escaping values": \\: → ; , \\s → space, \\\\ → \\, \\r, \\n."""
    out: dict[str, str] = {}
    for item in raw.split(";"):
        if not item:
            continue
        eq = item.find("=")
        if eq < 0:
            out[item] = ""
        else:
            out[item[:eq]] = _unescape_tag_value(item[eq + 1 :])
    return out


def _unescape_tag_value(v: str) -> str:
    sb: list[str] = []
    i = 0
    n = len(v)
    while i < n:
        c = v[i]
        if c == "\\" and i + 1 < n:
            nxt = v[i + 1]
            # Invalid escape: the backslash is dropped (IRCv3 rule).
            sb.append(_TAG_ESCAPES.get(nxt, nxt))
            i += 2
        else:
            if c != "\\":  # lone trailing backslash: dropped (IRCv3 rule)
                sb.append(c)
            i += 1
    return "".join(sb)


def decode(data: bytes) -> str:
    """Decodes the bytes of a line: strict UTF-8, falling back to
    ISO-8859-1 (every byte is valid) for clients that do not use UTF-8."""
    try:
        return data.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return data.decode("iso-8859-1")
