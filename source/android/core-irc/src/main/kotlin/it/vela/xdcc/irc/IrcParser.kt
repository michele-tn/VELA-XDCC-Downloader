package it.vela.xdcc.irc

import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import java.nio.charset.StandardCharsets

/**
 * Tolerant parser of IRC lines.
 *
 * Grammatica: RFC 1459 §2.3.1 / RFC 2812 §2.3.1
 *   message = [ "@" tags SPACE ] [ ":" prefix SPACE ] command [ params ] crlf
 * with IRCv3 message tags (https://ircv3.net/specs/extensions/message-tags,
 * section "Escaping values"). Declared tolerances: multiple spaces between
 * fields collapsed, trailing CR/LF removed, command normalized to upper case.
 * Empty lines or lines without a command return null, never exceptions.
 */
object IrcParser {

    fun parse(line: String): IrcMessage? {
        val original = line.trimEnd('\r', '\n')
        var s = original
        if (s.isBlank()) return null
        var tags: Map<String, String> = emptyMap()
        if (s.startsWith('@')) {
            val sp = s.indexOf(' ')
            if (sp < 0) return null
            tags = parseTags(s.substring(1, sp))
            s = s.substring(sp + 1).trimStart(' ')
        }
        var prefix: IrcPrefix? = null
        if (s.startsWith(':')) {
            val sp = s.indexOf(' ')
            if (sp < 0) return null
            val raw = s.substring(1, sp)
            if (raw.isEmpty()) return null
            prefix = IrcPrefix.parse(raw)
            s = s.substring(sp + 1).trimStart(' ')
        }
        if (s.isEmpty()) return null
        val cmdEnd = s.indexOf(' ').let { if (it < 0) s.length else it }
        val command = s.substring(0, cmdEnd).uppercase()
        if (command.isEmpty() || command.startsWith(':')) return null
        val params = ArrayList<String>()
        var rest = s.substring(cmdEnd)
        while (rest.isNotEmpty()) {
            rest = rest.trimStart(' ')
            if (rest.isEmpty()) break
            if (rest.startsWith(':')) {
                params.add(rest.substring(1))
                break
            }
            val sp = rest.indexOf(' ')
            if (sp < 0) {
                params.add(rest)
                break
            }
            params.add(rest.substring(0, sp))
            rest = rest.substring(sp)
        }
        return IrcMessage(tags, prefix, command, params, original)
    }

    /** IRCv3 message-tags, "Escaping values": \: → ; , \s → space, \\ → \, \r, \n. */
    fun parseTags(raw: String): Map<String, String> {
        val out = LinkedHashMap<String, String>()
        for (item in raw.split(';')) {
            if (item.isEmpty()) continue
            val eq = item.indexOf('=')
            if (eq < 0) out[item] = "" else out[item.substring(0, eq)] = unescapeTagValue(item.substring(eq + 1))
        }
        return out
    }

    private fun unescapeTagValue(v: String): String {
        val sb = StringBuilder(v.length)
        var i = 0
        while (i < v.length) {
            val c = v[i]
            if (c == '\\' && i + 1 < v.length) {
                when (val n = v[i + 1]) {
                    ':' -> sb.append(';')
                    's' -> sb.append(' ')
                    '\\' -> sb.append('\\')
                    'r' -> sb.append('\r')
                    'n' -> sb.append('\n')
                    else -> sb.append(n) // invalid escape: the backslash is dropped (IRCv3 rule)
                }
                i += 2
            } else {
                if (c != '\\') sb.append(c) // isolated trailing backslash: discarded (IRCv3 rule)
                i++
            }
        }
        return sb.toString()
    }

    /**
     * Decodes the bytes of a line: strict UTF-8, falling back to
     * ISO-8859-1 (every byte is valid) for clients that do not use UTF-8.
     */
    fun decode(bytes: ByteArray): String {
        val decoder = StandardCharsets.UTF_8.newDecoder()
            .onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT)
        return try {
            decoder.decode(ByteBuffer.wrap(bytes)).toString()
        } catch (_: CharacterCodingException) {
            String(bytes, StandardCharsets.ISO_8859_1)
        }
    }
}
