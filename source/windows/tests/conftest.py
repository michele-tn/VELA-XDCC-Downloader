"""Common test configuration: path of the fixtures shared with Android (CONTRACTS §10)."""

import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def load_cases(name: str) -> list[dict[str, Any]]:
    """Cases of a shared fixture file (`id`, `input`, `expected`, `note`)."""
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = data["cases"] if isinstance(data, dict) else data
    return cases
