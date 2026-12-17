package it.vela.xdcc.connection

import it.vela.xdcc.Brand
import it.vela.xdcc.data.ServerProfile
import it.vela.xdcc.data.SettingsRepository
import it.vela.xdcc.irc.ChannelListResult
import it.vela.xdcc.irc.ChannelSpec
import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.irc.ErrorCode
import it.vela.xdcc.irc.IrcClient
import it.vela.xdcc.irc.IrcConfig
import it.vela.xdcc.irc.IrcEvent
import it.vela.xdcc.irc.SaslPlain
import it.vela.xdcc.irc.SocketTransportFactory
import it.vela.xdcc.irc.TransportFactory
import it.vela.xdcc.download.IrcClientLink
import it.vela.xdcc.download.IrcLink
import it.vela.xdcc.download.NetworkGateway
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class ConnectionInfo(
    val profileId: Long,
    val serverName: String,
    val state: ConnState,
    val nick: String?,
    val lastError: ErrorCode?,
)

/**
 * Owner of the process's IRC connections. The ConnectionService
 * (foreground, dataSync type) stays active as long as at least one
 * connection is not disconnected and stops by itself when there are none
 * left (DECISIONS D-011). The UI observes [connections] and sends commands.
 */
class ConnectionManager(
    private val scope: CoroutineScope,
    private val settings: SettingsRepository,
    private val log: CommandLog,
    private val onActiveCountChanged: (Int) -> Unit,
    private val transportFactory: TransportFactory = SocketTransportFactory(),
    /** Loads a profile (secrets decrypted) for connections started by a download. */
    private val profileLoader: suspend (Long) -> ServerProfile? = { null },
    /** Every traffic line, for indexing announcements (SourceSync). */
    private val onTraffic: (Long, IrcEvent.Traffic) -> Unit = { _, _ -> },
    /** true if the automatic LIST must be sent after registration (setting + 24 h per network, D-048). */
    private val autoListDue: suspend (Long) -> Boolean = { false },
    /** LIST response (complete or partial) to bring into the directory. */
    private val onChannelList: suspend (Long, ChannelListResult) -> Unit = { _, _ -> },
) : NetworkGateway {
    private class Entry(val client: IrcClient, val job: Job, val link: IrcClientLink)

    private val clients = HashMap<Long, Entry>()
    private val _connections = MutableStateFlow<Map<Long, ConnectionInfo>>(emptyMap())
    val connections: StateFlow<Map<Long, ConnectionInfo>> = _connections.asStateFlow()

    private val _listProgress = MutableStateFlow<Map<Long, Int>>(emptyMap())
    /** Channels received from the LIST in progress, per profile. */
    val listProgress: StateFlow<Map<Long, Int>> = _listProgress.asStateFlow()
    private val _listResults = MutableStateFlow<Map<Long, ChannelListResult>>(emptyMap())
    /** Last LIST finished in this app session, per profile (complete or partial, `IRC-LIST`). */
    val listResults: StateFlow<Map<Long, ChannelListResult>> = _listResults.asStateFlow()

    val activeCount: Int get() = _connections.value.values.count { it.state != ConnState.DISCONNECTED && it.state != ConnState.FAILED_FINAL }

    /** Profile with secrets already decrypted by the repository. */
    suspend fun connect(profile: ServerProfile) {
        disconnect(profile.id)
        val s = settings.settings.first()
        val globalNick = settings.ensureGlobalNick()
        val nick = profile.nick ?: globalNick
        val cfg = IrcConfig(
            networkId = profile.id.toString(),
            host = profile.host,
            port = profile.port,
            tls = profile.tls,
            nick = nick,
            altNick = profile.altNick ?: "${nick}_",
            username = profile.username,
            realname = profile.realname,
            serverPassword = profile.secrets.serverPassword,
            sasl = profile.saslAccount?.let { acct -> profile.secrets.saslPassword?.let { SaslPlain(acct, it) } },
            performCommands = profile.secrets.performCommands,
            autoJoin = profile.autoJoin.map { ChannelSpec(it, profile.secrets.channelKeys[it]) },
            invisible = s.invisibleMode,
            versionReply = Brand.versionReply(),
        )
        val client = IrcClient(cfg, scope, transportFactory)
        _connections.update { it + (profile.id to ConnectionInfo(profile.id, profile.name, ConnState.DISCONNECTED, null, null)) }
        // UNDISPATCHED: the event subscription happens before start(), so no event is lost.
        val job = scope.launch(start = CoroutineStart.UNDISPATCHED) {
            launch { client.currentNick.collect { n -> updateInfo(profile.id) { it.copy(nick = n) } } }
            launch {
                client.listProgress.collect { n ->
                    _listProgress.update { m -> if (n == null) m - profile.id else m + (profile.id to n) }
                }
            }
            client.events.collect { ev ->
                when (ev) {
                    is IrcEvent.Traffic -> {
                        log.record(ev, profile.name)
                        onTraffic(profile.id, ev)
                    }
                    is IrcEvent.State -> {
                        updateInfo(profile.id) {
                            val err = when {
                                ev.error != null -> ev.error
                                ev.transition.to == ConnState.CONNECTED -> null
                                else -> it.lastError
                            }
                            it.copy(state = ev.transition.to, lastError = err)
                        }
                        onActiveCountChanged(activeCount)
                        if (ev.transition.to == ConnState.CONNECTED) {
                            launch { if (autoListDue(profile.id)) loadChannelList(profile.id) }
                        }
                    }
                }
            }
        }
        synchronized(clients) { clients[profile.id] = Entry(client, job, IrcClientLink(cfg.networkId, client)) }
        client.start()
    }

    suspend fun disconnect(profileId: Long) {
        val entry = synchronized(clients) { clients.remove(profileId) } ?: return
        entry.client.stop()
        entry.job.cancel()
        updateInfo(profileId) { it.copy(state = ConnState.DISCONNECTED) }
        onActiveCountChanged(activeCount)
    }

    suspend fun disconnectAll() {
        val ids = synchronized(clients) { clients.keys.toList() }
        ids.forEach { disconnect(it) }
    }

    /** Manual send from the console (after user confirmation in the UI). */
    suspend fun sendRaw(profileId: Long, line: String) {
        val client = synchronized(clients) { clients[profileId]?.client } ?: throw IllegalStateException("not connected")
        client.sendRaw(line, origin = "console")
    }

    /**
     * LIST on the profile's registered connection (automatic or confirmed "Load
     * channel list"). null if not connected or if a LIST is already in progress.
     */
    suspend fun loadChannelList(profileId: Long): ChannelListResult? {
        val client = synchronized(clients) { clients[profileId]?.client } ?: return null
        val r = client.requestChannelList() ?: return null
        onChannelList(profileId, r)
        _listResults.update { it + (profileId to r) }
        return r
    }

    /**
     * Connection for a download (NetworkGateway): reuses the active one or
     * opens the user's profile and waits for registration. null if the
     * profile does not exist or the connection fails permanently.
     */
    override suspend fun ensureConnected(networkId: String): IrcLink? {
        val id = networkId.toLongOrNull() ?: return null
        val existing = synchronized(clients) { clients[id] }
        if (existing == null) {
            val profile = profileLoader(id) ?: return null
            connect(profile)
        }
        val entry = synchronized(clients) { clients[id] } ?: return null
        // The caller (DownloadEngine) bounds the wait with its own connection timeout.
        val final = entry.client.state.first { it == ConnState.CONNECTED || it == ConnState.FAILED_FINAL }
        return if (final == ConnState.CONNECTED) entry.link else null
    }

    override fun linkIfConnected(networkId: String): IrcLink? {
        val id = networkId.toLongOrNull() ?: return null
        val entry = synchronized(clients) { clients[id] } ?: return null
        return if (entry.client.state.value == ConnState.CONNECTED) entry.link else null
    }

    private fun updateInfo(id: Long, f: (ConnectionInfo) -> ConnectionInfo) {
        _connections.update { m -> m[id]?.let { m + (id to f(it)) } ?: m }
    }
}
