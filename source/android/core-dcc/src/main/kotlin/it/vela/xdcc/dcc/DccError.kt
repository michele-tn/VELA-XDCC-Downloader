package it.vela.xdcc.dcc

/** Error class (CONTRACTS §8): retryable, final, requires user action. */
enum class DccErrorClass { RETRYABLE, FINAL, USER_ACTION }

/**
 * Stable `AREA-NNN` codes of the DCC/filesystem area. User-facing texts
 * derive from the code through a localized table (`err_<code>`).
 */
enum class DccError(val code: String, val errorClass: DccErrorClass) {
    BLOCKED_HOST("DCC-BLOCKED", DccErrorClass.USER_ACTION),
    BAD_PORT("DCC-PORT", DccErrorClass.FINAL),
    BAD_SIZE("DCC-SIZE", DccErrorClass.FINAL),
    UNEXPECTED_SENDER("DCC-UNEXPECTED", DccErrorClass.USER_ACTION),
    PASSIVE_UNSUPPORTED("DCC-PASSIVE", DccErrorClass.FINAL),
    /** Passive DCC: the local address is not reachable from the Internet (NAT/CGNAT) or the bot did not connect. */
    NAT("DCC-NAT", DccErrorClass.USER_ACTION),
    /** Passive DCC: no free port in the configured range. */
    LISTEN("DCC-LISTEN", DccErrorClass.RETRYABLE),
    CONNECT("DCC-CONNECT", DccErrorClass.RETRYABLE),
    TIMEOUT("DCC-TIMEOUT", DccErrorClass.RETRYABLE),
    CLOSED("DCC-CLOSED", DccErrorClass.RETRYABLE),
    SIZE_MISMATCH("DCC-MISMATCH", DccErrorClass.RETRYABLE),
    OFFER_TIMEOUT("DCC-NOOFFER", DccErrorClass.RETRYABLE),
    INVALID_PACK("XDCC-INVALID", DccErrorClass.FINAL),
    RESUME_REJECTED("DCC-RESUME", DccErrorClass.USER_ACTION),
    NO_SPACE("FS-NOSPACE", DccErrorClass.USER_ACTION),
    NO_DESTINATION("FS-NODEST", DccErrorClass.USER_ACTION),
    WRITE("FS-WRITE", DccErrorClass.USER_ACTION),
}
