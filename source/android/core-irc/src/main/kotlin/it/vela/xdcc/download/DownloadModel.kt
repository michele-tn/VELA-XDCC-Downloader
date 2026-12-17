package it.vela.xdcc.download

import it.vela.xdcc.dcc.DownloadState
import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.irc.IrcEvent
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import java.io.OutputStream

/** User request: a pack from a bot on a network (profile), optional channel. */
data class DownloadRequest(
    val networkId: String,
    val serverName: String,
    val channel: String?,
    val bot: String,
    val pack: Int,
    /** Name declared by the source (announce/packlist), informational only until the offer arrives. */
    val listedName: String?,
    val listedSize: Long?,
)

/**
 * Persisted state of a download (CONTRACTS §2): state only, offset at
 * pause/completion and metadata. Volatile progress lives in [DownloadProgress].
 */
data class DownloadRecord(
    val id: Long,
    val request: DownloadRequest,
    val state: DownloadState,
    /** Sanitized file name of the accepted offer (or of the listing until the offer arrives). */
    val fileName: String?,
    val size: Long?,
    val offset: Long,
    val queuePosition: Int?,
    /** `AREA-NNN` code of the last error/warning, null if none. */
    val errorCode: String?,
    val errorDetail: String?,
    val attempts: Int,
    val createdAt: Long,
    val updatedAt: Long,
    /** Opaque reference to the published file (SAF URI on Android). */
    val resultRef: String? = null,
)

data class DownloadProgress(val position: Long, val bytesPerSecond: Long)

/** Diagnostic log entry (CONTRACTS §1: every transition is recorded). */
data class TransitionLog(val downloadId: Long, val from: DownloadState, val event: String, val to: DownloadState?, val atMs: Long, val note: String?)

/** Download persistence (Room on Android). Never called per chunk. */
interface DownloadStore {
    suspend fun create(record: DownloadRecord): Long
    suspend fun update(record: DownloadRecord)
    suspend fun loadAll(): List<DownloadRecord>
    suspend fun log(entry: TransitionLog)
    /** Removal from the list (finished downloads only, on user request). */
    suspend fun delete(id: Long)
}

sealed interface PublishResult {
    data class Published(val ref: String) : PublishResult
    data class Failed(val code: String, val detail: String) : PublishResult
}

/**
 * Storage of partial files and publication (CONTRACTS §15): the `.part`
 * lives in a private area; [publish] verifies the size and makes
 * the file visible in the user-chosen destination only after successful verification.
 */
interface PartStorage {
    /** Free bytes where the `.part` lives, null if not determinable. */
    fun freeBytes(): Long?
    fun partLength(downloadId: Long, fileName: String): Long
    /** Opens the `.part` truncated to [offset] and positioned at the end: single writer. */
    fun openPart(downloadId: Long, fileName: String, offset: Long): OutputStream
    fun publish(downloadId: Long, fileName: String, expectedSize: Long?): PublishResult
    fun deletePart(downloadId: Long, fileName: String)
    /** Is the destination configured and writable? */
    fun destinationReady(): Boolean
}

/** IRC connection used by the engine: events, state, sending. */
interface IrcLink {
    val networkId: String
    val events: SharedFlow<IrcEvent>
    val state: StateFlow<ConnState>
    val nick: StateFlow<String?>
    val joinedChannels: StateFlow<Set<String>>
    /** Local address of the IRC connection: the one communicated to the bot in passive DCC. */
    val localAddress: java.net.InetAddress? get() = null
    suspend fun send(line: String, origin: String)
}

/** Provides (opening it if needed) the connection to a user-configured network. */
interface NetworkGateway {
    /** Returns the registered link (state CONNECTED) or null if it fails within the timeout. */
    suspend fun ensureConnected(networkId: String): IrcLink?
    fun linkIfConnected(networkId: String): IrcLink?
}

/** Security event for the explanation panel (CONTRACTS §15). */
data class SecurityNotice(
    val networkId: String,
    val templateId: String,
    val args: Map<String, String>,
    val rawLine: String,
    val atMs: Long,
)

/** Timeouts and limits (CONTRACTS §1, with contractual defaults). */
data class EngineConfig(
    val connectTimeoutMs: Long = 45_000,
    val joinTimeoutMs: Long = 30_000,
    val offerTimeoutMs: Long = 120_000,
    val resumeTimeoutMs: Long = 30_000,
    val sameBotDelayMs: Long = 5_000,
    val maxActive: Int = 2,
    val maxAttempts: Int = 3,
    val retryBaseMs: Long = 5_000,
    /** Active DCC connection to the bot. */
    val dccConnectTimeoutMs: Int = 30_000,
    /** No bytes received for this long = stalled transfer. */
    val inactivityTimeoutMs: Int = 60_000,
    /** Standard DCC ACKs; false = "turbo" mode (no ACKs sent). */
    val sendAcks: Boolean = true,
    /** Port range for passive DCC and wait for the bot's connection. */
    val passivePortMin: Int = 49_152,
    val passivePortMax: Int = 49_200,
    val passiveAcceptTimeoutMs: Int = 60_000,
)

/**
 * DCC offer that arrived without a request (CONTRACTS §15): never auto-accepted,
 * it waits for the user's decision until [expiresAt].
 */
data class UnexpectedOffer(
    val id: Long,
    val networkId: String,
    val nick: String,
    val fileName: String,
    val size: Long?,
    val passive: Boolean,
    val receivedAt: Long,
    val expiresAt: Long,
)
