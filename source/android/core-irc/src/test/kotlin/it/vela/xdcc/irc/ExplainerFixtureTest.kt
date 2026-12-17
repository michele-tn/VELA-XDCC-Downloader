package it.vela.xdcc.irc

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ExplainerFixtureTest {
    private val explainer = CommandExplainer()
    private fun JsonObject.str(k: String): String? = this[k]?.let { if (it is JsonNull) null else it.jsonPrimitive.content }

    @Test
    fun allSharedFixturesPass() {
        val seenTopics = HashSet<LearnTopic>()
        for (c in Fixtures.cases("explainer.json")) {
            val id = c.str("id")!!
            val input = c["input"]!!.jsonObject
            val e = c["expected"]!!.jsonObject
            val msg = IrcParser.parse(input.str("raw")!!) ?: throw AssertionError("$id: line not parsable")
            val got = explainer.explain(msg, Direction.valueOf(input.str("direction")!!), input.str("ownNick"))
            assertEquals(id, e.str("templateId"), got.templateId)
            assertEquals(id, e["args"]!!.jsonObject.mapValues { it.value.jsonPrimitive.content }, got.args)
            assertEquals(id, e.str("topic"), got.topic?.name)
            assertEquals(id, e.str("severity"), got.severity.name)
            assertEquals(id, e.str("maskedRaw"), got.maskedRaw)
            e["fields"]?.let { fields ->
                val expected = fields.jsonArray.map { f ->
                    val a = f.jsonArray
                    ExplainField(a[0].jsonPrimitive.content, a[1].jsonPrimitive.content, a[2].jsonPrimitive.boolean)
                }
                assertEquals(id, expected, got.fields)
            }
            got.topic?.let { seenTopics += it }
        }
        // The 8 main cards must all be reachable from at least one real case.
        val main = LearnTopic.entries.filter { !it.security }
        assertTrue("cards not covered: ${main - seenTopics}", seenTopics.containsAll(main))
    }

    @Test
    fun secretsNeverAppearInExplanations() {
        val secrets = listOf("hunter2", "s3cret", "dmVsYQB2ZWxhAHNlY3JldA==")
        val lines = listOf("PASS hunter2", "JOIN #p s3cret", "PRIVMSG NickServ :IDENTIFY hunter2",
            "AUTHENTICATE dmVsYQB2ZWxhAHNlY3JldA==", "OPER admin hunter2", "MODE #c +k s3cret", "NICKSERV IDENTIFY hunter2",
            "PRIVMSG NickServ@services.example :GHOST vela hunter2")
        for (l in lines) {
            val ex = explainer.explain(IrcParser.parse(l)!!, Direction.OUT, "vela")
            val text = ex.maskedRaw + ex.args.values.joinToString() + ex.fields.joinToString { it.value }
            secrets.forEach { assertFalse("$l exposes $it", text.contains(it)) }
        }
    }
}
