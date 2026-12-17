package it.vela.xdcc.irc

/**
 * Optional verification path: a short guided action
 * for each of the 8 main commands. A step is ticked when
 * the action really happens in the session traffic, recognized
 * from the typed explanation of [CommandExplainer] (never from the logs).
 * No score, no account: only ticks saved locally.
 */
object VerificationPath {
    val STEPS: List<LearnTopic> = LearnTopic.entries.filter { !it.security }

    /** Is step [topic] demonstrated by this event? */
    fun satisfies(topic: LearnTopic, direction: Direction, explanationTopic: LearnTopic?, origin: String?): Boolean = when (topic) {
        // Registration: NICK/USER sent on connection.
        LearnTopic.NICK_USER -> direction == Direction.OUT && explanationTopic == LearnTopic.NICK_USER
        // "Send the JOIN to a test channel yourself from the console".
        LearnTopic.JOIN -> direction == Direction.OUT && explanationTopic == LearnTopic.JOIN && origin == CONSOLE
        // A message typed by the user in the console.
        LearnTopic.PRIVMSG -> direction == Direction.OUT && explanationTopic == LearnTopic.PRIVMSG && origin == CONSOLE
        // A NOTICE received (from the server or from a bot).
        LearnTopic.NOTICE -> direction == Direction.IN && explanationTopic == LearnTopic.NOTICE
        // A CTCP in either direction, including VERSION.
        LearnTopic.CTCP -> explanationTopic == LearnTopic.CTCP || explanationTopic == LearnTopic.CTCP_VERSION
        // A DCC SEND offer received from a bot.
        LearnTopic.DCC_SEND -> direction == Direction.IN && explanationTopic == LearnTopic.DCC_SEND
        // A DCC resume (RESUME sent or ACCEPT received).
        LearnTopic.DCC_RESUME_ACCEPT -> explanationTopic == LearnTopic.DCC_RESUME_ACCEPT
        // The PONG replying to the server's PING.
        LearnTopic.PING_PONG -> direction == Direction.OUT && explanationTopic == LearnTopic.PING_PONG
        else -> false
    }

    /** New steps demonstrated by the event, among those not yet completed. */
    fun newlyCompleted(done: Set<LearnTopic>, direction: Direction, explanationTopic: LearnTopic?, origin: String?): Set<LearnTopic> =
        STEPS.filter { it !in done && satisfies(it, direction, explanationTopic, origin) }.toSet()

    const val CONSOLE = "console"
}
