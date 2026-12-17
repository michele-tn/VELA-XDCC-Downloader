package it.vela.xdcc.irc

/**
 * Masking for log export:
 * nicks, user/host, channels, file names, IP addresses and credentials are
 * replaced by stable placeholders (`<nick1>`, `<chan2>`, `<file1>`…),
 * so the log stays readable (you can tell it is the same bot) without revealing
 * who, where and what. Credentials are never exported: even if a
 * line escaped the panel's masking, they are stripped here.
 */
class LogMasker(knownSecrets: Collection<String> = emptyList()) {
    private val maps = HashMap<String, LinkedHashMap<String, String>>()
    private val secrets = knownSecrets.filter { it.length >= 3 }.sortedByDescending { it.length }

    private fun token(kind: String, value: String): String {
        val m = maps.getOrPut(kind) { LinkedHashMap() }
        return m.getOrPut(value.lowercase()) { "<$kind${m.size + 1}>" }
    }

    /** Known nicks, channels and files (e.g. from downloads) are registered first, for consistent masking. */
    fun knownNick(n: String) { if (n.isNotBlank()) token("nick", n) }
    fun knownFile(f: String) { if (f.isNotBlank()) token("file", f) }
    fun knownServer(h: String) { if (h.isNotBlank()) token("server", h) }

    /**
     * First pass: learns the user's nick from `NICK x` (sent) and from the
     * recipient of `001` (RFC 2812 §5.1), which appear as a plain
     * parameter and would otherwise stay in the clear (verified on emulator).
     */
    fun learn(line: String) {
        OWN_NICK.find(line)?.let { m -> knownNick(m.groupValues[1].ifEmpty { m.groupValues[2] }) }
    }

    fun mask(line: String): String {
        var s = line
        for (secret in secrets) s = s.replace(secret, "***", ignoreCase = true)
        // Credentials: arguments of PASS, AUTHENTICATE, NickServ IDENTIFY/REGISTER, OPER.
        s = CREDENTIALS.replace(s) { m -> m.groupValues[1] + "***" }
        // DCC: file name (also quoted), integer IP/IPv4/IPv6, port left in place (it does not identify).
        s = DCC.replace(s) { m ->
            val name = m.groupValues[2].ifEmpty { m.groupValues[3] }
            m.groupValues[1] + token("file", name) + " " + "<ip>"
        }
        s = DCC_RESUME.replace(s) { m -> m.groupValues[1] + token("file", m.groupValues[2].ifEmpty { m.groupValues[3] }) }
        // Prefix :nick!user@host.
        // Without !user@host and with a dot it is a server name (RFC 2812 §2.3.1: servername / nickname).
        s = PREFIX.replace(s) { m ->
            val name = m.groupValues[1]
            when {
                m.groupValues[2].isNotEmpty() -> ":" + token("nick", name) + "!<user>@<host>"
                '.' in name -> ":" + token("server", name)
                else -> ":" + token("nick", name)
            }
        }
        s = CHANNEL.replace(s) { m -> m.groupValues[1] + token("chan", m.groupValues[2]) }
        s = IPV4.replace(s, "<ip>")
        // Known nicks and files appearing in free text.
        for ((kind, map) in maps) {
            if (kind == "chan") continue
            for ((value, tok) in map.entries.sortedByDescending { it.key.length }) {
                if (value.length >= 3) s = s.replace(value, tok, ignoreCase = true)
            }
        }
        return s
    }

    private companion object {
        val CREDENTIALS = Regex("""(?i)(\b(?:PASS|AUTHENTICATE|OPER\s+\S+)\s+|\b(?:IDENTIFY|REGISTER|GHOST\s+\S+)\s+):?\S.*$""")
        val DCC = Regex("""(?i)(DCC\s+SEND\s+)(?:"([^"]+)"|(\S+))\s+\S+""")
        val DCC_RESUME = Regex("""(?i)(DCC\s+(?:RESUME|ACCEPT)\s+)(?:"([^"]+)"|(\S+))""")
        // Only at the start of the line: a trailing ":DCC ..." is not a prefix (RFC 2812 §2.3.1).
        val PREFIX = Regex("""^:([^\s!@:]+)(?:(!\S*@\S+)|(?=\s))""")
        // "#12" is an XDCC pack number, not a channel: purely numeric names are excluded.
        val CHANNEL = Regex("""(^|[\s:,])([#&](?![0-9]+(?:[\s,]|$))[^\s,:\u0007]{1,50})""")
        val OWN_NICK = Regex("""^(?:NICK\s+:?(\S+)|:\S+\s+001\s+(\S+))""")
        val IPV4 = Regex("""\b(?:\d{1,3}\.){3}\d{1,3}\b""")
    }
}
