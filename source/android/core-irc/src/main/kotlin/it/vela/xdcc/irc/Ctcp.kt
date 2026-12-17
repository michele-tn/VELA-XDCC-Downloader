package it.vela.xdcc.irc

/**
 * CTCP: message delimited by 0x01 inside the PRIVMSG/NOTICE text.
 * Reference: CTCP specification (draft "Client-to-Client Protocol", section
 * "Message syntax"): the trailing delimiter is optional on receipt.
 */
data class CtcpMessage(val command: String, val args: String) {
    /** Full CTCP text without delimiters, e.g. `DCC SEND a.mkv 1 2 3`. */
    val body: String get() = if (args.isEmpty()) command else "$command $args"
}

object Ctcp {
    const val DELIM = '\u0001'

    fun parse(text: String): CtcpMessage? {
        if (text.isEmpty() || text[0] != DELIM) return null
        var body = text.substring(1)
        val end = body.indexOf(DELIM)
        if (end >= 0) body = body.substring(0, end)
        if (body.isBlank()) return null
        val sp = body.indexOf(' ')
        return if (sp < 0) CtcpMessage(body.uppercase(), "")
        else CtcpMessage(body.substring(0, sp).uppercase(), body.substring(sp + 1))
    }

    fun encode(command: String, args: String = ""): String =
        if (args.isEmpty()) "$DELIM$command$DELIM" else "$DELIM$command $args$DELIM"
}
