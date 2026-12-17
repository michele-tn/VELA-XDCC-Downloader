package it.vela.xdcc.irc

import it.vela.xdcc.dcc.DccMessage
import it.vela.xdcc.dcc.DccParser

enum class Direction { OUT, IN }

enum class Severity { INFO, ERROR, SECURITY }

/** Teaching cards: the 8 main ones plus the Security section. */
enum class LearnTopic(val security: Boolean = false) {
    NICK_USER, JOIN, PRIVMSG, NOTICE, CTCP, DCC_SEND, DCC_RESUME_ACCEPT, PING_PONG,
    MODE_INVISIBLE(true), WHOIS(true), CTCP_VERSION(true), DCC_BLOCKED(true),
    RESUME_REJECTED(true), CHANNEL_JOIN_ERRORS(true),
}

/** Decomposed field of the command; [labelId] is a translation key. */
data class ExplainField(val labelId: String, val value: String, val variable: Boolean)

/**
 * Structured, language-independent explanation: the platform
 * renders it with the localized template [templateId] and the arguments [args]
 * (real values of the session). Never free text in here.
 */
data class Explanation(
    val templateId: String,
    val args: Map<String, String>,
    val topic: LearnTopic?,
    val severity: Severity,
    val maskedRaw: String,
    val fields: List<ExplainField>,
)

/**
 * Generates the explanation of an incoming or outgoing IRC command.
 * Numeric codes: only those listed here, verified against RFC 1459 §6,
 * RFC 2812 §5 and IRCv3 sasl-3.1 (900/903/904/905/906/907); 439 is
 * treated only as "slow down", with no other
 * meaning. Every other numeric is "unknown" and shown raw.
 */
class CommandExplainer {

    fun explain(raw: IrcMessage, direction: Direction, ownNick: String?): Explanation {
        val msg = Masker.mask(raw)
        val maskedRaw = msg.wireText()
        val b = Builder(msg, maskedRaw)
        return if (direction == Direction.OUT) explainOut(msg, b) else explainIn(msg, b, ownNick)
    }

    private class Builder(val msg: IrcMessage, val maskedRaw: String) {
        fun make(
            templateId: String,
            args: Map<String, String> = emptyMap(),
            topic: LearnTopic? = null,
            severity: Severity = Severity.INFO,
            fields: List<ExplainField> = defaultFields(),
        ) = Explanation(templateId, args, topic, severity, maskedRaw, fields)

        fun defaultFields(): List<ExplainField> {
            val out = ArrayList<ExplainField>()
            msg.prefix?.let { out += ExplainField("field.from", it.nick, true) }
            out += ExplainField("field.command", msg.command, false)
            msg.params.forEachIndexed { i, p ->
                val isText = i == msg.params.lastIndex && msg.params.size > 1 &&
                    msg.command in setOf("PRIVMSG", "NOTICE", "QUIT", "PART", "USER", "ERROR")
                val label = when {
                    isText -> "field.text"
                    i == 0 && msg.command in setOf("PRIVMSG", "NOTICE", "WHOIS", "MODE") -> "field.target"
                    i == 0 && msg.command in setOf("JOIN", "PART") -> "field.channel"
                    else -> "field.param"
                }
                out += ExplainField(label, p, true)
            }
            return out
        }
    }

    // ---------------------------------------------------------------- outgoing

    private fun explainOut(m: IrcMessage, b: Builder): Explanation {
        val p = m.params
        return when (m.command) {
            "NICK" -> b.make("explain.nick.out", mapOf("nick" to p.getOrElse(0) { "" }), LearnTopic.NICK_USER)
            "USER" -> b.make(
                "explain.user.out",
                mapOf("user" to p.getOrElse(0) { "" }, "realname" to p.lastOrNull().orEmpty()),
                LearnTopic.NICK_USER,
            )
            "PASS" -> b.make("explain.pass.out", topic = LearnTopic.NICK_USER)
            "CAP" -> explainCapOut(p, b)
            "AUTHENTICATE" -> b.make(
                if (p.firstOrNull() == Masker.MASK) "explain.authenticate.payload" else "explain.authenticate.mechanism",
                mapOf("value" to p.firstOrNull().orEmpty()),
                LearnTopic.NICK_USER,
            )
            "JOIN" -> {
                val ch = p.getOrElse(0) { "" }
                if (p.size >= 2) b.make("explain.join.out_key", mapOf("channel" to ch), LearnTopic.JOIN)
                else b.make("explain.join.out", mapOf("channel" to ch), LearnTopic.JOIN)
            }
            "PART" -> b.make("explain.part.out", mapOf("channel" to p.getOrElse(0) { "" }), LearnTopic.PING_PONG)
            "QUIT" -> b.make("explain.quit.out", topic = LearnTopic.PING_PONG)
            "PONG" -> b.make("explain.pong.out", mapOf("token" to p.lastOrNull().orEmpty()), LearnTopic.PING_PONG)
            "PING" -> b.make("explain.ping.out", mapOf("token" to p.lastOrNull().orEmpty()), LearnTopic.PING_PONG)
            "MODE" -> explainModeOut(p, b)
            "WHOIS" -> b.make("explain.whois.out", mapOf("nick" to p.lastOrNull().orEmpty()), LearnTopic.WHOIS)
            "PRIVMSG" -> explainPrivmsgOut(p, b)
            "NOTICE" -> explainNoticeOut(p, b)
            else -> b.make("explain.raw.out", mapOf("command" to m.command))
        }
    }

    private fun explainCapOut(p: List<String>, b: Builder): Explanation = when (p.firstOrNull()?.uppercase()) {
        "LS" -> b.make("explain.cap.ls_out", topic = LearnTopic.NICK_USER)
        "REQ" -> b.make("explain.cap.req_out", mapOf("caps" to p.getOrElse(1) { "" }), LearnTopic.NICK_USER)
        "END" -> b.make("explain.cap.end_out", topic = LearnTopic.NICK_USER)
        else -> b.make("explain.raw.out", mapOf("command" to "CAP"))
    }

    private fun explainModeOut(p: List<String>, b: Builder): Explanation {
        val target = p.getOrElse(0) { "" }
        val modes = p.getOrElse(1) { "" }
        return if (!target.startsWith("#") && !target.startsWith("&") && modes == "+i") {
            b.make("explain.mode.invisible_out", mapOf("nick" to target), LearnTopic.MODE_INVISIBLE, Severity.SECURITY)
        } else b.make("explain.mode.out", mapOf("target" to target, "modes" to modes))
    }

    private fun explainPrivmsgOut(p: List<String>, b: Builder): Explanation {
        val target = p.getOrElse(0) { "" }
        val text = p.getOrElse(1) { "" }
        Ctcp.parse(text)?.let { return explainCtcpOut(target, it, b, notice = false) }
        if (target.substringBefore('@').uppercase() in setOf("NICKSERV", "NS")) {
            return b.make("explain.privmsg.nickserv_out", mapOf("target" to target), LearnTopic.PRIVMSG, Severity.SECURITY)
        }
        XdccText.parse(text)?.let { x ->
            return when (x) {
                is XdccText.Send -> b.make(
                    "explain.privmsg.xdcc_send",
                    mapOf("bot" to target, "pack" to x.pack.toString()),
                    LearnTopic.PRIVMSG,
                    fields = xdccFields(target, text, x.pack.toString()),
                )
                is XdccText.Cancel -> b.make("explain.privmsg.xdcc_cancel", mapOf("bot" to target), LearnTopic.PRIVMSG)
                is XdccText.Remove -> b.make("explain.privmsg.xdcc_remove", mapOf("bot" to target), LearnTopic.PRIVMSG)
            }
        }
        return if (isChannel(target)) b.make("explain.privmsg.out_channel", mapOf("channel" to target), LearnTopic.PRIVMSG)
        else b.make("explain.privmsg.out_user", mapOf("nick" to target), LearnTopic.PRIVMSG)
    }

    private fun xdccFields(target: String, text: String, pack: String) = listOf(
        ExplainField("field.command", "PRIVMSG", false),
        ExplainField("field.target", target, true),
        ExplainField("field.text", text, false),
        ExplainField("field.pack", pack, true),
    )

    private fun explainNoticeOut(p: List<String>, b: Builder): Explanation {
        val target = p.getOrElse(0) { "" }
        val text = p.getOrElse(1) { "" }
        Ctcp.parse(text)?.let { return explainCtcpOut(target, it, b, notice = true) }
        return b.make("explain.notice.out", mapOf("target" to target), LearnTopic.NOTICE)
    }

    private fun explainCtcpOut(target: String, c: CtcpMessage, b: Builder, notice: Boolean): Explanation {
        if (c.command == "VERSION" && notice) {
            return b.make("explain.ctcp.version_reply", mapOf("nick" to target, "version" to c.args), LearnTopic.CTCP_VERSION, Severity.SECURITY)
        }
        if (c.command == "DCC") {
            when (val d = DccParser.parse(c.body)) {
                is DccMessage.Resume -> return b.make(
                    "explain.dcc.resume_out",
                    mapOf("bot" to target, "file" to d.filename, "port" to d.port.toString(), "offset" to d.position.toString(), "offsetHuman" to SizeFormat.human(d.position)),
                    LearnTopic.DCC_RESUME_ACCEPT,
                    fields = dccFields(target, "RESUME", d.filename, d.port, d.position, d.token),
                )
                is DccMessage.Send -> return b.make(
                    "explain.dcc.send_passive_reply",
                    mapOf("bot" to target, "file" to d.filename, "ip" to d.host.address, "port" to d.port.toString()),
                    LearnTopic.DCC_SEND,
                )
                else -> Unit
            }
        }
        return b.make("explain.ctcp.out", mapOf("nick" to target, "ctcp" to c.command), LearnTopic.CTCP)
    }

    private fun dccFields(target: String, type: String, file: String, port: Int, pos: Long, token: String?) = buildList {
        add(ExplainField("field.target", target, true))
        add(ExplainField("field.ctcp", "DCC $type", false))
        add(ExplainField("field.file", file, true))
        add(ExplainField("field.port", port.toString(), true))
        add(ExplainField("field.offset", pos.toString(), true))
        if (token != null) add(ExplainField("field.token", token, true))
    }

    // ------------------------------------------------------------- incoming

    private fun explainIn(m: IrcMessage, b: Builder, ownNick: String?): Explanation {
        val p = m.params
        val from = m.prefix?.nick.orEmpty()
        if (m.isNumeric) return explainNumeric(m, b)
        return when (m.command) {
            "PING" -> b.make("explain.ping.in", mapOf("token" to p.lastOrNull().orEmpty()), LearnTopic.PING_PONG)
            "PONG" -> b.make("explain.pong.in", mapOf("token" to p.lastOrNull().orEmpty()), LearnTopic.PING_PONG)
            "JOIN" -> {
                val ch = p.getOrElse(0) { "" }
                if (ownNick != null && from.equals(ownNick, ignoreCase = true)) b.make("explain.join.in_self", mapOf("channel" to ch), LearnTopic.JOIN)
                else b.make("explain.join.in_other", mapOf("nick" to from, "channel" to ch), LearnTopic.JOIN)
            }
            "PART" -> b.make("explain.part.in", mapOf("nick" to from, "channel" to p.getOrElse(0) { "" }))
            "QUIT" -> b.make("explain.quit.in", mapOf("nick" to from))
            "NICK" -> b.make("explain.nick.in", mapOf("old" to from, "nick" to p.getOrElse(0) { "" }), LearnTopic.NICK_USER)
            "MODE" -> {
                val target = p.getOrElse(0) { "" }
                val modes = p.getOrElse(1) { "" }
                if (ownNick != null && target.equals(ownNick, ignoreCase = true) && modes.contains('i') && modes.startsWith("+"))
                    b.make("explain.mode.invisible_in", mapOf("nick" to target), LearnTopic.MODE_INVISIBLE, Severity.SECURITY)
                else b.make("explain.mode.in", mapOf("target" to target, "modes" to modes))
            }
            "CAP" -> explainCapIn(p, b)
            "AUTHENTICATE" -> b.make("explain.authenticate.in", topic = LearnTopic.NICK_USER)
            "ERROR" -> b.make("explain.error.in", mapOf("text" to p.lastOrNull().orEmpty()), severity = Severity.ERROR)
            "PRIVMSG" -> explainPrivmsgIn(from, p, b)
            "NOTICE" -> explainNoticeIn(from, p, b)
            else -> b.make("explain.raw.in", mapOf("command" to m.command))
        }
    }

    private fun explainCapIn(p: List<String>, b: Builder): Explanation = when (p.getOrNull(1)?.uppercase()) {
        "LS" -> b.make("explain.cap.ls_in", mapOf("caps" to p.lastOrNull().orEmpty()), LearnTopic.NICK_USER)
        "ACK" -> b.make("explain.cap.ack_in", mapOf("caps" to p.lastOrNull().orEmpty()), LearnTopic.NICK_USER)
        "NAK" -> b.make("explain.cap.nak_in", mapOf("caps" to p.lastOrNull().orEmpty()), LearnTopic.NICK_USER, Severity.ERROR)
        else -> b.make("explain.raw.in", mapOf("command" to "CAP"))
    }

    private fun explainPrivmsgIn(from: String, p: List<String>, b: Builder): Explanation {
        val target = p.getOrElse(0) { "" }
        val text = p.getOrElse(1) { "" }
        val ctcp = Ctcp.parse(text)
        if (ctcp != null) {
            if (ctcp.command == "DCC") {
                return when (val d = DccParser.parse(ctcp.body)) {
                    is DccMessage.Send -> explainDccSendIn(from, d, b)
                    is DccMessage.Accept -> b.make(
                        "explain.dcc.accept_in",
                        mapOf("bot" to from, "file" to d.filename, "offset" to d.position.toString(), "offsetHuman" to SizeFormat.human(d.position)),
                        LearnTopic.DCC_RESUME_ACCEPT,
                        fields = dccFields(from, "ACCEPT", d.filename, d.port, d.position, d.token),
                    )
                    is DccMessage.Resume -> b.make(
                        "explain.dcc.resume_in", mapOf("nick" to from, "file" to d.filename), LearnTopic.DCC_RESUME_ACCEPT,
                    )
                    is DccMessage.Invalid -> b.make(
                        "explain.dcc.invalid_in", mapOf("nick" to from, "reason" to d.reason.name), LearnTopic.DCC_SEND, Severity.ERROR,
                    )
                    null -> b.make("explain.ctcp.in_ignored", mapOf("nick" to from, "ctcp" to ctcp.command), LearnTopic.CTCP)
                }
            }
            if (ctcp.command == "VERSION") {
                return b.make("explain.ctcp.version_request", mapOf("nick" to from), LearnTopic.CTCP_VERSION, Severity.SECURITY)
            }
            return b.make("explain.ctcp.in_ignored", mapOf("nick" to from, "ctcp" to ctcp.command), LearnTopic.CTCP)
        }
        return if (isChannel(target)) b.make("explain.privmsg.in_channel", mapOf("nick" to from, "channel" to target), LearnTopic.PRIVMSG)
        else b.make("explain.privmsg.in_user", mapOf("nick" to from), LearnTopic.PRIVMSG)
    }

    private fun explainDccSendIn(from: String, d: DccMessage.Send, b: Builder): Explanation {
        val args = mapOf(
            "bot" to from,
            "file" to d.filename,
            "ip" to d.host.address,
            "port" to d.port.toString(),
            "size" to (d.size?.toString() ?: ""),
            "sizeHuman" to (d.size?.let { SizeFormat.human(it) } ?: ""),
        )
        val fields = buildList {
            add(ExplainField("field.from", from, true))
            add(ExplainField("field.ctcp", "DCC SEND", false))
            add(ExplainField("field.file", d.filename, true))
            add(ExplainField("field.ip", d.host.address, true))
            add(ExplainField("field.port", d.port.toString(), true))
            d.size?.let { add(ExplainField("field.size", it.toString(), true)) }
            d.token?.let { add(ExplainField("field.token", it, true)) }
        }
        val template = when {
            d.passive -> "explain.dcc.send_in_passive"
            d.size == null -> "explain.dcc.send_in_nosize"
            else -> "explain.dcc.send_in"
        }
        return b.make(template, args, LearnTopic.DCC_SEND, fields = fields)
    }

    private fun explainNoticeIn(from: String, p: List<String>, b: Builder): Explanation {
        val text = p.getOrElse(1) { "" }
        val ctcp = Ctcp.parse(text)
        if (ctcp != null) {
            return b.make("explain.ctcp.reply_in", mapOf("nick" to from, "ctcp" to ctcp.command), LearnTopic.CTCP)
        }
        return when (val r = XdccReplyClassifier.classify(text)) {
            is XdccReply.Queued -> b.make(
                "explain.notice.xdcc_queued",
                mapOf("bot" to from, "position" to (r.position?.toString() ?: "")),
                LearnTopic.NOTICE,
            )
            XdccReply.InvalidPack -> b.make("explain.notice.xdcc_invalid", mapOf("bot" to from), LearnTopic.NOTICE, Severity.ERROR)
            XdccReply.AlreadyQueued -> b.make("explain.notice.xdcc_already", mapOf("bot" to from), LearnTopic.NOTICE)
            XdccReply.Sending -> b.make("explain.notice.xdcc_sending", mapOf("bot" to from), LearnTopic.NOTICE)
            null -> b.make("explain.notice.in", mapOf("nick" to from), LearnTopic.NOTICE)
        }
    }

    private fun explainNumeric(m: IrcMessage, b: Builder): Explanation {
        val p = m.params
        val code = m.command
        val arg1 = p.getOrElse(1) { "" }
        return when (code) {
            "001" -> b.make("explain.numeric.001", mapOf("nick" to p.getOrElse(0) { "" }), LearnTopic.NICK_USER)
            "433" -> b.make("explain.numeric.433", mapOf("nick" to arg1), LearnTopic.NICK_USER, Severity.ERROR)
            "432" -> b.make("explain.numeric.432", mapOf("nick" to arg1), LearnTopic.NICK_USER, Severity.ERROR)
            "401" -> b.make("explain.numeric.401", mapOf("nick" to arg1), LearnTopic.WHOIS, Severity.ERROR)
            "403" -> b.make("explain.numeric.403", mapOf("channel" to arg1), LearnTopic.CHANNEL_JOIN_ERRORS, Severity.ERROR)
            "471" -> b.make("explain.numeric.471", mapOf("channel" to arg1), LearnTopic.CHANNEL_JOIN_ERRORS, Severity.ERROR)
            "472" -> b.make("explain.numeric.472", mapOf("mode" to arg1), LearnTopic.CHANNEL_JOIN_ERRORS, Severity.ERROR)
            "473" -> b.make("explain.numeric.473", mapOf("channel" to arg1), LearnTopic.CHANNEL_JOIN_ERRORS, Severity.ERROR)
            "474" -> b.make("explain.numeric.474", mapOf("channel" to arg1), LearnTopic.CHANNEL_JOIN_ERRORS, Severity.ERROR)
            "475" -> b.make("explain.numeric.475", mapOf("channel" to arg1), LearnTopic.CHANNEL_JOIN_ERRORS, Severity.ERROR)
            "311" -> b.make("explain.numeric.311", mapOf("nick" to arg1), LearnTopic.WHOIS)
            "318" -> b.make("explain.numeric.318", mapOf("nick" to arg1), LearnTopic.WHOIS)
            "353" -> b.make("explain.numeric.353", mapOf("channel" to p.getOrElse(2) { "" }), LearnTopic.JOIN)
            "366" -> b.make("explain.numeric.366", mapOf("channel" to arg1), LearnTopic.JOIN)
            "439" -> b.make("explain.numeric.439", severity = Severity.ERROR)
            "465" -> b.make("explain.numeric.465", severity = Severity.ERROR)
            "900" -> b.make("explain.numeric.900", topic = LearnTopic.NICK_USER)
            "903" -> b.make("explain.numeric.903", topic = LearnTopic.NICK_USER)
            "904" -> b.make("explain.numeric.904", topic = LearnTopic.NICK_USER, severity = Severity.ERROR)
            else -> b.make("explain.numeric.unknown", mapOf("code" to code))
        }
    }

    private fun isChannel(target: String) = target.startsWith("#") || target.startsWith("&")
}

/** Human-readable size, binary units with KB/MB/GB/TB labels and one decimal digit. */
object SizeFormat {
    fun human(bytes: Long): String {
        if (bytes < 1024) return "$bytes B"
        val units = arrayOf("KB", "MB", "GB", "TB", "PB")
        var v = bytes.toDouble() / 1024.0
        var i = 0
        while (v >= 1024.0 && i < units.lastIndex) {
            v /= 1024.0
            i++
        }
        val tenths = Math.round(v * 10)
        return "${tenths / 10}.${tenths % 10} ${units[i]}"
    }
}
