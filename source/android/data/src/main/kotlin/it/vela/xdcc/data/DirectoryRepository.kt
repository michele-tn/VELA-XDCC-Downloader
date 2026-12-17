package it.vela.xdcc.data

import androidx.room.withTransaction
import it.vela.xdcc.data.global.FeedNetwork
import it.vela.xdcc.data.global.GlobalIndexFormat
import it.vela.xdcc.irc.ChannelListResult
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.util.Locale

/** Profile used to download a global result; [created] = just created by the directory (notice in the UI). */
data class ProfileResolution(val profileId: Long, val name: String, val created: Boolean)

/**
 * Network/channel directory (M6_DESIGN §4): fed by the user's profiles
 * (USER), by LIST responses (LIST) and by global index feeds (FEED).
 * Exclusions and favorites belong to the user and are never touched by feeds.
 */
class DirectoryRepository(
    private val db: VelaDatabase,
    private val servers: ServerRepository,
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val dao = db.directory()
    private val resolveLock = Mutex()

    fun observeNetworks(): Flow<List<DirectoryNetworkRow>> = dao.observeNetworks()

    fun observeChannels(networkId: Long, filter: String): Flow<List<DirectoryChannelEntity>> {
        val esc = GlobalIndexFormat.asciiLower(filter.trim()).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return dao.observeChannels(networkId, "%$esc%")
    }

    suspend fun network(id: Long): DirectoryNetworkEntity? = dao.network(id)
    suspend fun networkForProfile(profileId: Long): DirectoryNetworkEntity? = dao.networkByProfile(profileId)

    suspend fun setNetworkExcluded(id: Long, excluded: Boolean) = dao.setNetworkExcluded(id, excluded)
    suspend fun setFavorite(channelId: Long, favorite: Boolean) = dao.setFavorite(channelId, favorite)
    suspend fun setChannelExcluded(channelId: Long, excluded: Boolean) = dao.setChannelExcluded(channelId, excluded)

    /** "N channels on M networks" count of the scope, shown before the search (CONTRACTS §14). */
    fun scopeCounts(scope: SearchScope, networkId: Long, channel: String): Pair<Flow<Int>, Flow<Int>> = when (scope) {
        SearchScope.GLOBALNET -> dao.observeIncludedChannels() to dao.observeIncludedNetworks()
        SearchScope.GLOBAL_CHANNELS -> if (networkId > 0) dao.observeIncludedChannelsOf(networkId) to flowOf(1) else flowOf(0) to flowOf(0)
        SearchScope.SINGLE_CHANNEL -> if (networkId > 0 && channel.isNotEmpty()) flowOf(1) to flowOf(1) else flowOf(0) to flowOf(0)
    }

    // ------------------------------------------------------------ profiles (USER)

    /**
     * Aligns the directory with the user's profiles: one network per host
     * (unique `host_key`), `origin = USER` and linked `profile_id`; autojoin
     * channels as USER channels. A network whose profile no longer exists stays
     * only if it has feed packs (origin FEED), otherwise it is removed.
     */
    suspend fun syncProfiles(profiles: List<ServerProfile>) = db.withTransaction {
        val t = now()
        val ids = profiles.map { it.id }.toSet()
        for (p in profiles.sortedBy { it.id }) {
            val key = hostKey(p.host)
            val existing = dao.networkByHost(key)
            val netId = if (existing == null) {
                dao.insertNetwork(DirectoryNetworkEntity(0, p.name, p.host, key, p.port, p.tls, DirectoryOrigin.USER.name, p.id, false, null, t))
            } else {
                val owner = existing.profileId?.takeIf { it in ids } ?: p.id
                if (owner == p.id) {
                    dao.updateNetwork(existing.copy(name = p.name, host = p.host, port = p.port, tls = p.tls, origin = DirectoryOrigin.USER.name, profileId = p.id))
                }
                existing.id
            }
            for (ch in p.autoJoin) upsertChannel(netId, ch, DirectoryOrigin.USER, t)
        }
        for (n in dao.allNetworks()) {
            val pid = n.profileId ?: continue
            if (pid in ids) continue
            if (dao.packCountFor(-n.id) > 0) {
                dao.updateNetwork(n.copy(profileId = null, origin = DirectoryOrigin.FEED.name))
            } else {
                dao.deleteChannelsOf(n.id)
                dao.deleteNetwork(n.id)
            }
        }
    }

    // ------------------------------------------------------------ LIST

    /** true if the automatic LIST must be sent: last successful LIST missing or older than 24 h. */
    suspend fun shouldAutoList(profileId: Long): Boolean {
        val n = dao.networkByProfile(profileId) ?: return false
        return n.lastListAt == null || now() - n.lastListAt >= LIST_INTERVAL_MS
    }

    /**
     * Applies a LIST response to the profile's network (origin LIST, never
     * above USER). The time of the last LIST is updated if the response is
     * complete or brought at least one channel (24 h courtesy limit).
     */
    suspend fun applyChannelList(profileId: Long, result: ChannelListResult) = db.withTransaction {
        val n = dao.networkByProfile(profileId) ?: return@withTransaction
        val t = now()
        for (c in result.channels) upsertChannel(n.id, c.name, DirectoryOrigin.LIST, t, topic = c.topic, users = c.users, touchInfo = true)
        if (result.complete || result.channels.isNotEmpty()) dao.setLastListAt(n.id, t)
    }

    // ------------------------------------------------------------ feed (FEED)

    /**
     * Networks of a feed (called in the index-apply transaction).
     * Returns directory ids by network name (lowercase). With [full] the
     * FEED channels no longer present are marked removed; `removed: true`
     * marks as removed only a channel of FEED origin.
     */
    internal suspend fun applyFeedNetworks(networks: List<FeedNetwork>, full: Boolean): Map<String, Long> {
        val t = now()
        val out = HashMap<String, Long>()
        for (fn in networks) {
            val key = hostKey(fn.host)
            val existing = dao.networkByHost(key)
            val id = if (existing == null) {
                dao.insertNetwork(DirectoryNetworkEntity(0, fn.name, fn.host, key, fn.port, fn.tls, DirectoryOrigin.FEED.name, null, false, null, t))
            } else {
                if (existing.origin == DirectoryOrigin.FEED.name) dao.updateNetwork(existing.copy(name = fn.name, port = fn.port, tls = fn.tls))
                existing.id
            }
            out[fn.name.lowercase()] = id
            val present = HashSet<String>()
            for (c in fn.channels) {
                present += GlobalIndexFormat.asciiLower(c.name)
                upsertChannel(id, c.name, DirectoryOrigin.FEED, t, feedRemoved = c.removed)
            }
            if (full) {
                for (c in dao.channelsOf(id)) {
                    if (c.origin == DirectoryOrigin.FEED.name && c.nameKey !in present && c.removedAt == null) dao.updateChannel(c.copy(removedAt = t, updatedAt = t))
                }
            }
        }
        return out
    }

    internal suspend fun networkIdByName(name: String): Long? = dao.networkByName(name)?.id

    /** Removal of FEED data ("Disable and delete"): the user's favorites and networks with a profile remain. */
    internal suspend fun deleteFeedData() {
        dao.deleteFeedChannels()
        for (n in dao.allNetworks()) {
            if (n.origin == DirectoryOrigin.FEED.name && n.profileId == null && dao.channelCount(n.id) == 0) dao.deleteNetwork(n.id)
        }
    }

    private suspend fun upsertChannel(
        networkId: Long,
        name: String,
        origin: DirectoryOrigin,
        t: Long,
        topic: String? = null,
        users: Int? = null,
        touchInfo: Boolean = false,
        feedRemoved: Boolean = false,
    ) {
        val key = GlobalIndexFormat.asciiLower(name)
        val existing = dao.channel(networkId, key)
        if (existing == null) {
            dao.insertChannel(
                DirectoryChannelEntity(
                    0, networkId, name, key, topic, users, origin.name, favorite = false, excluded = false,
                    removedAt = if (origin == DirectoryOrigin.FEED && feedRemoved) t else null, updatedAt = t,
                ),
            )
            return
        }
        val newOrigin = DirectoryOrigin.stronger(existing.origin, origin)
        val removedAt = when {
            newOrigin != DirectoryOrigin.FEED.name -> null
            origin == DirectoryOrigin.FEED -> if (feedRemoved) existing.removedAt ?: t else null
            else -> existing.removedAt
        }
        dao.updateChannel(
            existing.copy(
                name = if (DirectoryOrigin.of(existing.origin).rank <= origin.rank) name else existing.name,
                topic = if (touchInfo) topic else existing.topic,
                users = if (touchInfo) users else existing.users,
                origin = newOrigin, removedAt = removedAt, updatedAt = t,
            ),
        )
    }

    // ------------------------------------------------------------ download

    /**
     * Profile to download a pack (M6_DESIGN §4): `profile_id > 0` is already a
     * profile; for a feed, the profile with the same host (case-insensitive)
     * is used or one is created from the directory (network name, host, port,
     * TLS, global random nick, no secrets, origin DIRECTORY) and linked
     * to the network. Serialized: no duplicate creation.
     */
    suspend fun resolveProfile(packProfileId: Long): ProfileResolution? = resolveLock.withLock {
        if (packProfileId > 0) {
            val p = servers.get(packProfileId) ?: return@withLock null
            return@withLock ProfileResolution(p.id, p.name, created = false)
        }
        val net = dao.network(-packProfileId) ?: return@withLock null
        net.profileId?.let { pid -> servers.get(pid)?.let { return@withLock ProfileResolution(it.id, it.name, created = false) } }
        servers.findByHost(net.host)?.let { p ->
            dao.updateNetwork(net.copy(profileId = p.id, origin = DirectoryOrigin.USER.name))
            return@withLock ProfileResolution(p.id, p.name, created = false)
        }
        val profile = ServerProfile(name = net.name, host = net.host, port = net.port, tls = net.tls, nick = null, origin = ProfileOrigin.DIRECTORY)
        if (ServerProfileValidator.validate(profile).isNotEmpty()) return@withLock null
        val id = servers.save(profile)
        dao.updateNetwork(net.copy(profileId = id, origin = DirectoryOrigin.USER.name))
        ProfileResolution(id, net.name, created = true)
    }

    companion object {
        const val LIST_INTERVAL_MS = 24L * 60 * 60 * 1000
        fun hostKey(host: String): String = host.trim().trimEnd('.').lowercase(Locale.ROOT)
    }
}
