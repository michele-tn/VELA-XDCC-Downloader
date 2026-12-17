package it.vela.xdcc.dcc

import java.net.Inet4Address
import java.net.Inet6Address
import java.net.InetAddress

/** Address class used by the anti-SSRF/anti-probing policy (CONTRACTS §15). */
enum class AddressClass { PUBLIC, PRIVATE, LOOPBACK, LINK_LOCAL, MULTICAST, RESERVED, UNSPECIFIED }

/**
 * DCC security policy: by default only public addresses.
 * Ranges from RFC 1918 (private), RFC 1122 (loopback/0.0.0.0), RFC 3927
 * (IPv4 link-local), RFC 4291 (IPv6 loopback, link-local, multicast),
 * RFC 4193 (IPv6 ULA), RFC 6598 (CGNAT 100.64/10), RFC 5737 / RFC 3849
 * (documentation), RFC 1112 (240/4 reserved).
 */
object DccAddressPolicy {

    fun classify(addr: InetAddress): AddressClass = when (addr) {
        is Inet4Address -> classifyV4(addr.address)
        is Inet6Address -> classifyV6(addr)
        else -> AddressClass.RESERVED
    }

    /** true if the connection is allowed with the current setting. */
    fun isAllowed(addr: InetAddress, allowLocalHosts: Boolean): Boolean {
        val c = classify(addr)
        return when (c) {
            AddressClass.PUBLIC -> true
            AddressClass.PRIVATE, AddressClass.LOOPBACK, AddressClass.LINK_LOCAL -> allowLocalHosts
            AddressClass.MULTICAST, AddressClass.RESERVED, AddressClass.UNSPECIFIED -> false
        }
    }

    private fun classifyV4(b: ByteArray): AddressClass {
        val a0 = b[0].toInt() and 0xFF
        val a1 = b[1].toInt() and 0xFF
        val a2 = b[2].toInt() and 0xFF
        return when {
            a0 == 0 -> AddressClass.UNSPECIFIED
            a0 == 127 -> AddressClass.LOOPBACK
            a0 == 10 -> AddressClass.PRIVATE
            a0 == 172 && a1 in 16..31 -> AddressClass.PRIVATE
            a0 == 192 && a1 == 168 -> AddressClass.PRIVATE
            a0 == 169 && a1 == 254 -> AddressClass.LINK_LOCAL
            a0 == 100 && a1 in 64..127 -> AddressClass.RESERVED
            a0 == 192 && a1 == 0 && a2 == 2 -> AddressClass.RESERVED
            a0 == 198 && a1 == 51 && a2 == 100 -> AddressClass.RESERVED
            a0 == 203 && a1 == 0 && a2 == 113 -> AddressClass.RESERVED
            a0 == 198 && a1 in 18..19 -> AddressClass.RESERVED
            a0 in 224..239 -> AddressClass.MULTICAST
            a0 >= 240 -> AddressClass.RESERVED
            else -> AddressClass.PUBLIC
        }
    }

    private fun classifyV6(addr: Inet6Address): AddressClass {
        val b = addr.address
        val first = b[0].toInt() and 0xFF
        val second = b[1].toInt() and 0xFF
        return when {
            addr.isAnyLocalAddress -> AddressClass.UNSPECIFIED
            addr.isLoopbackAddress -> AddressClass.LOOPBACK
            addr.isLinkLocalAddress -> AddressClass.LINK_LOCAL
            addr.isMulticastAddress -> AddressClass.MULTICAST
            (first and 0xFE) == 0xFC -> AddressClass.PRIVATE // fc00::/7 ULA
            first == 0x20 && second == 0x01 && (b[2].toInt() and 0xFF) == 0x0D && (b[3].toInt() and 0xFF) == 0xB8 ->
                AddressClass.RESERVED // 2001:db8::/32 documentation
            first == 0xFE && (second and 0xC0) == 0xC0 -> AddressClass.RESERVED // fec0::/10 deprecated site-local
            else -> AddressClass.PUBLIC
        }
    }
}
