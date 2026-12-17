package it.vela.xdcc.irc

/** XDCC request text sent to the bot in a PRIVMSG (`xdcc send #n`, `xdcc cancel`, `xdcc remove`). */
sealed interface XdccText {
    data class Send(val pack: Int) : XdccText
    data object Cancel : XdccText
    data class Remove(val pack: Int?) : XdccText

    companion object {
        private val send = Regex("""^\s*xdcc\s+send\s+#?(\d{1,6})\s*$""", RegexOption.IGNORE_CASE)
        private val cancel = Regex("""^\s*xdcc\s+cancel\s*$""", RegexOption.IGNORE_CASE)
        private val remove = Regex("""^\s*xdcc\s+remove(?:\s+#?(\d{1,6}))?\s*$""", RegexOption.IGNORE_CASE)

        fun parse(text: String): XdccText? {
            send.matchEntire(text)?.let { return Send(it.groupValues[1].toInt()) }
            if (cancel.matches(text)) return Cancel
            remove.matchEntire(text)?.let { return Remove(it.groupValues[1].toIntOrNull()) }
            return null
        }
    }
}

/** Outcome recognized in a bot NOTICE. */
sealed interface XdccReply {
    data class Queued(val position: Int?) : XdccReply
    data object InvalidPack : XdccReply
    data object AlreadyQueued : XdccReply
    data object Sending : XdccReply
}

/**
 * Tolerant classifier of bot replies. Texts vary between
 * bot implementations: conservative (English) keywords are used and,
 * if nothing matches, null is returned (the UI shows the original
 * text, without invented interpretations). The covered formats are
 * declared in the `explainer.json` fixtures as typical variants.
 */
object XdccReplyClassifier {
    private val position = Regex("""position\s*#?\s*(\d+)""", RegexOption.IGNORE_CASE)

    fun classify(text: String): XdccReply? {
        val t = stripFormatting(text).lowercase()
        return when {
            t.contains("invalid pack") -> XdccReply.InvalidPack
            t.contains("already") && (t.contains("queue") || t.contains("requested")) -> XdccReply.AlreadyQueued
            t.contains("queue") && (t.contains("added") || t.contains("position")) ->
                XdccReply.Queued(position.find(t)?.groupValues?.get(1)?.toIntOrNull())
            t.contains("sending you pack") -> XdccReply.Sending
            else -> null
        }
    }

    /** Strips mIRC formatting codes (bold 0x02, colour 0x03 + digits, reset 0x0F, reverse 0x16, underline 0x1F). */
    fun stripFormatting(s: String): String =
        s.replace(Regex("""\u0003(\d{1,2}(,\d{1,2})?)?"""), "").replace(Regex("[\u0002\u000F\u0016\u001D\u001F]"), "")
}

/** XDCC command recognized from text pasted by the user. */
data class XdccCommand(val bot: String, val packs: List<Int>)

/**
 * Parser of the pasted XDCC command. Accepted forms, case-insensitive:
 * `/msg Bot xdcc send #12`, `/msg Bot xdcc get 12`, `/ctcp Bot xdcc send 12`,
 * `Bot xdcc send #12`, `/msg Bot xdcc batch 3,7,12-15`.
 * The bot nick is validated with the rules of RFC 2812 §2.3.1 (plus `|`
 * and `-`, commonly allowed); nothing else is executed or sent.
 */
object Xdcc {
    const val MAX_PACKS = 50
    private val nick = Regex("""[A-Za-z\[\]\\`_^{|}][A-Za-z0-9\[\]\\`_^{|}\-]{0,63}""")
    private val cmd = Regex(
        """^\s*(?:/(?:msg|ctcp|privmsg)\s+)?(${nick.pattern})\s+:?xdcc\s+(send|get|batch)\s+(.+?)\s*$""",
        RegexOption.IGNORE_CASE,
    )

    fun parse(text: String): XdccCommand? {
        val m = cmd.matchEntire(text.trim()) ?: return null
        val packs = parseRange(m.groupValues[3]) ?: return null
        val isBatch = m.groupValues[2].equals("batch", ignoreCase = true)
        if (!isBatch && packs.size != 1) return null
        return XdccCommand(m.groupValues[1], packs)
    }

    /**
     * List/ranges of packs "3,7,12-15" (also with `#`); null if
     * invalid, empty, reversed or beyond [MAX_PACKS] packs.
     */
    fun parseRange(text: String): List<Int>? {
        val out = LinkedHashSet<Int>()
        for (part in text.split(',')) {
            val p = part.trim().removePrefix("#").trim()
            if (p.isEmpty()) return null
            val dash = p.indexOf('-')
            if (dash < 0) {
                out += p.toPositiveInt() ?: return null
            } else {
                val a = p.substring(0, dash).trim().removePrefix("#").toPositiveInt() ?: return null
                val b = p.substring(dash + 1).trim().removePrefix("#").toPositiveInt() ?: return null
                if (b < a || b - a >= MAX_PACKS) return null
                for (n in a..b) out += n
            }
            if (out.size > MAX_PACKS) return null
        }
        return out.toList().takeIf { it.isNotEmpty() }
    }

    private fun String.toPositiveInt(): Int? = toIntOrNull()?.takeIf { it in 1..999_999 }
}
