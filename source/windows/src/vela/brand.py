"""Single branding constant (same as `Brand.kt` on Android)."""

from vela import __version__

NAME = "VELA"
FULL_NAME = "VELA — XDCC Downloader"


def version_reply() -> str:
    """Minimal reply to CTCP VERSION (CONTRACTS §15: no system details)."""
    return f"{NAME} {__version__}"
