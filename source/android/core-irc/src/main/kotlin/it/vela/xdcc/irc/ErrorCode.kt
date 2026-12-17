package it.vela.xdcc.irc

/** Mandatory classification of errors (CONTRACTS §8). */
enum class ErrorClass { RETRYABLE, FINAL, USER_ACTION }

/**
 * Stable `AREA-NNN` error codes used in logs, the command panel and
 * user messages (the UI derives the text from the code through a localized
 * table; never raw exceptions on screen).
 */
enum class ErrorCode(val code: String, val errorClass: ErrorClass) {
    NET_CONNECT("NET-CONNECT", ErrorClass.RETRYABLE),
    NET_TIMEOUT("NET-TIMEOUT", ErrorClass.RETRYABLE),
    NET_CLOSED("NET-CLOSED", ErrorClass.RETRYABLE),
    NET_TLS("NET-TLS", ErrorClass.USER_ACTION),
    NET_DNS("NET-DNS", ErrorClass.RETRYABLE),
    IRC_NICK_EXHAUSTED("IRC-433", ErrorClass.USER_ACTION),
    IRC_SASL("IRC-904", ErrorClass.USER_ACTION),
    IRC_BANNED("IRC-465", ErrorClass.FINAL),
    IRC_THROTTLED("IRC-439", ErrorClass.RETRYABLE),
    IRC_SERVER_ERROR("IRC-ERROR", ErrorClass.RETRYABLE),
    /** LIST interrupted or timed out: partial result kept (M6_DESIGN §6). */
    IRC_LIST("IRC-LIST", ErrorClass.RETRYABLE),
    ;

    companion object {
        fun fromCode(code: String): ErrorCode? = entries.firstOrNull { it.code == code }
    }
}
