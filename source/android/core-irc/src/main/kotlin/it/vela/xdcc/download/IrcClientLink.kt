package it.vela.xdcc.download

import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.irc.IrcClient
import it.vela.xdcc.irc.IrcEvent
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow

/** Adapter [IrcClient] → [IrcLink] used by the download engine. */
class IrcClientLink(override val networkId: String, private val client: IrcClient) : IrcLink {
    override val events: SharedFlow<IrcEvent> get() = client.events
    override val state: StateFlow<ConnState> get() = client.state
    override val nick: StateFlow<String?> get() = client.currentNick
    override val joinedChannels: StateFlow<Set<String>> get() = client.joinedChannels
    override val localAddress: java.net.InetAddress? get() = client.localAddress
    override suspend fun send(line: String, origin: String) = client.sendRaw(line, origin)
}
