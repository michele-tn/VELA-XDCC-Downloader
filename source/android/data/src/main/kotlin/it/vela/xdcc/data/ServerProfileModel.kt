package it.vela.xdcc.data

import kotlinx.serialization.Serializable

/** Secrets of a profile: serialized and encrypted as a whole, never saved in clear text. */
@Serializable
data class ProfileSecrets(
    val serverPassword: String? = null,
    val saslPassword: String? = null,
    val performCommands: List<String> = emptyList(),
    val channelKeys: Map<String, String> = emptyMap(),
)

/** Profile as the UI sees it (secrets already decrypted only when needed). */
data class ServerProfile(
    val id: Long = 0,
    val name: String,
    val host: String,
    val port: Int = 6697,
    val tls: Boolean = true,
    val nick: String? = null,
    val altNick: String? = null,
    val username: String = "vela",
    val realname: String = "VELA",
    val saslAccount: String? = null,
    val autoJoin: List<String> = emptyList(),
    val secrets: ProfileSecrets = ProfileSecrets(),
    /** [ProfileOrigin]; preserved across later user edits. */
    val origin: String = ProfileOrigin.USER,
)

/** Validation error of a field, with a translation key for the inline message. */
data class FieldError(val field: String, val messageId: String)

/**
 * Inline validation of profiles (error prevention, Nielsen 5).
 * Rules: host name per RFC 1123 or IP literal; port 1-65535;
 * nickname per RFC 2812 §2.3.1 (letter or initial "special", then
 * letters, digits, special, '-'), max length 30 (most common practical
 * limit, the server may impose a lower one and will answer with 432);
 * channels per RFC 2812 §1.3 (prefix # & + !, no space, comma, BEL).
 */
object ServerProfileValidator {
    private val hostLabel = Regex("^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
    private const val SPECIAL = "[]\\`_^{|}"

    fun validate(p: ServerProfile): List<FieldError> = buildList {
        if (p.name.isBlank()) add(FieldError("name", "error_field_required"))
        if (!isValidHost(p.host)) add(FieldError("host", "error_host_invalid"))
        if (p.port !in 1..65535) add(FieldError("port", "error_port_invalid"))
        p.nick?.let { if (!isValidNick(it)) add(FieldError("nick", "error_nick_invalid")) }
        p.altNick?.let { if (it.isNotEmpty() && !isValidNick(it)) add(FieldError("altNick", "error_nick_invalid")) }
        if (p.username.isBlank() || p.username.any { it == ' ' || it == '@' || it.code < 0x21 }) add(FieldError("username", "error_username_invalid"))
        if (p.realname.isBlank()) add(FieldError("realname", "error_field_required"))
        if (p.autoJoin.any { !isValidChannel(it) }) add(FieldError("autoJoin", "error_channel_invalid"))
    }

    fun isValidHost(h: String): Boolean {
        if (h.isEmpty() || h.length > 253) return false
        if (it.vela.xdcc.dcc.IpCodec.parse(h) != null && !h.all { it.isDigit() }) return true
        val labels = h.trimEnd('.').split('.')
        return labels.isNotEmpty() && labels.all { hostLabel.matches(it) } && !labels.last().all { it.isDigit() }
    }

    fun isValidNick(n: String): Boolean {
        if (n.isEmpty() || n.length > 30) return false
        val first = n[0]
        if (!(first.isAsciiLetter() || first in SPECIAL)) return false
        return n.all { it.isAsciiLetter() || it.isAsciiDigit() || it in SPECIAL || it == '-' }
    }

    fun isValidChannel(c: String): Boolean =
        c.length in 2..50 && c[0] in "#&+!" && c.none { it == ' ' || it == ',' || it == '\u0007' || it == ':' }

    private fun Char.isAsciiLetter() = this in 'a'..'z' || this in 'A'..'Z'
    private fun Char.isAsciiDigit() = this in '0'..'9'
}

/**
 * Default random nickname (invisible identity): neutral prefix "u" +
 * 7 hexadecimal digits. Contains neither the app name nor device data.
 */
object NickGenerator {
    fun random(rnd: java.security.SecureRandom = java.security.SecureRandom()): String {
        val hex = "0123456789abcdef"
        return "u" + (1..7).map { hex[rnd.nextInt(16)] }.joinToString("")
    }
}
