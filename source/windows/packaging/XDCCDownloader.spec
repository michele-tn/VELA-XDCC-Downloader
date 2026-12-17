# PyInstaller 6.22 spec for VELA — XDCC Downloader (Windows x64, --onedir, no console).
# Usage (from windows/):  .venv\Scripts\python.exe -m PyInstaller --noconfirm packaging\XDCCDownloader.spec
# First, if the icon is missing: .venv\Scripts\python.exe packaging\make_ico.py
from pathlib import Path

ROOT = Path(SPECPATH).parent  # noqa: F821 - SPECPATH is defined by PyInstaller
SRC = ROOT / "src"

datas = [
    (str(SRC / "vela" / "i18n" / "it.json"), "vela/i18n"),
    (str(SRC / "vela" / "i18n" / "en.json"), "vela/i18n"),
    (str(SRC / "vela" / "i18n" / "de.json"), "vela/i18n"),
    (str(SRC / "vela" / "i18n" / "windows_extra.json"), "vela/i18n"),
    (str(SRC / "vela" / "ui" / "tokens.qss"), "vela/ui"),
]

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(SRC)],
    datas=datas,
    hiddenimports=["keyring.backends.Windows"],
    excludes=["tkinter", "unittest", "pytest", "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="XDCCDownloader",
    console=False,
    icon=str(ROOT / "packaging" / "app.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="XDCCDownloader", upx=False)  # noqa: F821
