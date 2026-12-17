package it.vela.xdcc.irc

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class IrcParseFixtureTest {
    private fun JsonObject.str(k: String): String? = this[k]?.let { if (it is JsonNull) null else it.jsonPrimitive.content }

    @Test
    fun allSharedFixturesPass() {
        for (c in Fixtures.cases("irc_parse.json")) {
            val id = c.str("id")!!
            val got = IrcParser.parse(c.str("input")!!)
            val exp = c["expected"]
            if (exp is JsonNull) {
                assertNull(id, got)
                continue
            }
            val e = exp!!.jsonObject
            requireNotNull(got) { "$id: expected a message" }
            assertEquals(id, e.str("command"), got.command)
            assertEquals(id, e["params"]!!.jsonArray.map { it.jsonPrimitive.content }, got.params)
            assertEquals(id, e["tags"]!!.jsonObject.mapValues { it.value.jsonPrimitive.content }, got.tags)
            val p = e["prefix"]
            if (p is JsonNull) assertNull(id, got.prefix) else {
                val po = p!!.jsonObject
                val gp = got.prefix ?: throw AssertionError("$id: prefix expected")
                assertEquals(id, po.str("nick"), gp.nick)
                assertEquals(id, po.str("user"), gp.user)
                assertEquals(id, po.str("host"), gp.host)
            }
        }
    }

    @Test
    fun decodeFallsBackToLatin1() {
        assertEquals("caf\u00e9", IrcParser.decode("caf\u00e9".toByteArray(Charsets.UTF_8)))
        assertEquals("caf\u00e9", IrcParser.decode("caf\u00e9".toByteArray(Charsets.ISO_8859_1)))
    }

    @Test
    fun garbageNeverThrows() {
        val samples = listOf(":", "@", "@ ", ": x", "@a :", "\u0000\u0001", " :x", "::::", "@;;; CMD")
        samples.forEach { IrcParser.parse(it) }
    }

    @Test
    fun ctcpParseAndEncode() {
        assertEquals(CtcpMessage("VERSION", ""), Ctcp.parse("\u0001VERSION\u0001"))
        assertEquals(CtcpMessage("DCC", "SEND a 1 2 3"), Ctcp.parse("\u0001DCC SEND a 1 2 3")) // trailing 0x01 optional
        assertNull(Ctcp.parse("hello"))
        assertEquals("\u0001VERSION VELA 0.1.0\u0001", Ctcp.encode("VERSION", "VELA 0.1.0"))
    }

    @Test
    fun serializationRoundTrip() {
        assertEquals("PRIVMSG Bot :xdcc send #5", IrcMessage.of("PRIVMSG", "Bot", "xdcc send #5").toLine())
        assertEquals("PONG token", IrcMessage.of("PONG", "token").toLine())
        assertEquals("PRIVMSG #c :", IrcMessage.of("PRIVMSG", "#c", "").toLine())
    }
}
