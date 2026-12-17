"""QR codes shown in the spot's end card, generated offline with segno (BSD-3-Clause).

Writes public/qr/guide.png and public/qr/repo.png (16 px per module). Dark modules on a white background with the
standard 4-module quiet zone, error correction level M: the codes stay readable when the video is
scaled down or compressed.

Usage (from promo/): python -m pip install -r tools/requirements.txt && python tools/make_qr.py
"""

from __future__ import annotations

from pathlib import Path

import segno

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "public" / "qr"

TARGETS = {
    "guide.png": "https://michele-tn.github.io/VELA-XDCC-Downloader/",
    "repo.png": "https://github.com/michele-tn/VELA-XDCC-Downloader",
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, url in TARGETS.items():
        qr = segno.make_qr(url, error="m", boost_error=False)
        qr.save(str(OUT / name), scale=16, border=4, dark="#080B17", light="#FFFFFF")
        print(f"written {OUT / name}: version {qr.version}, {qr.symbol_size(scale=1)[0]} modules, {url}")


if __name__ == "__main__":
    main()
