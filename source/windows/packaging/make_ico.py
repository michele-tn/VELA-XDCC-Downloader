"""Write packaging/app.ico from the icon drawn in vela.ui.icons (embedded PNGs, Vista+ ICO format).

ICO format: ICONDIR header (6 bytes), one ICONDIRENTRY (16 bytes) per
image, then the data; since Vista the images can be PNGs.
Usage (from windows/):  .venv\\Scripts\\python.exe packaging\\make_ico.py
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QGuiApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vela.ui.icons import render

SIZES = (16, 24, 32, 48, 64, 128, 256)


def png_bytes(size: int) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not render(size).save(buf, "PNG"):
        raise RuntimeError(f"PNG {size} not generated")
    buf.close()
    return bytes(data.data())


def build_ico() -> bytes:
    images = [png_bytes(s) for s in SIZES]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for size, img in zip(SIZES, images, strict=True):
        dim = 0 if size >= 256 else size  # 0 means 256 in the ICO format
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(img), offset)
        offset += len(img)
    return header + entries + b"".join(images)


def main() -> int:
    _app = QGuiApplication(sys.argv[:1])
    out = Path(__file__).resolve().parent / "app.ico"
    out.write_bytes(build_ico())
    sys.stdout.write(f"written {out} ({out.stat().st_size} bytes)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
