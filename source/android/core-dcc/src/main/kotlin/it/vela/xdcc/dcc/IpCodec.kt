package it.vela.xdcc.dcc

import java.net.Inet6Address
import java.net.InetAddress

/** Family of the address contained in a DCC offer. */
enum class HostFamily { IPV4, IPV6 }

/** Literal address taken from a DCC offer, already normalized. */
data class DccHost(val family: HostFamily, val address: String)

/**
 * Conversion of DCC offer addresses (CONTRACTS §2).
 *
 * Accepted formats, as documented for CTCP DCC:
 * - unsigned 32-bit decimal integer, big-endian network order
 *   (classic form: 3405803786 = 203.0.113.10);
 * - dotted IPv4 (some modern clients);
 * - literal IPv6, optionally in square brackets.
 *
 * No DNS resolution: only literals are accepted. Hostnames
 * are rejected here and handled (if at all) by the network policy.
 */
object IpCodec {

    private const val UINT32_MAX = 0xFFFF_FFFFL

    fun parse(raw: String): DccHost? {
        val s = raw.trim()
        if (s.isEmpty()) return null
        if (s.all { it in '0'..'9' }) return parseUint32(s)
        if (s.startsWith("[") || s.contains(':')) return parseIpv6(s)
        return parseDotted(s)
    }

    /** Unsigned 32-bit integer → dotted IPv4. Rejects out-of-range values. */
    fun parseUint32(s: String): DccHost? {
        if (s.length > 10) return null
        val v = s.toLongOrNull() ?: return null
        if (v < 0 || v > UINT32_MAX) return null
        return DccHost(HostFamily.IPV4, uint32ToDotted(v))
    }

    fun uint32ToDotted(v: Long): String =
        "${(v ushr 24) and 0xFF}.${(v ushr 16) and 0xFF}.${(v ushr 8) and 0xFF}.${v and 0xFF}"

    /** Dotted IPv4 → unsigned 32-bit integer (for passive DCC replies). */
    fun dottedToUint32(dotted: String): Long? {
        val parts = dotted.split('.')
        if (parts.size != 4) return null
        var acc = 0L
        for (p in parts) {
            if (p.isEmpty() || p.length > 3 || !p.all { it in '0'..'9' }) return null
            val n = p.toInt()
            if (n > 255) return null
            acc = (acc shl 8) or n.toLong()
        }
        return acc
    }

    private fun parseDotted(s: String): DccHost? =
        dottedToUint32(s)?.let { DccHost(HostFamily.IPV4, uint32ToDotted(it)) }

    private fun parseIpv6(s: String): DccHost? {
        val inner = if (s.startsWith("[")) {
            if (!s.endsWith("]")) return null
            s.substring(1, s.length - 1)
        } else s
        if (inner.isEmpty() || inner.length > 45) return null
        // Only characters allowed in an IPv6 literal (RFC 4291 §2.2), no zone id:
        // so InetAddress can never attempt a DNS resolution.
        if (!inner.all { it.isDigit() || it in 'a'..'f' || it in 'A'..'F' || it == ':' || it == '.' }) return null
        if (!inner.contains(':')) return null
        val addr = try {
            InetAddress.getByName(inner)
        } catch (_: Exception) {
            return null
        }
        return when (addr) {
            is Inet6Address -> DccHost(HostFamily.IPV6, rfc5952(addr.address))
            else -> DccHost(HostFamily.IPV4, addr.hostAddress) // IPv4-mapped normalized by Java
        }
    }

    /** Canonical IPv6 text form (RFC 5952 §4): lowercase, no leading zeros, "::" on the longest run of zeros (>= 2). */
    fun rfc5952(bytes: ByteArray): String {
        require(bytes.size == 16)
        val g = IntArray(8) { ((bytes[2 * it].toInt() and 0xFF) shl 8) or (bytes[2 * it + 1].toInt() and 0xFF) }
        var bestStart = -1
        var bestLen = 0
        var i = 0
        while (i < 8) {
            if (g[i] == 0) {
                var j = i
                while (j < 8 && g[j] == 0) j++
                if (j - i > bestLen && j - i >= 2) {
                    bestStart = i
                    bestLen = j - i
                }
                i = j
            } else i++
        }
        val sb = StringBuilder()
        i = 0
        while (i < 8) {
            if (i == bestStart) {
                sb.append("::")
                i += bestLen
                continue
            }
            if (sb.isNotEmpty() && !sb.endsWith(":")) sb.append(':')
            sb.append(Integer.toHexString(g[i]))
            i++
        }
        return sb.toString()
    }
}
