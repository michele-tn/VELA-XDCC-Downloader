"""Stable `AREA-NNN` error codes of the IRC engine (CONTRACTS §8)."""

from __future__ import annotations

import enum


class ErrorClass(enum.Enum):
    """Mandatory error classification (CONTRACTS §8)."""

    RETRYABLE = "RETRYABLE"
    FINAL = "FINAL"
    USER_ACTION = "USER_ACTION"


class ErrorCode(enum.Enum):
    """Codes used in logs, command panel and user messages.

    The UI derives the text from the code through a localized table; never
    raw exceptions on screen.
    """

    NET_CONNECT = ("NET-CONNECT", ErrorClass.RETRYABLE)
    NET_TIMEOUT = ("NET-TIMEOUT", ErrorClass.RETRYABLE)
    NET_CLOSED = ("NET-CLOSED", ErrorClass.RETRYABLE)
    NET_TLS = ("NET-TLS", ErrorClass.USER_ACTION)
    NET_DNS = ("NET-DNS", ErrorClass.RETRYABLE)
    IRC_NICK_EXHAUSTED = ("IRC-433", ErrorClass.USER_ACTION)
    IRC_SASL = ("IRC-904", ErrorClass.USER_ACTION)
    IRC_BANNED = ("IRC-465", ErrorClass.FINAL)
    IRC_THROTTLED = ("IRC-439", ErrorClass.RETRYABLE)
    IRC_SERVER_ERROR = ("IRC-ERROR", ErrorClass.RETRYABLE)

    @property
    def code(self) -> str:
        code: str = self.value[0]
        return code

    @property
    def error_class(self) -> ErrorClass:
        cls: ErrorClass = self.value[1]
        return cls

    @staticmethod
    def from_code(code: str) -> ErrorCode | None:
        for e in ErrorCode:
            if e.code == code:
                return e
        return None
