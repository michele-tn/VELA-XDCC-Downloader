"""Fixtures shared with Android (CONTRACTS §10): `irc_parse.json` and `explainer.json`.

Same assertions as `IrcParseFixtureTest.kt` and `ExplainerFixtureTest.kt`:
a case that passes on Kotlin and fails here is a blocking bug.
"""

from typing import Any

import pytest

from conftest import load_cases
from vela import i18n
from vela.core_irc import ctcp, parser
from vela.core_irc.ctcp import CtcpMessage
from vela.core_irc.explainer import CommandExplainer, Direction, ExplainField, LearnTopic
from vela.core_irc.message import IrcMessage

PARSE_CASES = load_cases("irc_parse.json")
EXPLAIN_CASES = load_cases("explainer.json")
_explainer = CommandExplainer()


@pytest.mark.parametrize("case", PARSE_CASES, ids=[c["id"] for c in PARSE_CASES])
def test_irc_parse_fixture(case: dict[str, Any]) -> None:
    cid = case["id"]
    got = parser.parse(case["input"])
    exp = case["expected"]
    if exp is None:
        assert got is None, cid
        return
    assert got is not None, f"{cid}: expected a message"
    assert got.command == exp["command"], cid
    assert list(got.params) == exp["params"], cid
    assert dict(got.tags) == exp["tags"], cid
    if exp["prefix"] is None:
        assert got.prefix is None, cid
    else:
        assert got.prefix is not None, f"{cid}: expected a prefix"
        assert got.prefix.nick == exp["prefix"]["nick"], cid
        assert got.prefix.user == exp["prefix"].get("user"), cid
        assert got.prefix.host == exp["prefix"].get("host"), cid


@pytest.mark.parametrize("case", EXPLAIN_CASES, ids=[c["id"] for c in EXPLAIN_CASES])
def test_explainer_fixture(case: dict[str, Any]) -> None:
    cid = case["id"]
    inp = case["input"]
    e = case["expected"]
    msg = parser.parse(inp["raw"])
    assert msg is not None, f"{cid}: line not parseable"
    got = _explainer.explain(msg, Direction[inp["direction"]], inp.get("ownNick"))
    assert got.template_id == e["templateId"], cid
    assert dict(got.args) == e["args"], cid
    assert (got.topic.name if got.topic else None) == e["topic"], cid
    assert got.severity.name == e["severity"], cid
    assert got.masked_raw == e["maskedRaw"], cid
    if "fields" in e:
        expected = [ExplainField(f[0], f[1], f[2]) for f in e["fields"]]
        assert list(got.fields) == expected, cid


def test_explainer_fixtures_cover_all_main_topics() -> None:
    """The 8 main cards must all be reachable from at least one real case."""
    seen: set[LearnTopic] = set()
    for case in EXPLAIN_CASES:
        msg = parser.parse(case["input"]["raw"])
        assert msg is not None
        got = _explainer.explain(msg, Direction[case["input"]["direction"]], case["input"].get("ownNick"))
        if got.topic is not None:
            seen.add(got.topic)
    main = {t for t in LearnTopic if not t.security}
    assert main <= seen, f"cards not covered: {main - seen}"


def test_every_fixture_template_has_localized_text_with_known_placeholders() -> None:
    """Every template id produced exists in the it/en/de tables (key = id with dots replaced by `_`)."""
    for case in EXPLAIN_CASES:
        msg = parser.parse(case["input"]["raw"])
        assert msg is not None
        got = _explainer.explain(msg, Direction[case["input"]["direction"]], case["input"].get("ownNick"))
        key = got.template_id.replace(".", "_")
        for lang in i18n.LANGUAGES:
            text = i18n.fill(i18n.raw(key, lang), dict(got.args))
            assert "{" not in text, f"{case['id']} [{lang}]: unresolved placeholder in {text!r}"


def test_secrets_never_appear_in_explanations() -> None:
    secrets = ["hunter2", "s3cret", "dmVsYQB2ZWxhAHNlY3JldA=="]
    lines = [
        "PASS hunter2",
        "JOIN #p s3cret",
        "PRIVMSG NickServ :IDENTIFY hunter2",
        "AUTHENTICATE dmVsYQB2ZWxhAHNlY3JldA==",
        "OPER admin hunter2",
        "MODE #c +k s3cret",
        "NICKSERV IDENTIFY hunter2",
        "PRIVMSG NickServ@services.example :GHOST vela hunter2",
    ]
    for line in lines:
        msg = parser.parse(line)
        assert msg is not None
        ex = _explainer.explain(msg, Direction.OUT, "vela")
        text = ex.masked_raw + ", ".join(ex.args.values()) + ", ".join(f.value for f in ex.fields)
        for s in secrets:
            assert s not in text, f"{line} exposes {s}"


def test_decode_falls_back_to_latin1() -> None:
    assert parser.decode("caffè".encode()) == "caffè"
    assert parser.decode("caffè".encode("iso-8859-1")) == "caffè"


def test_garbage_never_throws() -> None:
    for sample in [":", "@", "@ ", ": x", "@a :", "\u0000\u0001", " :x", "::::", "@;;; CMD"]:
        parser.parse(sample)


def test_ctcp_parse_and_encode() -> None:
    assert ctcp.parse("\u0001VERSION\u0001") == CtcpMessage("VERSION", "")
    assert ctcp.parse("\u0001DCC SEND a 1 2 3") == CtcpMessage("DCC", "SEND a 1 2 3")  # optional trailing 0x01
    assert ctcp.parse("hello") is None
    assert ctcp.encode("VERSION", "VELA 0.1.0") == "\u0001VERSION VELA 0.1.0\u0001"


def test_serialization_round_trip() -> None:
    assert IrcMessage.of("PRIVMSG", "Bot", "xdcc send #5").to_line() == "PRIVMSG Bot :xdcc send #5"
    assert IrcMessage.of("PONG", "token").to_line() == "PONG token"
    assert IrcMessage.of("PRIVMSG", "#c", "").to_line() == "PRIVMSG #c :"
