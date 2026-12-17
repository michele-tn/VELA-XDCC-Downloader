"""Port of CoreLogicTest.kt, XdccTest.kt, LogMaskerTest.kt, VerificationPathTest.kt."""

import random

from vela.core_irc import parser, verification
from vela.core_irc.client import SendRateLimiter
from vela.core_irc.connection_sm import (
    ConnectionStateMachine,
    ConnState,
    Failure,
    NickFallback,
    ReconnectPolicy,
    Registered,
    RetryTimerFired,
    SocketOpened,
    Start,
    UserStop,
)
from vela.core_irc.errors import ErrorClass, ErrorCode
from vela.core_irc.explainer import CommandExplainer, Direction, LearnTopic, human_size
from vela.core_irc.log_masker import LogMasker
from vela.core_irc.masker import mask_line
from vela.core_irc.xdcc import (
    XdccCancel,
    XdccCommand,
    XdccQueued,
    XdccRemove,
    XdccSend,
    classify_reply,
    parse_range,
    parse_xdcc_command,
    parse_xdcc_text,
)

# ------------------------------------------------------------- CoreLogicTest


def test_nick_fallback_sequence_is_bounded() -> None:
    f = NickFallback("vela", "vela_")
    seq = [f.current]
    while (n := f.next()) is not None:
        seq.append(n)
    assert seq == ["vela", "vela_", "vela1", "vela2", "vela3", "vela4", "vela5"]
    assert f.next() is None
    f.reset()
    assert f.current == "vela"


def test_nick_fallback_skips_alternate_equal_to_primary() -> None:
    f = NickFallback("Vela", "vela")
    assert f.next() == "Vela1"


def test_reconnect_backoff_is_exponential_with_jitter_and_cap() -> None:
    p = ReconnectPolicy(rng=random.Random(42))
    for attempt in range(31):
        d = p.delay_for(attempt)
        nominal = min(300_000, 5_000 << min(attempt, 20))
        assert nominal // 2 <= d <= nominal, f"attempt {attempt}: {d}"
    assert p.delay_for(50) <= 300_000


def test_state_machine_follows_contract_6() -> None:
    sm = ConnectionStateMachine(ReconnectPolicy(rng=random.Random(1)))
    assert sm.handle(Start()).to == ConnState.CONNECTING
    assert sm.handle(SocketOpened()).to == ConnState.REGISTERING
    assert sm.handle(Registered()).to == ConnState.CONNECTED
    t = sm.handle(Failure(ErrorCode.NET_TIMEOUT))
    assert t.to == ConnState.RECONNECT_WAIT
    assert t.retry_in_ms is not None
    assert 2_500 <= t.retry_in_ms <= 5_000  # first attempt after a successful session: backoff reset
    assert sm.handle(RetryTimerFired()).to == ConnState.CONNECTING
    t2 = sm.handle(Failure(ErrorCode.NET_CONNECT))
    assert t2.retry_in_ms is not None
    assert 5_000 <= t2.retry_in_ms <= 10_000
    sm.handle(RetryTimerFired())
    # Throttle with declared time: never reconnect earlier.
    t3 = sm.handle(Failure(ErrorCode.IRC_THROTTLED, wait_at_least_ms=600_000))
    assert t3.retry_in_ms == 600_000
    sm.handle(RetryTimerFired())
    sm.handle(SocketOpened())
    assert sm.handle(Failure(ErrorCode.IRC_NICK_EXHAUSTED)).to == ConnState.FAILED_FINAL
    # Illegal events: ignored, no implicit transition.
    ignored = sm.handle(Registered())
    assert ignored.ignored
    assert sm.state == ConnState.FAILED_FINAL
    assert sm.handle(UserStop()).to == ConnState.DISCONNECTED
    assert sm.handle(UserStop()).ignored


def test_final_errors_do_not_retry() -> None:
    for code in (ErrorCode.NET_TLS, ErrorCode.IRC_SASL, ErrorCode.IRC_BANNED):
        sm = ConnectionStateMachine()
        sm.handle(Start())
        assert sm.handle(Failure(code)).to == ConnState.FAILED_FINAL, code.name


def test_error_codes_are_stable() -> None:
    assert ErrorCode.from_code("IRC-433") is ErrorCode.IRC_NICK_EXHAUSTED
    assert ErrorCode.from_code("NET-TLS") is ErrorCode.NET_TLS
    assert ErrorCode.from_code("XYZ-000") is None
    assert ErrorCode.IRC_BANNED.error_class is ErrorClass.FINAL
    assert len({e.code for e in ErrorCode}) == len(ErrorCode)


def test_xdcc_text_and_replies() -> None:
    assert parse_xdcc_text("xdcc send #123") == XdccSend(123)
    assert parse_xdcc_text("  XDCC SEND 5 ") == XdccSend(5)
    assert parse_xdcc_text("xdcc cancel") == XdccCancel()
    assert parse_xdcc_text("xdcc remove") == XdccRemove(None)
    assert parse_xdcc_text("xdcc send #abc") is None
    assert classify_reply("\u0002Queued\u0002: added to queue, position 12") == XdccQueued(12)
    assert classify_reply("Welcome to the channel") is None


def test_size_format() -> None:
    assert human_size(512) == "512 B"
    assert human_size(1024) == "1.0 KB"
    assert human_size(1_572_864) == "1.5 MB"
    assert human_size(5_368_709_120) == "5.0 GB"


def test_rate_limiter_allows_burst_then_spaces() -> None:
    now = [0]
    lim = SendRateLimiter(lambda: now[0], burst=3, interval_ms=1000)
    assert [lim.reserve() for _ in range(3)] == [0, 0, 0]
    assert lim.reserve() == 1000
    now[0] = 5_000
    assert lim.reserve() == 0


def test_masker_hides_credentials_in_wire_text() -> None:
    def masked(line: str) -> str:
        msg = parser.parse(line)
        assert msg is not None
        return mask_line(msg)

    assert masked("PASS hunter2") == "PASS ****"
    assert masked("JOIN #p s3cret") == "JOIN #p ****"
    assert masked("MODE #c +k s3cret") == "MODE #c +k ****"
    assert masked("PRIVMSG NickServ :SET PASSWORD x") == "PRIVMSG NickServ :SET PASSWORD ****"
    assert masked("AUTHENTICATE PLAIN") == "AUTHENTICATE PLAIN"
    assert masked("JOIN #pubblico") == "JOIN #pubblico"


# ------------------------------------------------------------------- XdccTest


def test_pasted_commands() -> None:
    assert parse_xdcc_command("/msg Bot xdcc send #12") == XdccCommand("Bot", (12,))
    assert parse_xdcc_command("  /MSG My|Bot-01 XDCC GET 3 ") == XdccCommand("My|Bot-01", (3,))
    assert parse_xdcc_command("/ctcp Bot xdcc send 5") == XdccCommand("Bot", (5,))
    assert parse_xdcc_command("Bot xdcc send #5") == XdccCommand("Bot", (5,))
    assert parse_xdcc_command("/msg [Bot] xdcc batch 3,7,12-15") == XdccCommand("[Bot]", (3, 7, 12, 13, 14, 15))
    assert parse_xdcc_command("/msg Bot xdcc send 1,2") is None, "send with more than one pack"
    assert parse_xdcc_command("/msg 1Bot xdcc send 1") is None
    assert parse_xdcc_command("/msg Bot xdcc list") is None
    assert parse_xdcc_command("/msg Bot xdcc send #0") is None
    assert parse_xdcc_command("/join #channel") is None
    assert parse_xdcc_command("/msg Bot xdcc send 1; /quit") is None


def test_ranges() -> None:
    assert parse_range("1-3") == (1, 2, 3)
    assert parse_range("#3, #7, 3") == (3, 7)
    assert parse_range("5-2") is None
    assert parse_range("1,,2") is None
    assert parse_range("1-100") is None
    assert parse_range("a") is None
    cmd = parse_xdcc_command("Bot xdcc send 4")
    assert cmd is not None
    (pack,) = cmd.packs
    assert parse_xdcc_text(f"xdcc send #{pack}") == XdccSend(4)


# -------------------------------------------------------------- LogMaskerTest


def test_nick_channel_file_ip_and_credentials_are_masked() -> None:
    m = LogMasker(known_secrets=["hunter22"])
    m.known_nick("velaUser42")
    offer = m.mask(
        ':Bot|Films!bot@203.0.113.9 PRIVMSG velaUser42 :DCC SEND "Il Film 2024.mkv" 3405803785 5000 734003200'
    )
    assert offer == ":<nick2>!<user>@<host> PRIVMSG <nick1> :DCC SEND <file1> <ip> 5000 734003200"
    assert m.mask("JOIN #film-ita") == "JOIN <chan1>"
    # Same channel, same placeholder; same bot in free text.
    assert m.mask("PRIVMSG Bot|Films :xdcc send #12") == "PRIVMSG <nick2> :xdcc send #12"
    assert m.mask("PART #FILM-ITA :bye") == "PART <chan1> :bye"
    assert (
        m.mask('PRIVMSG Bot|Films :DCC RESUME "Il Film 2024.mkv" 5000 1000')
        == "PRIVMSG <nick2> :DCC RESUME <file1> 5000 1000"
    )
    assert m.mask("PASS :hunter22") == "PASS ***"
    assert m.mask("PRIVMSG NickServ :IDENTIFY s3cret") == "PRIVMSG NickServ :IDENTIFY ***"
    assert m.mask("AUTHENTICATE dmVsYQBzM2NyZXQ=") == "AUTHENTICATE ***"
    free = m.mask("error towards 198.51.100.7 with password hunter22")
    assert "198.51.100.7" not in free
    assert "hunter22" not in free
    assert "<ip>" in free


def test_own_nick_and_server_prefix_are_masked() -> None:
    """User's nick in NICK/MODE/numerics and server prefix (found in a real export on an emulator)."""
    m = LogMasker()
    lines = [
        "NICK u4022cbd",
        "MODE u4022cbd +i",
        ":irc.example.net 001 u4022cbd :Welcome to the network u4022cbd",
        ":Bot!b@198.51.100.7 PRIVMSG u4022cbd :VERSION",
    ]
    for line in lines:
        m.learn(line)
    out = [m.mask(line) for line in lines]
    for o in out:
        assert "u4022cbd" not in o, o
    assert "irc.example.net" not in out[2]
    assert out[2].startswith(":<server1> 001 <nick1>"), out[2]
    assert out[1] == "MODE <nick1> +i"


# ------------------------------------------------------- VerificationPathTest

_explainer = CommandExplainer()


def _topic_of(line: str, direction: Direction) -> LearnTopic | None:
    msg = parser.parse(line)
    assert msg is not None
    return _explainer.explain(msg, direction, "me").topic


def test_eight_steps_cover_the_main_cards() -> None:
    assert len(verification.STEPS) == 8
    assert not any(t.security for t in verification.STEPS)


def test_steps_are_completed_only_by_the_real_action() -> None:
    join = _topic_of("JOIN #test", Direction.OUT)
    # The automatic JOIN does not count: the step asks to send it from the console.
    assert not verification.satisfies(LearnTopic.JOIN, Direction.OUT, join, "autojoin")
    assert verification.satisfies(LearnTopic.JOIN, Direction.OUT, join, "console")

    pong = _topic_of("PONG :irc.example.net", Direction.OUT)
    assert verification.satisfies(LearnTopic.PING_PONG, Direction.OUT, pong, None)
    ping = _topic_of("PING :irc.example.net", Direction.IN)
    assert not verification.satisfies(LearnTopic.PING_PONG, Direction.IN, ping, None)

    offer = _topic_of(":Bot!b@h PRIVMSG me :\u0001DCC SEND f.mkv 3232235777 5000 1000\u0001", Direction.IN)
    assert verification.newly_completed(set(), Direction.IN, offer, None) == {LearnTopic.DCC_SEND}
    assert not verification.newly_completed({LearnTopic.DCC_SEND}, Direction.IN, offer, None)

    notice = _topic_of(":irc.example.net NOTICE me :*** Looking up your hostname", Direction.IN)
    assert verification.satisfies(LearnTopic.NOTICE, Direction.IN, notice, None)
