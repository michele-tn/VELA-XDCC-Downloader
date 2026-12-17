"""Search parsers: fixtures shared with Android (CONTRACTS §10) and cases of `SearchParsersTest.kt`."""

from typing import Any

import pytest

from conftest import load_cases
from vela.data.search import announce_parser, file_classifier, packlist_parser, query_parser
from vela.data.search.file_classifier import FileType, Quality
from vela.data.search.packlist_parser import PacklistFormat
from vela.data.search.query_parser import QueryTerm
from vela.data.search.size_parser import parse_size

ANNOUNCE = load_cases("announce_parse.json")
QUERY = load_cases("query_parse.json")


@pytest.mark.parametrize("case", ANNOUNCE, ids=[c["id"] for c in ANNOUNCE])
def test_announce_fixture(case: dict[str, Any]) -> None:
    got = announce_parser.parse_line(case["input"]["line"])
    exp = case["expected"]
    if exp is None:
        assert got is None, case["id"]
        return
    assert got is not None, f"{case['id']}: riga non riconosciuta"
    assert got.number == exp["number"]
    assert got.name == exp["name"]
    assert got.size_bytes == exp["sizeBytes"]
    assert got.gets == exp["gets"]


@pytest.mark.parametrize("case", QUERY, ids=[c["id"] for c in QUERY])
def test_query_fixture(case: dict[str, Any]) -> None:
    q = query_parser.parse(case["input"]["query"])
    exp = case["expected"]

    def terms(key: str) -> tuple[QueryTerm, ...]:
        return tuple(QueryTerm(t["text"], t["phrase"], t["prefix"]) for t in exp[key])

    assert q.include == terms("include")
    assert q.exclude == terms("exclude")
    assert query_parser.to_match(q.include) == exp["match"]


def test_fixture_files_are_not_empty() -> None:
    assert len(ANNOUNCE) >= 5
    assert len(QUERY) >= 5


def test_fts5_match_puts_prefix_star_outside_quotes() -> None:
    q = query_parser.parse('docu* "some movie" x')
    assert query_parser.to_fts5_match(q.include) == '"docu"* "some movie" "x"'
    assert query_parser.to_match(q.include) == '"docu*" "some movie" "x"'


def test_query_terms_are_capped() -> None:
    q = query_parser.parse(" ".join(f"w{i}" for i in range(30)))
    assert len(q.include) == query_parser.MAX_TERMS


def test_classifier_detects_type_quality_language() -> None:
    t = file_classifier.classify("Some.Movie.2019.1080p.ITA.ENG.mkv")
    assert t.type is FileType.VIDEO
    assert t.quality is Quality.HD1080
    assert t.languages == {"EN", "IT"}
    assert file_classifier.classify("x.2160p.mkv").quality is Quality.UHD4K
    assert file_classifier.classify("x 720p.mp4").quality is Quality.HD720
    assert file_classifier.classify("x10800p.mkv").quality is None
    assert file_classifier.classify("track.FLAC").type is FileType.AUDIO
    assert file_classifier.classify("a.part1.rar").type is FileType.ARCHIVE
    assert file_classifier.classify("a.r01").type is FileType.ARCHIVE
    assert file_classifier.classify("book.epub").type is FileType.DOCUMENT
    assert file_classifier.classify("noext").type is FileType.OTHER
    assert file_classifier.normalize("Some.Movie_2019") == "some movie 2019"


def test_packlist_formats() -> None:
    text = "Bot packlist\n#1 2x [10M] a.mkv\nrubbish line\n#2 0x [1G] b.mkv\n"
    tr = packlist_parser.parse(text)
    assert tr.format is PacklistFormat.TEXT
    assert [p.number for p in tr.packs] == [1, 2]
    assert tr.skipped_lines == 2

    html = (
        "<html><body><table><tr><td>#3</td><td>1x</td><td>[5M]</td><td>c &amp; d.mp3</td></tr>"
        "<script>x</script></table></body></html>"
    )
    hr = packlist_parser.parse(html)
    assert hr.format is PacklistFormat.HTML
    assert [p.name for p in hr.packs] == ["c & d.mp3"]

    js = (
        '{"packs":[{"pack":"#4","name":"e.pdf","size":"2M","bot":"B"},'
        '{"number":5,"file":"f.zip","sizeBytes":123},{"name":"without number"}]}'
    )
    jr = packlist_parser.parse(js)
    assert jr.format is PacklistFormat.JSON
    assert [p.number for p in jr.packs] == [4, 5]
    assert jr.packs[0].size_bytes == 2 * 1024 * 1024
    assert jr.packs[0].bot == "B"
    assert jr.packs[1].size_bytes == 123
    assert jr.skipped_lines == 1
    assert packlist_parser.parse("{not json").packs == ()


def test_packlist_json_first_primitive_size_key_wins_like_android() -> None:
    # Like kotlinx: "sizeBytes": null is a primitive and stops the lookup in the following keys.
    r = packlist_parser.parse('[{"n": 1, "name": "a.mkv", "sizeBytes": null, "size": "1M"}]')
    assert r.packs[0].size_bytes is None
    r = packlist_parser.parse('[{"n": "+2", "name": " b.mkv ", "bytes": "3K", "gets": "7"}]')
    assert (r.packs[0].number, r.packs[0].name, r.packs[0].size_bytes, r.packs[0].gets) == (2, "b.mkv", 3072, 7)
    assert packlist_parser.parse('[{"n": "1_0", "name": "x"}]').packs == ()


def test_size_parser() -> None:
    assert parse_size("1K") == 1024
    assert parse_size("1.5 GB") == 1536 * 1024 * 1024
    assert parse_size("700") == 700
    assert parse_size("abc") is None
    assert parse_size("0M") is None
    assert parse_size("1,2GB") == int(1.2 * 1024**3)
