package it.vela.xdcc.irc

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test

/** Shared fixture `channel_list.json`: response to LIST (RFC 2812 §3.2.6, §5.1). */
class ChannelListFixtureTest {
    @Test
    fun channelListFixtures() {
        val cases = Fixtures.cases("channel_list.json")
        assertEquals(6, cases.size)
        for (c in cases) {
            val id = c["id"]!!.jsonPrimitive.content
            val acc = ChannelListAccumulator()
            for (line in c["input"]!!.jsonArray) acc.onMessage(IrcParser.parse(line.jsonPrimitive.content) ?: throw AssertionError("$id: line"))
            val r = acc.result()
            val exp = c["expected"]!!.jsonObject
            assertEquals(id, exp["complete"]!!.jsonPrimitive.boolean, r.complete)
            val want = exp["channels"]!!.jsonArray.map { e ->
                val o = e.jsonObject
                ListedChannel(o["name"]!!.jsonPrimitive.content, o["users"]!!.let { if (it is JsonNull) null else it.jsonPrimitive.int }, o["topic"]!!.jsonPrimitive.content)
            }
            assertEquals(id, want, r.channels)
        }
    }

    @Test
    fun limitMakesResultPartialAndOtherCommandsAreIgnored() {
        val acc = ChannelListAccumulator(maxChannels = 2)
        assertFalse(acc.onMessage(IrcParser.parse(":s PRIVMSG #a :hello")!!))
        for (ch in listOf("#a", "#b", "#c")) acc.onMessage(IrcParser.parse(":s 322 me $ch 1 :t")!!)
        acc.onMessage(IrcParser.parse(":s 323 me :End")!!)
        val r = acc.result()
        assertEquals(listOf("#a", "#b"), r.channels.map { it.name })
        assertFalse(r.complete)
    }
}
