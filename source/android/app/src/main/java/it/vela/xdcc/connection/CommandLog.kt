package it.vela.xdcc.connection

import it.vela.xdcc.download.SecurityNotice
import it.vela.xdcc.irc.Direction
import it.vela.xdcc.irc.Explanation
import it.vela.xdcc.irc.IrcEvent
import it.vela.xdcc.irc.LearnTopic
import it.vela.xdcc.irc.Severity
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.concurrent.atomic.AtomicLong

/** Command panel entry: already masked, with a structured explanation. */
data class PanelEntry(
    val id: Long,
    val atMs: Long,
    val networkId: String,
    val serverName: String,
    val direction: Direction,
    val command: String,
    val wireText: String,
    val explanation: Explanation,
    val origin: String?,
) {
    val isError: Boolean get() = explanation.severity == Severity.ERROR
    val isXdccOrDcc: Boolean get() = explanation.topic in XDCC_TOPICS || explanation.templateId.contains("xdcc")

    companion object {
        private val XDCC_TOPICS = setOf(LearnTopic.DCC_SEND, LearnTopic.DCC_RESUME_ACCEPT, LearnTopic.DCC_BLOCKED, LearnTopic.RESUME_REJECTED)
    }
}

/**
 * In-memory traffic log: last [capacity] entries,
 * fed by the typed events of core-irc, never by parsing logs.
 * Nothing is written to disk (saving logs is a separate, explicit export action).
 */
class CommandLog(private val capacity: Int = 500) {
    private val seq = AtomicLong()
    private val _entries = MutableStateFlow<List<PanelEntry>>(emptyList())
    val entries: StateFlow<List<PanelEntry>> = _entries.asStateFlow()

    private val _examples = MutableStateFlow<Map<LearnTopic, PanelEntry>>(emptyMap())
    /** Last real example seen for each learning card. */
    val examples: StateFlow<Map<LearnTopic, PanelEntry>> = _examples.asStateFlow()

    @Synchronized
    fun record(event: IrcEvent.Traffic, serverName: String) {
        val e = PanelEntry(
            id = seq.incrementAndGet(),
            atMs = event.atMs,
            networkId = event.networkId,
            serverName = serverName,
            direction = event.direction,
            command = event.message.command,
            wireText = event.explanation.maskedRaw,
            explanation = event.explanation,
            origin = event.origin,
        )
        val list = _entries.value
        _entries.value = if (list.size >= capacity) list.drop(list.size - capacity + 1) + e else list + e
        e.explanation.topic?.let { t -> _examples.value = _examples.value + (t to e) }
    }

    /**
     * Security warning from the download engine (DCC offer blocked or
     * unsolicited, Security section of the command panel): same panel entry,
     * with the original line already masked by the engine.
     */
    @Synchronized
    fun recordNotice(notice: SecurityNotice, serverName: String) {
        val topic = if (notice.templateId == "explain.security.dcc_blocked") LearnTopic.DCC_BLOCKED else LearnTopic.DCC_SEND
        val e = PanelEntry(
            id = seq.incrementAndGet(),
            atMs = notice.atMs,
            networkId = notice.networkId,
            serverName = serverName,
            direction = Direction.IN,
            command = "DCC",
            wireText = notice.rawLine,
            explanation = Explanation(notice.templateId, notice.args, topic, Severity.SECURITY, notice.rawLine, emptyList()),
            origin = "security",
        )
        val list = _entries.value
        _entries.value = if (list.size >= capacity) list.drop(list.size - capacity + 1) + e else list + e
        _examples.value = _examples.value + (topic to e)
    }

    fun find(id: Long): PanelEntry? = _entries.value.firstOrNull { it.id == id }
}
