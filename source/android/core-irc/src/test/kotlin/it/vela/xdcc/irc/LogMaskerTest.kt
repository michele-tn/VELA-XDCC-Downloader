package it.vela.xdcc.irc

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LogMaskerTest {
    @Test
    fun nickChannelFileIpAndCredentialsAreMasked() {
        val m = LogMasker(knownSecrets = listOf("hunter22"))
        m.knownNick("velaUser42")
        val offer = m.mask(""":Bot|Films!bot@203.0.113.9 PRIVMSG velaUser42 :DCC SEND "The Movie 2024.mkv" 3405803785 5000 734003200""")
        assertEquals(""":<nick2>!<user>@<host> PRIVMSG <nick1> :DCC SEND <file1> <ip> 5000 734003200""", offer)
        assertEquals("JOIN <chan1>", m.mask("JOIN #movies-en"))
        // Same channel, same placeholder; same bot in free text.
        assertEquals("PRIVMSG <nick2> :xdcc send #12", m.mask("PRIVMSG Bot|Films :xdcc send #12"))
        assertEquals("PART <chan1> :bye", m.mask("PART #MOVIES-EN :bye"))
        assertEquals("PRIVMSG <nick2> :DCC RESUME <file1> 5000 1000", m.mask("""PRIVMSG Bot|Films :DCC RESUME "The Movie 2024.mkv" 5000 1000"""))
        assertEquals("PASS ***", m.mask("PASS :hunter22"))
        assertEquals("PRIVMSG NickServ :IDENTIFY ***", m.mask("PRIVMSG NickServ :IDENTIFY s3cret"))
        assertEquals("AUTHENTICATE ***", m.mask("AUTHENTICATE dmVsYQBzM2NyZXQ="))
        val free = m.mask("error towards 198.51.100.7 with password hunter22")
        assertFalse(free.contains("198.51.100.7"))
        assertFalse(free.contains("hunter22"))
        assertTrue(free.contains("<ip>"))
    }

    /** User's nick in NICK/MODE/numerics and server prefix (found in a real export on emulator). */
    @Test
    fun ownNickAndServerPrefixAreMasked() {
        val m = LogMasker()
        val lines = listOf(
            "NICK u4022cbd",
            "MODE u4022cbd +i",
            ":irc.example.net 001 u4022cbd :Welcome to the network u4022cbd",
            ":Bot!b@198.51.100.7 PRIVMSG u4022cbd :VERSION",
        )
        lines.forEach(m::learn)
        val out = lines.map(m::mask)
        out.forEach { assertFalse(it, it.contains("u4022cbd")) }
        assertFalse(out[2].contains("irc.example.net"))
        assertTrue(out[2], out[2].startsWith(":<server1> 001 <nick1>"))
        assertEquals("MODE <nick1> +i", out[1])
    }
}
