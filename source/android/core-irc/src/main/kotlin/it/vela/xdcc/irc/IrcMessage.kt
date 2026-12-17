package it.vela.xdcc.irc

/** Prefisso del messaggio (RFC 2812 §2.3.1: servername / nickname [ [ "!" user ] "@" host ]). */
data class IrcPrefix(val raw: String, val nick: String, val user: String?, val host: String?) {
    companion object {
        fun parse(raw: String): IrcPrefix {
            val bang = raw.indexOf('!')
            val at = raw.indexOf('@')
            return when {
                bang >= 0 && at > bang -> IrcPrefix(raw, raw.substring(0, bang), raw.substring(bang + 1, at), raw.substring(at + 1))
                bang >= 0 -> IrcPrefix(raw, raw.substring(0, bang), raw.substring(bang + 1), null)
                at >= 0 -> IrcPrefix(raw, raw.substring(0, at), null, raw.substring(at + 1))
                else -> IrcPrefix(raw, raw, null, null)
            }
        }
    }
}

/**
 * IRC message, already decomposed.
 * @property tags IRCv3 message tags with already "unescaped" values; a tag without a
 *   value is the empty string (IRCv3 message-tags: missing value ≡ empty).
 * @property command command normalized to upper case, or a 3-digit numeric.
 */
data class IrcMessage(
    val tags: Map<String, String>,
    val prefix: IrcPrefix?,
    val command: String,
    val params: List<String>,
    /** Original line as received (incoming messages only); null if constructed or masked. */
    val raw: String? = null,
) {
    val isNumeric: Boolean get() = command.length == 3 && command.all { it.isDigit() }

    /** Last parameter (often the "trailing" text) or null. */
    val trailing: String? get() = params.lastOrNull()

    /** Text to display: the exact line received, or the serialization of the one sent. */
    fun wireText(): String = raw ?: toLine()

    /** Serializes per RFC 2812 §2.3.1 (outgoing tags are not used by VELA). */
    fun toLine(): String = buildString {
        if (prefix != null) append(':').append(prefix.raw).append(' ')
        append(command)
        params.forEachIndexed { i, p ->
            append(' ')
            val last = i == params.lastIndex
            if (last && (p.isEmpty() || p.contains(' ') || p.startsWith(':'))) append(':')
            append(p)
        }
    }

    companion object {
        fun of(command: String, vararg params: String) = IrcMessage(emptyMap(), null, command, params.toList())
    }
}
