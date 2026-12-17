package it.vela.xdcc.dcc

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class StateMachineFixtureTest {
    @Test
    fun sharedTransitionFixtures() {
        val covered = HashSet<Pair<DownloadState, DownloadEvent>>()
        for (c in Fixtures.cases("state_transitions.json")) {
            val id = c["id"]!!.jsonPrimitive.content
            val input = c["input"]!!.jsonObject
            val ctxJ = input["context"]!!.jsonObject
            val ctx = DownloadContext(
                hasChannel = ctxJ["hasChannel"]?.jsonPrimitive?.boolean ?: true,
                hasPart = ctxJ["hasPart"]?.jsonPrimitive?.boolean ?: false,
                attempts = ctxJ["attempts"]?.jsonPrimitive?.int ?: 0,
                maxAttempts = ctxJ["maxAttempts"]?.jsonPrimitive?.int ?: 3,
            )
            val state = DownloadState.valueOf(input["state"]!!.jsonPrimitive.content)
            val event = DownloadEvent.valueOf(input["event"]!!.jsonPrimitive.content)
            val exp = c["expected"]!!.jsonObject
            val got = DownloadStateMachine.next(state, event, ctx)
            if (exp["state"] is JsonNull) {
                assertNull("$id: the event should have been ignored", got)
            } else {
                val g = got ?: throw AssertionError("$id: missing transition")
                assertEquals(id, exp["state"]!!.jsonPrimitive.content, g.to.name)
                assertEquals(id, exp["actions"]!!.jsonArray.map { it.jsonPrimitive.content }, g.actions.map { it.name })
                covered += state to event
            }
        }
        assertTrue(covered.size >= 35)
    }

    @Test
    fun terminalStatesIgnoreEverything() {
        for (s in DownloadState.entries.filter { it.terminal }) for (e in DownloadEvent.entries) {
            assertNull("$s/$e", DownloadStateMachine.next(s, e))
        }
    }

    @Test
    fun everyNonTerminalStateCanBeCancelled() {
        for (s in DownloadState.entries.filter { !it.terminal }) {
            assertEquals(s.name, DownloadState.CANCELLED, DownloadStateMachine.next(s, DownloadEvent.USER_CANCEL)?.to)
        }
    }
}
