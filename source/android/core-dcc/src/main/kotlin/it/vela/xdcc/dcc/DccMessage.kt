package it.vela.xdcc.dcc

/** Reason why a DCC message was not accepted by the parser. */
enum class DccInvalidReason { BAD_SYNTAX, BAD_IP, BAD_PORT, BAD_SIZE, UNSUPPORTED }

/**
 * DCC messages carried via CTCP (text after the 0x01 delimiter).
 * Reference: the commonly documented DCC/CTCP specification (CTCP "DCC SEND",
 * "DCC RESUME", "DCC ACCEPT"; "reverse/passive DCC" extension with port 0 and
 * trailing token).
 */
sealed interface DccMessage {
    /** `DCC SEND <filename> <ip> <port> [<size> [<token>]]`. */
    data class Send(
        val filename: String,
        val host: DccHost,
        val port: Int,
        val size: Long?,
        val token: String?,
    ) : DccMessage {
        /** Passive/reverse offer: the bot asks us to listen. */
        val passive: Boolean get() = port == 0 && token != null
    }

    /** `DCC RESUME <filename> <port> <position> [<token>]`. */
    data class Resume(val filename: String, val port: Int, val position: Long, val token: String?) : DccMessage

    /** `DCC ACCEPT <filename> <port> <position> [<token>]`. */
    data class Accept(val filename: String, val port: Int, val position: Long, val token: String?) : DccMessage

    data class Invalid(val reason: DccInvalidReason) : DccMessage
}

object DccParser {

    /**
     * @param ctcp CTCP text without the 0x01 delimiters, e.g. `DCC SEND "a b.mkv" 3405803786 5000 1024`.
     * @return null if the text is not a CTCP DCC.
     */
    fun parse(ctcp: String): DccMessage? {
        val text = ctcp.trim()
        val firstSpace = text.indexOf(' ')
        if (firstSpace < 0 || !text.substring(0, firstSpace).equals("DCC", ignoreCase = true)) return null
        val rest = text.substring(firstSpace + 1).trimStart()
        val typeEnd = rest.indexOf(' ').let { if (it < 0) rest.length else it }
        val type = rest.substring(0, typeEnd).uppercase()
        val args = rest.substring(typeEnd).trim()
        return when (type) {
            "SEND" -> parseSend(args)
            "RESUME", "ACCEPT" -> parseResumeAccept(type, args)
            else -> DccMessage.Invalid(DccInvalidReason.UNSUPPORTED)
        }
    }

    /** Separates the file name (possibly quoted) from the following numeric fields. */
    private fun splitFilename(args: String): Pair<String, List<String>>? {
        if (args.startsWith("\"")) {
            val close = args.indexOf('"', 1)
            if (close < 0) return null
            val name = args.substring(1, close)
            val tail = args.substring(close + 1).trim()
            return name to if (tail.isEmpty()) emptyList() else tail.split(Regex(" +"))
        }
        return null
    }

    private fun parseSend(args: String): DccMessage {
        val quoted = splitFilename(args)
        val filename: String
        val fields: List<String>
        if (quoted != null) {
            filename = quoted.first
            fields = quoted.second
        } else {
            if (args.startsWith("\"")) return DccMessage.Invalid(DccInvalidReason.BAD_SYNTAX)
            val tokens = args.split(Regex(" +")).filter { it.isNotEmpty() }
            // Unquoted name: real variants with spaces. Fields are read from the right:
            // [name...] ip port [size [token]]. The longest reading is chosen
            // in which the IP field is a valid address.
            // The form without size (n = 2) is allowed only with a single-token name,
            // otherwise an out-of-range IP would be "absorbed" into the name.
            if (tokens.size < 3) return DccMessage.Invalid(DccInvalidReason.BAD_SYNTAX)
            val candidates = buildList {
                if (tokens.size >= 5) add(4)
                if (tokens.size >= 4) add(3)
                if (tokens.size == 3) add(2)
            }
            val split = candidates.firstOrNull { n ->
                IpCodec.parse(tokens[tokens.size - n]) != null &&
                    parsePort(tokens[tokens.size - n + 1]) != null &&
                    (n < 3 || parseNonNegativeLong(tokens[tokens.size - n + 2]) != null)
            }
            if (split == null) {
                val n = candidates.last()
                val reason = when {
                    IpCodec.parse(tokens[tokens.size - n]) == null -> DccInvalidReason.BAD_IP
                    parsePort(tokens[tokens.size - n + 1]) == null -> DccInvalidReason.BAD_PORT
                    else -> DccInvalidReason.BAD_SIZE
                }
                return DccMessage.Invalid(reason)
            }
            filename = tokens.subList(0, tokens.size - split).joinToString(" ")
            fields = tokens.subList(tokens.size - split, tokens.size)
        }
        if (filename.isEmpty() || fields.size < 2 || fields.size > 4) {
            return DccMessage.Invalid(DccInvalidReason.BAD_SYNTAX)
        }
        val host = IpCodec.parse(fields[0]) ?: return DccMessage.Invalid(DccInvalidReason.BAD_IP)
        val port = parsePort(fields[1]) ?: return DccMessage.Invalid(DccInvalidReason.BAD_PORT)
        val size = if (fields.size >= 3) {
            parseNonNegativeLong(fields[2]) ?: return DccMessage.Invalid(DccInvalidReason.BAD_SIZE)
        } else null
        val token = fields.getOrNull(3)
        if (port == 0 && token == null) return DccMessage.Invalid(DccInvalidReason.BAD_PORT)
        return DccMessage.Send(filename, host, port, size, token)
    }

    private fun parseResumeAccept(type: String, args: String): DccMessage {
        val quoted = splitFilename(args)
        val filename: String
        val fields: List<String>
        if (quoted != null) {
            filename = quoted.first
            fields = quoted.second
        } else {
            val tokens = args.split(Regex(" +")).filter { it.isNotEmpty() }
            // RESUME/ACCEPT: [name...] port position [token]. With 4+ tokens and a
            // non-numeric last one, the last is the passive token.
            val withToken = tokens.size >= 4 && tokens.last().toLongOrNull() == null
            val n = if (withToken) 3 else 2
            if (tokens.size < n + 1) return DccMessage.Invalid(DccInvalidReason.BAD_SYNTAX)
            filename = tokens.subList(0, tokens.size - n).joinToString(" ")
            fields = tokens.subList(tokens.size - n, tokens.size)
        }
        if (filename.isEmpty() || fields.size !in 2..3) return DccMessage.Invalid(DccInvalidReason.BAD_SYNTAX)
        val port = parsePort(fields[0]) ?: return DccMessage.Invalid(DccInvalidReason.BAD_PORT)
        val position = parseNonNegativeLong(fields[1]) ?: return DccMessage.Invalid(DccInvalidReason.BAD_SIZE)
        val token = fields.getOrNull(2)
        return if (type == "RESUME") DccMessage.Resume(filename, port, position, token)
        else DccMessage.Accept(filename, port, position, token)
    }

    private fun parsePort(s: String): Int? {
        if (s.isEmpty() || s.length > 5 || !s.all { it in '0'..'9' }) return null
        val p = s.toInt()
        return if (p in 0..65535) p else null
    }

    private fun parseNonNegativeLong(s: String): Long? {
        if (s.isEmpty() || s.length > 19 || !s.all { it in '0'..'9' }) return null
        return s.toLongOrNull()
    }
}
