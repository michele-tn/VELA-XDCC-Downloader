"""Stable error codes of the DCC/filesystem area (CONTRACTS §8).

Port of `DccError.kt`: same `AREA-NNN` codes and same error
class; user texts derive from the code through the localized table
(`err_<code>`).
"""

from __future__ import annotations

from enum import Enum


class DccErrorClass(Enum):
    """Error class (CONTRACTS §8): retryable, final, requires user action."""

    RETRYABLE = "RETRYABLE"
    FINAL = "FINAL"
    USER_ACTION = "USER_ACTION"


class DccError(Enum):
    """Stable `AREA-NNN` codes of the DCC/filesystem area, with their class."""

    BLOCKED_HOST = ("DCC-BLOCKED", DccErrorClass.USER_ACTION)
    BAD_PORT = ("DCC-PORT", DccErrorClass.FINAL)
    BAD_SIZE = ("DCC-SIZE", DccErrorClass.FINAL)
    UNEXPECTED_SENDER = ("DCC-UNEXPECTED", DccErrorClass.USER_ACTION)
    PASSIVE_UNSUPPORTED = ("DCC-PASSIVE", DccErrorClass.FINAL)
    # Passive DCC: the local address is not reachable from the Internet (NAT/CGNAT) or the bot did not connect.
    NAT = ("DCC-NAT", DccErrorClass.USER_ACTION)
    # Passive DCC: no free port in the configured range.
    LISTEN = ("DCC-LISTEN", DccErrorClass.RETRYABLE)
    CONNECT = ("DCC-CONNECT", DccErrorClass.RETRYABLE)
    TIMEOUT = ("DCC-TIMEOUT", DccErrorClass.RETRYABLE)
    CLOSED = ("DCC-CLOSED", DccErrorClass.RETRYABLE)
    SIZE_MISMATCH = ("DCC-MISMATCH", DccErrorClass.RETRYABLE)
    OFFER_TIMEOUT = ("DCC-NOOFFER", DccErrorClass.RETRYABLE)
    INVALID_PACK = ("XDCC-INVALID", DccErrorClass.FINAL)
    RESUME_REJECTED = ("DCC-RESUME", DccErrorClass.USER_ACTION)
    NO_SPACE = ("FS-NOSPACE", DccErrorClass.USER_ACTION)
    NO_DESTINATION = ("FS-NODEST", DccErrorClass.USER_ACTION)
    WRITE = ("FS-WRITE", DccErrorClass.USER_ACTION)

    def __init__(self, code: str, error_class: DccErrorClass) -> None:
        self.code = code
        self.error_class = error_class
