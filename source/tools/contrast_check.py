"""Check the WCAG 2.x contrast ratios of the pairs declared in
design_tokens.json (contrast_pairs). Formula: WCAG 2.1, definitions of
"relative luminance" and "contrast ratio".

Usage: python tools/contrast_check.py   -> prints the table, exits 1 if any pair fails.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THRESHOLD = {"text": 4.5, "large": 3.0, "gradient_text": 4.5}
GRADIENT_SAMPLES = 101


def _channel(c: int) -> float:
    s = c / 255.0
    return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4


def luminance(hex_color: str) -> float:
    v = hex_color.lstrip("#")
    r, g, b = (int(v[i : i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def ratio(fg: str, bg: str) -> float:
    a, b = sorted((luminance(fg), luminance(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def _mix(a: str, b: str, t: float) -> str:
    """Colour at fraction t of the linear sRGB gradient a -> b (per-channel interpolation, as in Qt and Compose)."""
    va, vb = a.lstrip("#"), b.lstrip("#")
    ca = [int(va[i : i + 2], 16) for i in (0, 2, 4)]
    cb = [int(vb[i : i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(ca, cb, strict=True))


def gradient_min(fg: str, start: str, end: str) -> tuple[float, float]:
    """Minimum ratio (and position 0..1) of fg text over the start -> end gradient."""
    samples = (i / (GRADIENT_SAMPLES - 1) for i in range(GRADIENT_SAMPLES))
    return min((ratio(fg, _mix(start, end, t)), t) for t in samples)


def main() -> int:
    tokens = json.loads((ROOT / "design_tokens.json").read_text(encoding="utf-8"))
    failures = 0
    print(f"{'theme':6} {'type':6} {'foreground':22} {'background':18} {'ratio':>8}  result")
    for scheme, colors in tokens["color"].items():
        for kind, pairs in tokens["contrast_pairs"].items():
            if kind.startswith("$"):
                continue
            for pair in pairs:
                if kind == "gradient_text":
                    fg, start, end = pair
                    r, at = gradient_min(colors[fg], colors[start], colors[end])
                    bg = f"{start}>{end}@{at:.0%}"
                else:
                    fg, bg = pair
                    r = ratio(colors[fg], colors[bg])
                ok = r >= THRESHOLD[kind]
                failures += 0 if ok else 1
                print(f"{scheme:6} {kind:6} {fg:22} {bg:18} {r:8.2f}  {'OK' if ok else 'FAIL'}")
    print(f"\nnon-compliant pairs: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
