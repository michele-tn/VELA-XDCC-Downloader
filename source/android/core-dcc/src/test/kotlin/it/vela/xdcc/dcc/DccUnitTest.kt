package it.vela.xdcc.dcc

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetAddress

class DccUnitTest {

    @Test
    fun uint32RoundTrip() {
        assertEquals("203.0.113.10", IpCodec.uint32ToDotted(3405803786L))
        assertEquals(3405803786L, IpCodec.dottedToUint32("203.0.113.10"))
        assertEquals(0L, IpCodec.dottedToUint32("0.0.0.0"))
        assertNull(IpCodec.dottedToUint32("1.2.3"))
        assertNull(IpCodec.dottedToUint32("01234.1.1.1"))
        assertNull(IpCodec.parse("host.example")) // hostnames are not literals
        assertNull(IpCodec.parse("[2001:db8::1%eth0]")) // zone id rejected
    }

    @Test
    fun ipv6CanonicalForm() {
        assertEquals("2001:db8::1", IpCodec.parse("2001:0DB8:0000:0000:0000:0000:0000:0001")!!.address)
        assertEquals("::1", IpCodec.parse("[::1]")!!.address)
        assertEquals("2001:db8:0:1:1:1:1:1", IpCodec.parse("2001:db8:0:1:1:1:1:1")!!.address) // a single zero: no "::" (RFC 5952 §4.2.2)
        assertEquals("2001:0:0:1::1", IpCodec.parse("2001:0:0:1:0:0:0:1")!!.address) // longest run
    }

    @Test
    fun ackIsBigEndianAndWrapsOver4GiB() {
        assertArrayEquals(byteArrayOf(0, 0x10, 0, 0), DccAck.encode(1_048_576L))
        val fiveGiB = 5L * 1024 * 1024 * 1024 // 5368709120 = 0x1_4000_0000
        assertArrayEquals(byteArrayOf(0x40, 0, 0, 0), DccAck.encode(fiveGiB))
        assertEquals(fiveGiB and 0xFFFF_FFFFL, DccAck.decode(DccAck.encode(fiveGiB)))
        assertArrayEquals(byteArrayOf(-1, -1, -1, -1), DccAck.encode(0xFFFF_FFFFL))
        assertArrayEquals(byteArrayOf(0, 0, 0, 0), DccAck.encode(0x1_0000_0000L))
    }

    @Test
    fun addressPolicyBlocksLocalByDefault() {
        fun ip(s: String) = InetAddress.getByName(s)
        val blocked = listOf("10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.1.1", "127.0.0.1", "169.254.1.1",
            "224.0.0.1", "0.0.0.0", "255.255.255.255", "::1", "fe80::1", "fc00::1", "ff02::1", "100.64.0.1")
        for (s in blocked) assertFalse(s, DccAddressPolicy.isAllowed(ip(s), allowLocalHosts = false))
        assertTrue(DccAddressPolicy.isAllowed(ip("8.8.8.8"), false))
        assertTrue(DccAddressPolicy.isAllowed(ip("2a00:1450::1"), false))
        assertTrue(DccAddressPolicy.isAllowed(ip("172.32.0.1"), false)) // 172.32/16 is outside 172.16/12
        // With the switch on only private/loopback/link-local pass, never multicast or reserved.
        assertTrue(DccAddressPolicy.isAllowed(ip("192.168.1.1"), true))
        assertTrue(DccAddressPolicy.isAllowed(ip("127.0.0.1"), true))
        assertFalse(DccAddressPolicy.isAllowed(ip("224.0.0.1"), true))
        assertFalse(DccAddressPolicy.isAllowed(ip("0.0.0.0"), true))
    }
}
