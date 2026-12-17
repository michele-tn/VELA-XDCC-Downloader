package it.vela.xdcc.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ServerProfileValidatorTest {
    private val ok = ServerProfile(name = "Network", host = "irc.example.net", autoJoin = listOf("#channel"))

    @Test
    fun validProfilePasses() = assertEquals(emptyList<FieldError>(), ServerProfileValidator.validate(ok))

    @Test
    fun hostRules() {
        listOf("irc.example.net", "localhost", "203.0.113.10", "2001:db8::1", "irc-1.example.org").forEach {
            assertTrue(it, ServerProfileValidator.isValidHost(it))
        }
        listOf("", "irc example.net", "-bad.example", "example..net", "3405803786", "1.2.3", "http://x").forEach {
            assertFalse(it, ServerProfileValidator.isValidHost(it))
        }
    }

    @Test
    fun portNickChannelRules() {
        assertEquals(listOf("port"), ServerProfileValidator.validate(ok.copy(port = 0)).map { it.field })
        assertEquals(listOf("port"), ServerProfileValidator.validate(ok.copy(port = 70000)).map { it.field })
        assertTrue(ServerProfileValidator.isValidNick("vela_3fa"))
        assertTrue(ServerProfileValidator.isValidNick("[away]"))
        assertFalse(ServerProfileValidator.isValidNick("1vela"))
        assertFalse(ServerProfileValidator.isValidNick("ve la"))
        assertFalse(ServerProfileValidator.isValidNick("a".repeat(31)))
        assertTrue(ServerProfileValidator.isValidChannel("#xdcc"))
        assertFalse(ServerProfileValidator.isValidChannel("xdcc"))
        assertFalse(ServerProfileValidator.isValidChannel("#a,b"))
        assertEquals(listOf("autoJoin"), ServerProfileValidator.validate(ok.copy(autoJoin = listOf("#ok", "bad"))).map { it.field })
    }

    @Test
    fun randomNickIsValidAndNeutral() {
        repeat(200) {
            val n = NickGenerator.random()
            assertTrue(n, Regex("^u[0-9a-f]{7}$").matches(n))
            assertTrue(ServerProfileValidator.isValidNick(n))
        }
    }
}
