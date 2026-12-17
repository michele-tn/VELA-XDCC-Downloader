package it.vela.xdcc.irc

/** Channel received in response to LIST. [users] is null if the server sent a non-numeric count. */
data class ListedChannel(val name: String, val users: Int?, val topic: String)

/** Outcome of a LIST: [complete] false if RPL_LISTEND is missing (timeout, disconnection or limit): code `IRC-LIST`. */
data class ChannelListResult(val channels: List<ListedChannel>, val complete: Boolean)

/**
 * Collects the response to LIST (RFC 2812 §3.2.6 "List message"; numerics
 * §5.1): `321 RPL_LISTSTART` (optional, many servers do not send it),
 * `322 RPL_LIST "<nick> <channel> <# visible> :<topic>"`, `323 RPL_LISTEND`.
 * A private channel may appear as "*" (§3.2.6): ignored. Channel names are
 * case-insensitive (§1.3): on equal names the last line wins.
 * At most [maxChannels] channels (M6_DESIGN §4: 50,000 per network), beyond the
 * limit the result stays partial. [minUsers] optional filter.
 */
class ChannelListAccumulator(private val maxChannels: Int = MAX_CHANNELS, private val minUsers: Int = 0) {
    private val channels = LinkedHashMap<String, ListedChannel>()
    private var overflow = false

    @Volatile var done: Boolean = false
        private set

    @Volatile var lines: Int = 0
        private set

    val size: Int @Synchronized get() = channels.size

    /** true if the message is part of the response to LIST (321/322/323). */
    @Synchronized
    fun onMessage(m: IrcMessage): Boolean {
        when (m.command) {
            RPL_LISTSTART -> lines++
            RPL_LIST -> {
                lines++
                // params: <nick> <channel> <# visible> [<topic>]
                val name = m.params.getOrNull(1) ?: return true
                if (name == "*" || name.isEmpty()) return true
                val users = m.params.getOrNull(2)?.toIntOrNull()
                if (users != null && users < minUsers) return true
                val topic = if (m.params.size >= 4) m.params.last() else ""
                val key = lower(name)
                if (!channels.containsKey(key) && channels.size >= maxChannels) {
                    overflow = true
                    return true
                }
                channels.remove(key) // the last line wins in ordering too
                channels[key] = ListedChannel(name, users, topic)
            }
            RPL_LISTEND -> {
                lines++
                done = true
            }
            else -> return false
        }
        return true
    }

    @Synchronized
    fun result(): ChannelListResult = ChannelListResult(channels.values.toList(), complete = done && !overflow)

    companion object {
        const val RPL_LISTSTART = "321"
        const val RPL_LIST = "322"
        const val RPL_LISTEND = "323"
        const val MAX_CHANNELS = 50_000

        private fun lower(s: String): String {
            val c = s.toCharArray()
            for (i in c.indices) if (c[i] in 'A'..'Z') c[i] = c[i] + 32
            return String(c)
        }
    }
}
