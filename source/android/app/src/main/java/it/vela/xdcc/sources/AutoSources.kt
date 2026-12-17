package it.vela.xdcc.sources

import it.vela.xdcc.data.IndexRepository
import it.vela.xdcc.data.SourceEntity
import it.vela.xdcc.data.SourceKind
import it.vela.xdcc.irc.Direction
import it.vela.xdcc.irc.IrcEvent
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.util.Locale

/**
 * Automatic announcement sources (D-051): when the client sees its own JOIN (RFC 2812 §3.2.1:
 * the server echoes `:nick!user@host JOIN #channel` to the joining client), the channel becomes a
 * CHANNEL_ANNOUNCE source of that profile, unless one already exists (case-insensitive).
 *
 * Nothing is preloaded: only channels the user joins (auto-join of their profiles, the console,
 * a download) are recorded, and the source can be disabled or deleted as usual. The announcement
 * listener ([SourceSync]) receives the new source through the Room flow of the sources.
 */
class AutoSources(
    private val index: IndexRepository,
    private val enabled: () -> Boolean,
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val lock = Mutex()

    /** Channel of an incoming JOIN sent by [ownNick] (case-insensitive), or null. */
    fun ownJoinChannel(ev: IrcEvent.Traffic, ownNick: String?): String? {
        val m = ev.message
        if (ev.direction != Direction.IN || m.command != "JOIN" || m.params.isEmpty()) return null
        val prefix = m.prefix ?: return null
        if (ownNick == null || prefix.nick.lowercase(Locale.ROOT) != ownNick.lowercase(Locale.ROOT)) return null
        val channel = m.params[0].split(',')[0]
        return channel.takeIf { it.startsWith("#") || it.startsWith("&") }
    }

    /**
     * Handles one traffic line of [profileId] (network = profile/server name, [ownNick] = current
     * nick of the connection). Returns true if a source was created.
     */
    suspend fun onTraffic(profileId: Long, network: String, ownNick: String?, ev: IrcEvent.Traffic): Boolean {
        val channel = ownJoinChannel(ev, ownNick) ?: return false
        if (!enabled()) return false
        return lock.withLock {
            val low = channel.lowercase(Locale.ROOT)
            val exists = index.allSources().any {
                it.kind == SourceKind.CHANNEL_ANNOUNCE.name && it.profileId == profileId && it.channel.lowercase(Locale.ROOT) == low
            }
            if (exists) return@withLock false
            index.addSource(SourceEntity(0, SourceKind.CHANNEL_ANNOUNCE.name, profileId, network, channel, "", "", channel, true, now(), null, null, null, 0))
            true
        }
    }
}
