package it.vela.xdcc.irc

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VerificationPathTest {
    private val explainer = CommandExplainer()

    private fun topicOf(line: String, dir: Direction): LearnTopic? =
        explainer.explain(IrcParser.parse(line)!!, dir, "me").topic

    @Test
    fun eightStepsCoverTheMainCards() {
        assertEquals(8, VerificationPath.STEPS.size)
        assertTrue(VerificationPath.STEPS.none { it.security })
    }

    @Test
    fun stepsAreCompletedOnlyByTheRealAction() {
        val join = topicOf("JOIN #prova", Direction.OUT)
        // The automatic JOIN does not count: the step asks to send it from the console.
        assertFalse(VerificationPath.satisfies(LearnTopic.JOIN, Direction.OUT, join, "autojoin"))
        assertTrue(VerificationPath.satisfies(LearnTopic.JOIN, Direction.OUT, join, "console"))

        val pong = topicOf("PONG :irc.example.net", Direction.OUT)
        assertTrue(VerificationPath.satisfies(LearnTopic.PING_PONG, Direction.OUT, pong, null))
        val ping = topicOf("PING :irc.example.net", Direction.IN)
        assertFalse(VerificationPath.satisfies(LearnTopic.PING_PONG, Direction.IN, ping, null))

        val offer = topicOf(":Bot!b@h PRIVMSG me :\u0001DCC SEND f.mkv 3232235777 5000 1000\u0001", Direction.IN)
        assertEquals(setOf(LearnTopic.DCC_SEND), VerificationPath.newlyCompleted(emptySet(), Direction.IN, offer, null))
        assertTrue(VerificationPath.newlyCompleted(setOf(LearnTopic.DCC_SEND), Direction.IN, offer, null).isEmpty())

        val notice = topicOf(":irc.example.net NOTICE me :*** Looking up your hostname", Direction.IN)
        assertTrue(VerificationPath.satisfies(LearnTopic.NOTICE, Direction.IN, notice, null))
    }
}
