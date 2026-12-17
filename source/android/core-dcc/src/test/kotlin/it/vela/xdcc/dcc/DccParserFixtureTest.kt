package it.vela.xdcc.dcc

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import kotlinx.serialization.json.longOrNull
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DccParserFixtureTest {

    private fun JsonObject.str(k: String): String? = this[k]?.let { if (it is JsonNull) null else it.jsonPrimitive.content }

    @Test
    fun allSharedFixturesPass() {
        val cases = Fixtures.cases("dcc_offer.json")
        assertTrue("empty fixtures", cases.size >= 15)
        for (c in cases) {
            val id = c.str("id")!!
            val input = c.str("input")!!
            val exp = c["expected"]
            val got = DccParser.parse(input)
            if (exp is JsonNull) {
                assertNull(id, got)
                continue
            }
            val e = exp as JsonObject
            when (e.str("type")) {
                "SEND" -> {
                    val s = got as? DccMessage.Send ?: throw AssertionError("$id: expected SEND, got $got")
                    assertEquals(id, e.str("filename"), s.filename)
                    assertEquals(id, e.str("host"), s.host.address)
                    assertEquals(id, e.str("family"), s.host.family.name)
                    assertEquals(id, e["port"]!!.jsonPrimitive.long.toInt(), s.port)
                    assertEquals(id, e["size"]!!.jsonPrimitive.longOrNull, s.size)
                    assertEquals(id, e.str("token"), s.token)
                    assertEquals(id, e["passive"]!!.jsonPrimitive.boolean, s.passive)
                }
                "RESUME", "ACCEPT" -> {
                    val (file, port, pos, token) = when (got) {
                        is DccMessage.Resume -> { assertEquals(id, "RESUME", e.str("type")); listOf(got.filename, got.port, got.position, got.token) }
                        is DccMessage.Accept -> { assertEquals(id, "ACCEPT", e.str("type")); listOf(got.filename, got.port, got.position, got.token) }
                        else -> throw AssertionError("$id: expected ${e.str("type")}, got $got")
                    }
                    assertEquals(id, e.str("filename"), file)
                    assertEquals(id, e["port"]!!.jsonPrimitive.long.toInt(), port)
                    assertEquals(id, e["position"]!!.jsonPrimitive.long, pos)
                    assertEquals(id, e.str("token"), token)
                }
                "INVALID" -> {
                    val inv = got as? DccMessage.Invalid ?: throw AssertionError("$id: expected INVALID, got $got")
                    assertEquals(id, e.str("reason"), inv.reason.name)
                }
                else -> throw AssertionError("$id: unknown expected type")
            }
        }
    }
}
