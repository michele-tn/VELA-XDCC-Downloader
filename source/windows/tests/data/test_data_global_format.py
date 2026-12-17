"""Shared fixtures of the VELA Global Index v1 format (M6_DESIGN §2)."""

from typing import Any

import pytest

from conftest import load_cases
from vela.data.global_index import GlobalFormatError, decode_bytes, parse_data, parse_manifest

CASES = load_cases("global_format.json")


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_global_format_fixture(case: dict[str, Any]) -> None:
    inp, exp = case["input"], case["expected"]
    if not exp["ok"]:
        with pytest.raises(GlobalFormatError) as err:
            if inp["kind"] == "manifest":
                parse_manifest(inp["doc"], inp["base_url"])
            else:
                parse_data(inp["doc"])
        assert err.value.code == exp["error"]
        return
    if inp["kind"] == "manifest":
        m = parse_manifest(inp["doc"], inp["base_url"])
        assert m.version == exp["version"]
        assert m.publisher == exp["publisher"]
        assert m.full.url == exp["full_url"]
        assert m.delta is not None
        assert m.delta.url == exp["delta_url"]
        assert m.delta.base_version == exp["delta_base"]
        return
    d = parse_data(inp["doc"])
    assert len(d.packs) == exp["packs"]
    assert len(d.networks) == exp["networks"]
    assert sum(len(n.channels) for n in d.networks) == exp["channels"]
    assert len(d.deletes) == exp["deletes"]
    assert d.skipped == exp["skipped"]
    if "type" in exp:
        assert d.type == exp["type"]
        assert d.base_version == exp["base_version"]
    if "first_size" in exp:
        assert d.packs[0].size == exp["first_size"]
    if "first_name_length" in exp:
        assert len(d.packs[0].name) == exp["first_name_length"]


def test_decode_gzip_and_plain() -> None:
    import gzip
    import json

    doc = {"a": [1, 2]}
    raw = json.dumps(doc).encode()
    assert decode_bytes(raw) == doc
    assert decode_bytes(gzip.compress(raw)) == doc
    with pytest.raises(GlobalFormatError) as err:
        decode_bytes(b"\x1f\x8bnot gzip")
    assert err.value.code == "IDX-FORMAT"
    with pytest.raises(GlobalFormatError):
        decode_bytes(b"not json")
