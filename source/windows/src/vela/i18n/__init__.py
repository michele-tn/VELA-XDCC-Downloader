"""Localized texts (it/en/de) generated from the Android resources by `tools/gen_strings.py`,
plus the few Windows-only texts from `windows_extra.json` (keys `win_*`).

Strings use the Android formats (`%1$s`, `%2$d`, `%s`, `%d`, `%%`) and, for the
explainer templates, `{name}` placeholders: both are interpreted here the same
way, so the two platforms show the same texts. Italian is the fallback
language, like the `values/` folder on Android.
"""

from __future__ import annotations

import json
import locale
import re
from functools import cache
from pathlib import Path
from typing import Any

LANGUAGES = ("it", "en", "de")
FALLBACK = "it"
_DIR = Path(__file__).resolve().parent
_FORMAT = re.compile(r"%(?:(\d+)\$)?([sd%])")
_PLACEHOLDER = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")

_current = FALLBACK


@cache
def _table(lang: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((_DIR / f"{lang}.json").read_text(encoding="utf-8"))
    # Windows-only texts (tray, folders, closing), `win_*` keys: never clash with the Android ones.
    extra: dict[str, dict[str, str]] = json.loads((_DIR / "windows_extra.json").read_text(encoding="utf-8"))
    clash = set(extra[lang]) & set(data["strings"])
    if clash:
        raise ValueError(f"Windows keys already present in the Android resources: {sorted(clash)}")
    data["strings"] = {**data["strings"], **extra[lang]}
    return data


def system_language() -> str:
    """System language if supported, otherwise English (like Android with an untranslated language)."""
    try:
        name = locale.getlocale()[0] or ""
    except ValueError:
        name = ""
    low = name.lower()
    for lang, markers in (("it", ("it", "italian")), ("de", ("de", "german")), ("en", ("en", "english"))):
        if any(low.startswith(m) for m in markers):
            return lang
    return "en"


def set_language(lang: str) -> None:
    """Set the current language: "SYSTEM" or one of LANGUAGES."""
    global _current  # noqa: PLW0603 - intentional module state: the interface language
    _current = system_language() if lang.upper() == "SYSTEM" else lang.lower()
    if _current not in LANGUAGES:
        _current = FALLBACK


def current_language() -> str:
    return _current


def has(key: str, lang: str | None = None) -> bool:
    return key in _table(lang or _current)["strings"] or key in _table(FALLBACK)["strings"]


def raw(key: str, lang: str | None = None) -> str:
    """Unformatted text; KeyError if the key does not exist even in Italian."""
    table = _table(lang or _current)["strings"]
    if key in table:
        text: str = table[key]
        return text
    fallback: str = _table(FALLBACK)["strings"][key]
    return fallback


def android_format(template: str, *args: object) -> str:
    """Apply `%1$s`/`%d`/`%s`/`%%` the way Android's `String.format` does for resources."""
    seq = iter(range(len(args)))

    def repl(m: re.Match[str]) -> str:
        if m.group(2) == "%":
            return "%"
        idx = int(m.group(1)) - 1 if m.group(1) else next(seq)
        value = args[idx]
        return str(int(value)) if m.group(2) == "d" and isinstance(value, (int, float)) else str(value)

    return _FORMAT.sub(repl, template)


def fill(template: str, values: dict[str, str]) -> str:
    """Replace `{name}` placeholders; unknown ones stay visible, never invented."""
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def tr(key: str, *args: object) -> str:
    return android_format(raw(key), *args) if args else raw(key).replace("%%", "%")


def _quantity(lang: str, n: int) -> str:
    # CLDR rules for the supported languages (same as the categories used in the Android resources).
    if n == 1:
        return "one"
    if lang == "it" and n != 0 and n % 1_000_000 == 0:
        return "many"
    return "other"


def plural(key: str, n: int, *args: object) -> str:
    lang = _current
    table = _table(lang)["plurals"].get(key) or _table(FALLBACK)["plurals"][key]
    template = table.get(_quantity(lang, n)) or table["other"]
    return android_format(template, *args)
