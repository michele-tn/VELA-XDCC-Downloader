"""Structured explanation of IRC commands for the command panel.

The result is language-independent: a template identifier
(e.g. `explain.nick.out`) plus arguments with the real session values.
The localized text is rendered by the platform (see `vela.i18n`), never here.
"""

from __future__ import annotations

import enum
import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from vela.core_dcc import messages as dcc
from vela.core_irc import ctcp, masker
from vela.core_irc.ctcp import CtcpMessage
from vela.core_irc.message import IrcMessage
from vela.core_irc.xdcc import (
    XdccAlreadyQueued,
    XdccCancel,
    XdccInvalidPack,
    XdccQueued,
    XdccRemove,
    XdccSend,
    XdccSending,
    classify_reply,
    parse_xdcc_text,
)


class Direction(enum.Enum):
    OUT = "OUT"
    IN = "IN"


class Severity(enum.Enum):
    INFO = "INFO"
    ERROR = "ERROR"
    SECURITY = "SECURITY"


class LearnTopic(enum.Enum):
    """Learning cards: the 8 main ones plus the Security section."""

    NICK_USER = "NICK_USER"
    JOIN = "JOIN"
    PRIVMSG = "PRIVMSG"
    NOTICE = "NOTICE"
    CTCP = "CTCP"
    DCC_SEND = "DCC_SEND"
    DCC_RESUME_ACCEPT = "DCC_RESUME_ACCEPT"
    PING_PONG = "PING_PONG"
    MODE_INVISIBLE = "MODE_INVISIBLE"
    WHOIS = "WHOIS"
    CTCP_VERSION = "CTCP_VERSION"
    DCC_BLOCKED = "DCC_BLOCKED"
    RESUME_REJECTED = "RESUME_REJECTED"
    CHANNEL_JOIN_ERRORS = "CHANNEL_JOIN_ERRORS"

    @property
    def security(self) -> bool:
        return self in _SECURITY_TOPICS


_SECURITY_TOPICS = frozenset(
    {
        LearnTopic.MODE_INVISIBLE,
        LearnTopic.WHOIS,
        LearnTopic.CTCP_VERSION,
        LearnTopic.DCC_BLOCKED,
        LearnTopic.RESUME_REJECTED,
        LearnTopic.CHANNEL_JOIN_ERRORS,
    }
)


@dataclass(frozen=True, slots=True)
class ExplainField:
    """Parsed field of the command; `label_id` is a translation key."""

    label_id: str
    value: str
    variable: bool


@dataclass(frozen=True, slots=True)
class Explanation:
    """Structured, language-independent explanation.

    The platform renders it with the localized template `template_id` and the
    arguments `args` (real session values). Never free text in here.
    """

    template_id: str
    args: Mapping[str, str]
    topic: LearnTopic | None
    severity: Severity
    masked_raw: str
    fields: tuple[ExplainField, ...] = field(default=())


_TEXT_COMMANDS = frozenset({"PRIVMSG", "NOTICE", "QUIT", "PART", "USER", "ERROR"})
_TARGET_COMMANDS = frozenset({"PRIVMSG", "NOTICE", "WHOIS", "MODE"})
_CHANNEL_COMMANDS = frozenset({"JOIN", "PART"})
_SERVICES = frozenset({"NICKSERV", "NS"})


def _get(p: tuple[str, ...], i: int) -> str:
    return p[i] if i < len(p) else ""


def _last(p: tuple[str, ...]) -> str:
    return p[-1] if p else ""


def _is_channel(target: str) -> bool:
    return target.startswith(("#", "&"))


class _Builder:
    def __init__(self, msg: IrcMessage, masked_raw: str) -> None:
        self.msg = msg
        self.masked_raw = masked_raw

    def make(
        self,
        template_id: str,
        args: Mapping[str, str] | None = None,
        topic: LearnTopic | None = None,
        severity: Severity = Severity.INFO,
        fields: tuple[ExplainField, ...] | None = None,
    ) -> Explanation:
        return Explanation(
            template_id,
            dict(args) if args is not None else {},
            topic,
            severity,
            self.masked_raw,
            fields if fields is not None else self.default_fields(),
        )

    def default_fields(self) -> tuple[ExplainField, ...]:
        msg = self.msg
        out: list[ExplainField] = []
        if msg.prefix is not None:
            out.append(ExplainField("field.from", msg.prefix.nick, True))
        out.append(ExplainField("field.command", msg.command, False))
        last = len(msg.params) - 1
        for i, p in enumerate(msg.params):
            is_text = i == last and len(msg.params) > 1 and msg.command in _TEXT_COMMANDS
            if is_text:
                label = "field.text"
            elif i == 0 and msg.command in _TARGET_COMMANDS:
                label = "field.target"
            elif i == 0 and msg.command in _CHANNEL_COMMANDS:
                label = "field.channel"
            else:
                label = "field.param"
            out.append(ExplainField(label, p, True))
        return tuple(out)


class CommandExplainer:
    """Generates the explanation of an incoming or outgoing IRC command.

    Numeric codes: only those listed here, verified against RFC 1459 §6,
    RFC 2812 §5 and IRCv3 sasl-3.1 (900/903/904/905/906/907); 439 is
    treated only as "slow down", with no other meaning. Every other numeric
    is "unknown" and shown raw.
    """

    def explain(self, raw: IrcMessage, direction: Direction, own_nick: str | None) -> Explanation:
        msg = masker.mask(raw)
        b = _Builder(msg, msg.wire_text())
        return self._explain_out(msg, b) if direction == Direction.OUT else self._explain_in(msg, b, own_nick)

    # ------------------------------------------------------------ outgoing

    def _explain_out(self, m: IrcMessage, b: _Builder) -> Explanation:
        p = m.params
        cmd = m.command
        if cmd == "NICK":
            return b.make("explain.nick.out", {"nick": _get(p, 0)}, LearnTopic.NICK_USER)
        if cmd == "USER":
            return b.make("explain.user.out", {"user": _get(p, 0), "realname": _last(p)}, LearnTopic.NICK_USER)
        if cmd == "PASS":
            return b.make("explain.pass.out", topic=LearnTopic.NICK_USER)
        if cmd == "CAP":
            return self._explain_cap_out(p, b)
        if cmd == "AUTHENTICATE":
            first = p[0] if p else ""
            template = "explain.authenticate.payload" if p and p[0] == masker.MASK else "explain.authenticate.mechanism"
            return b.make(template, {"value": first}, LearnTopic.NICK_USER)
        if cmd == "JOIN":
            ch = _get(p, 0)
            template = "explain.join.out_key" if len(p) >= 2 else "explain.join.out"
            return b.make(template, {"channel": ch}, LearnTopic.JOIN)
        if cmd == "PART":
            return b.make("explain.part.out", {"channel": _get(p, 0)}, LearnTopic.PING_PONG)
        if cmd == "QUIT":
            return b.make("explain.quit.out", topic=LearnTopic.PING_PONG)
        if cmd == "PONG":
            return b.make("explain.pong.out", {"token": _last(p)}, LearnTopic.PING_PONG)
        if cmd == "PING":
            return b.make("explain.ping.out", {"token": _last(p)}, LearnTopic.PING_PONG)
        if cmd == "MODE":
            return self._explain_mode_out(p, b)
        if cmd == "WHOIS":
            return b.make("explain.whois.out", {"nick": _last(p)}, LearnTopic.WHOIS)
        if cmd == "PRIVMSG":
            return self._explain_privmsg_out(p, b)
        if cmd == "NOTICE":
            return self._explain_notice_out(p, b)
        return b.make("explain.raw.out", {"command": cmd})

    def _explain_cap_out(self, p: tuple[str, ...], b: _Builder) -> Explanation:
        sub = p[0].upper() if p else None
        if sub == "LS":
            return b.make("explain.cap.ls_out", topic=LearnTopic.NICK_USER)
        if sub == "REQ":
            return b.make("explain.cap.req_out", {"caps": _get(p, 1)}, LearnTopic.NICK_USER)
        if sub == "END":
            return b.make("explain.cap.end_out", topic=LearnTopic.NICK_USER)
        return b.make("explain.raw.out", {"command": "CAP"})

    def _explain_mode_out(self, p: tuple[str, ...], b: _Builder) -> Explanation:
        target = _get(p, 0)
        modes = _get(p, 1)
        if not target.startswith("#") and not target.startswith("&") and modes == "+i":
            return b.make("explain.mode.invisible_out", {"nick": target}, LearnTopic.MODE_INVISIBLE, Severity.SECURITY)
        return b.make("explain.mode.out", {"target": target, "modes": modes})

    def _explain_privmsg_out(self, p: tuple[str, ...], b: _Builder) -> Explanation:
        target = _get(p, 0)
        text = _get(p, 1)
        c = ctcp.parse(text)
        if c is not None:
            return self._explain_ctcp_out(target, c, b, notice=False)
        if target.split("@", 1)[0].upper() in _SERVICES:
            return b.make("explain.privmsg.nickserv_out", {"target": target}, LearnTopic.PRIVMSG, Severity.SECURITY)
        x = parse_xdcc_text(text)
        if isinstance(x, XdccSend):
            pack = str(x.pack)
            return b.make(
                "explain.privmsg.xdcc_send",
                {"bot": target, "pack": pack},
                LearnTopic.PRIVMSG,
                fields=(
                    ExplainField("field.command", "PRIVMSG", False),
                    ExplainField("field.target", target, True),
                    ExplainField("field.text", text, False),
                    ExplainField("field.pack", pack, True),
                ),
            )
        if isinstance(x, XdccCancel):
            return b.make("explain.privmsg.xdcc_cancel", {"bot": target}, LearnTopic.PRIVMSG)
        if isinstance(x, XdccRemove):
            return b.make("explain.privmsg.xdcc_remove", {"bot": target}, LearnTopic.PRIVMSG)
        if _is_channel(target):
            return b.make("explain.privmsg.out_channel", {"channel": target}, LearnTopic.PRIVMSG)
        return b.make("explain.privmsg.out_user", {"nick": target}, LearnTopic.PRIVMSG)

    def _explain_notice_out(self, p: tuple[str, ...], b: _Builder) -> Explanation:
        target = _get(p, 0)
        c = ctcp.parse(_get(p, 1))
        if c is not None:
            return self._explain_ctcp_out(target, c, b, notice=True)
        return b.make("explain.notice.out", {"target": target}, LearnTopic.NOTICE)

    def _explain_ctcp_out(self, target: str, c: CtcpMessage, b: _Builder, *, notice: bool) -> Explanation:
        if c.command == "VERSION" and notice:
            return b.make(
                "explain.ctcp.version_reply",
                {"nick": target, "version": c.args},
                LearnTopic.CTCP_VERSION,
                Severity.SECURITY,
            )
        if c.command == "DCC":
            d = dcc.parse(c.body)
            if isinstance(d, dcc.Resume):
                return b.make(
                    "explain.dcc.resume_out",
                    {
                        "bot": target,
                        "file": d.filename,
                        "port": str(d.port),
                        "offset": str(d.position),
                        "offsetHuman": human_size(d.position),
                    },
                    LearnTopic.DCC_RESUME_ACCEPT,
                    fields=_dcc_fields(target, "RESUME", d.filename, port=d.port, pos=d.position, token=d.token),
                )
            if isinstance(d, dcc.Send):
                return b.make(
                    "explain.dcc.send_passive_reply",
                    {"bot": target, "file": d.filename, "ip": d.host.address, "port": str(d.port)},
                    LearnTopic.DCC_SEND,
                )
        return b.make("explain.ctcp.out", {"nick": target, "ctcp": c.command}, LearnTopic.CTCP)

    # ---------------------------------------------------------- incoming

    def _explain_in(self, m: IrcMessage, b: _Builder, own_nick: str | None) -> Explanation:
        p = m.params
        sender = m.prefix.nick if m.prefix is not None else ""
        if m.is_numeric:
            return self._explain_numeric(m, b)
        cmd = m.command
        if cmd == "PING":
            return b.make("explain.ping.in", {"token": _last(p)}, LearnTopic.PING_PONG)
        if cmd == "PONG":
            return b.make("explain.pong.in", {"token": _last(p)}, LearnTopic.PING_PONG)
        if cmd == "JOIN":
            ch = _get(p, 0)
            if own_nick is not None and sender.lower() == own_nick.lower():
                return b.make("explain.join.in_self", {"channel": ch}, LearnTopic.JOIN)
            return b.make("explain.join.in_other", {"nick": sender, "channel": ch}, LearnTopic.JOIN)
        if cmd == "PART":
            return b.make("explain.part.in", {"nick": sender, "channel": _get(p, 0)})
        if cmd == "QUIT":
            return b.make("explain.quit.in", {"nick": sender})
        if cmd == "NICK":
            return b.make("explain.nick.in", {"old": sender, "nick": _get(p, 0)}, LearnTopic.NICK_USER)
        if cmd == "MODE":
            target = _get(p, 0)
            modes = _get(p, 1)
            if (
                own_nick is not None
                and target.lower() == own_nick.lower()
                and "i" in modes
                and modes.startswith("+")
            ):
                return b.make(
                    "explain.mode.invisible_in", {"nick": target}, LearnTopic.MODE_INVISIBLE, Severity.SECURITY
                )
            return b.make("explain.mode.in", {"target": target, "modes": modes})
        if cmd == "CAP":
            return self._explain_cap_in(p, b)
        if cmd == "AUTHENTICATE":
            return b.make("explain.authenticate.in", topic=LearnTopic.NICK_USER)
        if cmd == "ERROR":
            return b.make("explain.error.in", {"text": _last(p)}, severity=Severity.ERROR)
        if cmd == "PRIVMSG":
            return self._explain_privmsg_in(sender, p, b)
        if cmd == "NOTICE":
            return self._explain_notice_in(sender, p, b)
        return b.make("explain.raw.in", {"command": cmd})

    def _explain_cap_in(self, p: tuple[str, ...], b: _Builder) -> Explanation:
        sub = p[1].upper() if len(p) > 1 else None
        if sub == "LS":
            return b.make("explain.cap.ls_in", {"caps": _last(p)}, LearnTopic.NICK_USER)
        if sub == "ACK":
            return b.make("explain.cap.ack_in", {"caps": _last(p)}, LearnTopic.NICK_USER)
        if sub == "NAK":
            return b.make("explain.cap.nak_in", {"caps": _last(p)}, LearnTopic.NICK_USER, Severity.ERROR)
        return b.make("explain.raw.in", {"command": "CAP"})

    def _explain_privmsg_in(self, sender: str, p: tuple[str, ...], b: _Builder) -> Explanation:
        target = _get(p, 0)
        c = ctcp.parse(_get(p, 1))
        if c is not None:
            if c.command == "DCC":
                d = dcc.parse(c.body)
                if isinstance(d, dcc.Send):
                    return self._explain_dcc_send_in(sender, d, b)
                if isinstance(d, dcc.Accept):
                    return b.make(
                        "explain.dcc.accept_in",
                        {
                            "bot": sender,
                            "file": d.filename,
                            "offset": str(d.position),
                            "offsetHuman": human_size(d.position),
                        },
                        LearnTopic.DCC_RESUME_ACCEPT,
                        fields=_dcc_fields(sender, "ACCEPT", d.filename, port=d.port, pos=d.position, token=d.token),
                    )
                if isinstance(d, dcc.Resume):
                    return b.make(
                        "explain.dcc.resume_in", {"nick": sender, "file": d.filename}, LearnTopic.DCC_RESUME_ACCEPT
                    )
                if isinstance(d, dcc.Invalid):
                    return b.make(
                        "explain.dcc.invalid_in",
                        {"nick": sender, "reason": d.reason.name},
                        LearnTopic.DCC_SEND,
                        Severity.ERROR,
                    )
                return b.make("explain.ctcp.in_ignored", {"nick": sender, "ctcp": c.command}, LearnTopic.CTCP)
            if c.command == "VERSION":
                return b.make(
                    "explain.ctcp.version_request", {"nick": sender}, LearnTopic.CTCP_VERSION, Severity.SECURITY
                )
            return b.make("explain.ctcp.in_ignored", {"nick": sender, "ctcp": c.command}, LearnTopic.CTCP)
        if _is_channel(target):
            return b.make("explain.privmsg.in_channel", {"nick": sender, "channel": target}, LearnTopic.PRIVMSG)
        return b.make("explain.privmsg.in_user", {"nick": sender}, LearnTopic.PRIVMSG)

    def _explain_dcc_send_in(self, sender: str, d: dcc.Send, b: _Builder) -> Explanation:
        args = {
            "bot": sender,
            "file": d.filename,
            "ip": d.host.address,
            "port": str(d.port),
            "size": str(d.size) if d.size is not None else "",
            "sizeHuman": human_size(d.size) if d.size is not None else "",
        }
        fields = [
            ExplainField("field.from", sender, True),
            ExplainField("field.ctcp", "DCC SEND", False),
            ExplainField("field.file", d.filename, True),
            ExplainField("field.ip", d.host.address, True),
            ExplainField("field.port", str(d.port), True),
        ]
        if d.size is not None:
            fields.append(ExplainField("field.size", str(d.size), True))
        if d.token is not None:
            fields.append(ExplainField("field.token", d.token, True))
        if d.passive:
            template = "explain.dcc.send_in_passive"
        elif d.size is None:
            template = "explain.dcc.send_in_nosize"
        else:
            template = "explain.dcc.send_in"
        return b.make(template, args, LearnTopic.DCC_SEND, fields=tuple(fields))

    def _explain_notice_in(self, sender: str, p: tuple[str, ...], b: _Builder) -> Explanation:
        text = _get(p, 1)
        c = ctcp.parse(text)
        if c is not None:
            return b.make("explain.ctcp.reply_in", {"nick": sender, "ctcp": c.command}, LearnTopic.CTCP)
        r = classify_reply(text)
        if isinstance(r, XdccQueued):
            return b.make(
                "explain.notice.xdcc_queued",
                {"bot": sender, "position": str(r.position) if r.position is not None else ""},
                LearnTopic.NOTICE,
            )
        if isinstance(r, XdccInvalidPack):
            return b.make("explain.notice.xdcc_invalid", {"bot": sender}, LearnTopic.NOTICE, Severity.ERROR)
        if isinstance(r, XdccAlreadyQueued):
            return b.make("explain.notice.xdcc_already", {"bot": sender}, LearnTopic.NOTICE)
        if isinstance(r, XdccSending):
            return b.make("explain.notice.xdcc_sending", {"bot": sender}, LearnTopic.NOTICE)
        return b.make("explain.notice.in", {"nick": sender}, LearnTopic.NOTICE)

    def _explain_numeric(self, m: IrcMessage, b: _Builder) -> Explanation:
        p = m.params
        code = m.command
        arg1 = _get(p, 1)
        e = Severity.ERROR
        cje = LearnTopic.CHANNEL_JOIN_ERRORS
        match code:
            case "001":
                return b.make("explain.numeric.001", {"nick": _get(p, 0)}, LearnTopic.NICK_USER)
            case "433":
                return b.make("explain.numeric.433", {"nick": arg1}, LearnTopic.NICK_USER, e)
            case "432":
                return b.make("explain.numeric.432", {"nick": arg1}, LearnTopic.NICK_USER, e)
            case "401":
                return b.make("explain.numeric.401", {"nick": arg1}, LearnTopic.WHOIS, e)
            case "403" | "471" | "473" | "474" | "475":
                return b.make(f"explain.numeric.{code}", {"channel": arg1}, cje, e)
            case "472":
                return b.make("explain.numeric.472", {"mode": arg1}, cje, e)
            case "311" | "318":
                return b.make(f"explain.numeric.{code}", {"nick": arg1}, LearnTopic.WHOIS)
            case "353":
                return b.make("explain.numeric.353", {"channel": _get(p, 2)}, LearnTopic.JOIN)
            case "366":
                return b.make("explain.numeric.366", {"channel": arg1}, LearnTopic.JOIN)
            case "439" | "465":
                return b.make(f"explain.numeric.{code}", severity=e)
            case "900" | "903":
                return b.make(f"explain.numeric.{code}", topic=LearnTopic.NICK_USER)
            case "904":
                return b.make("explain.numeric.904", topic=LearnTopic.NICK_USER, severity=e)
            case _:
                return b.make("explain.numeric.unknown", {"code": code})


def _dcc_fields(
    target: str, kind: str, file: str, *, port: int, pos: int, token: str | None
) -> tuple[ExplainField, ...]:
    out = [
        ExplainField("field.target", target, True),
        ExplainField("field.ctcp", f"DCC {kind}", False),
        ExplainField("field.file", file, True),
        ExplainField("field.port", str(port), True),
        ExplainField("field.offset", str(pos), True),
    ]
    if token is not None:
        out.append(ExplainField("field.token", token, True))
    return tuple(out)


_UNITS = ("KB", "MB", "GB", "TB", "PB")


def human_size(size: int) -> str:
    """Human-readable size, binary units with KB/MB/GB/TB labels and one decimal digit."""
    if size < 1024:
        return f"{size} B"
    v = size / 1024.0
    i = 0
    while v >= 1024.0 and i < len(_UNITS) - 1:
        v /= 1024.0
        i += 1
    tenths = math.floor(v * 10 + 0.5)  # like Java's Math.round (half-up rounding)
    return f"{tenths // 10}.{tenths % 10} {_UNITS[i]}"
