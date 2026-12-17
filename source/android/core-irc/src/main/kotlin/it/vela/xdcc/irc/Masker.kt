package it.vela.xdcc.irc

/**
 * Credential masking (CONTRACTS §2): server password, SASL,
 * NickServ, channel keys and OPER never appear in the panel, logs or
 * exports. Always applied before any display.
 */
object Masker {
    const val MASK = "****"

    private val nickServSecretVerbs = setOf("IDENTIFY", "REGISTER", "GHOST", "RECOVER", "RELEASE", "REGAIN", "SET")
    private val saslMechanismsOrControl = setOf("PLAIN", "EXTERNAL", "SCRAM-SHA-1", "SCRAM-SHA-256", "SCRAM-SHA-512", "+", "*")
    private val servicesTargets = setOf("NICKSERV", "NS")

    fun mask(message: IrcMessage): IrcMessage {
        val p = message.params
        val masked: List<String> = when (message.command) {
            "PASS" -> p.map { MASK }
            "AUTHENTICATE" ->
                if (p.isNotEmpty() && p[0].uppercase() !in saslMechanismsOrControl) listOf(MASK) else p
            "OPER" -> p.mapIndexed { i, v -> if (i >= 1) MASK else v }
            "JOIN" -> p.mapIndexed { i, v -> if (i >= 1) MASK else v }
            "MODE" -> maskChannelKey(p)
            "PRIVMSG", "NOTICE" ->
                if (p.size >= 2 && isServicesTarget(p[0])) listOf(p[0], maskServicesText(p[1])) else p
            "NICKSERV", "NS" -> if (p.isNotEmpty()) listOf(maskServicesText(p.joinToString(" "))) else p
            else -> p
        }
        return if (masked == p) message else message.copy(params = masked, raw = null)
    }

    fun maskLine(message: IrcMessage): String = mask(message).wireText()

    private fun isServicesTarget(target: String): Boolean =
        target.substringBefore('@').uppercase() in servicesTargets

    private fun maskServicesText(text: String): String {
        val words = text.trim().split(Regex(" +"))
        val verb = words.firstOrNull()?.uppercase() ?: return text
        if (verb !in nickServSecretVerbs || words.size < 2) return text
        return if (verb == "SET") {
            if (words.getOrNull(1)?.uppercase() == "PASSWORD") "${words[0]} ${words[1]} $MASK" else text
        } else "${words[0]} $MASK"
    }

    /** `MODE #channel +k key`: the key is a shared secret. */
    private fun maskChannelKey(p: List<String>): List<String> {
        if (p.size < 3 || !p[1].contains('k')) return p
        return p.mapIndexed { i, v -> if (i >= 2) MASK else v }
    }
}
