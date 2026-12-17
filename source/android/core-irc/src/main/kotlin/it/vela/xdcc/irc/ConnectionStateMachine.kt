package it.vela.xdcc.irc

import kotlin.random.Random

/** Connection states per network (CONTRACTS §6). */
enum class ConnState { DISCONNECTED, CONNECTING, REGISTERING, CONNECTED, RECONNECT_WAIT, FAILED_FINAL }

/** Events that drive the connection state machine. */
sealed interface ConnEvent {
    data object Start : ConnEvent
    data object SocketOpened : ConnEvent
    data object Registered : ConnEvent
    data class Failure(val code: ErrorCode, val waitAtLeastMs: Long? = null) : ConnEvent
    data object RetryTimerFired : ConnEvent
    data object UserStop : ConnEvent
}

/** Recorded transition (previous state, event, new state, reconnect delay). */
data class ConnTransition(
    val from: ConnState,
    val event: ConnEvent,
    val to: ConnState,
    val retryInMs: Long? = null,
    val ignored: Boolean = false,
)

/**
 * Exponential backoff with jitter (CONTRACTS §6): base 5 s, cap 5 min.
 * "Equal jitter": delay in [d/2, d], with d = min(cap, base·2^attempt).
 */
class ReconnectPolicy(
    private val baseMs: Long = 5_000,
    private val capMs: Long = 300_000,
    private val random: Random = Random.Default,
) {
    fun delayFor(attempt: Int): Long {
        val exp = if (attempt >= 20) capMs else minOf(capMs, baseMs shl attempt)
        val half = exp / 2
        return half + random.nextLong(0, half + 1)
    }
}

/**
 * Nick fallback during registration (CONTRACTS §6): primary, alternate,
 * then an increasing numeric suffix on the primary (max 5 attempts), then
 * exhausted. Never infinite loops.
 */
class NickFallback(private val primary: String, private val alternate: String?) {
    private val sequence: List<String> = buildList {
        add(primary)
        if (!alternate.isNullOrBlank() && !alternate.equals(primary, ignoreCase = true)) add(alternate)
        for (i in 1..MAX_SUFFIX_ATTEMPTS) add("$primary$i")
    }
    private var index = 0

    val current: String get() = sequence[index]

    /** Next nick after a 433, or null if the attempts are exhausted. */
    fun next(): String? = if (index + 1 < sequence.size) sequence[++index] else null

    fun reset() {
        index = 0
    }

    companion object {
        const val MAX_SUFFIX_ATTEMPTS = 5
    }
}

/**
 * Pure connection state machine: no I/O, only decisions.
 * Events not expected in the current state are ignored and recorded.
 */
class ConnectionStateMachine(private val policy: ReconnectPolicy = ReconnectPolicy()) {
    var state: ConnState = ConnState.DISCONNECTED
        private set
    private var attempt = 0

    fun handle(event: ConnEvent): ConnTransition {
        val from = state
        val to: ConnState?
        var retry: Long? = null
        when (event) {
            ConnEvent.Start -> to = if (from in setOf(ConnState.DISCONNECTED, ConnState.FAILED_FINAL)) {
                attempt = 0
                ConnState.CONNECTING
            } else null
            ConnEvent.SocketOpened -> to = if (from == ConnState.CONNECTING) ConnState.REGISTERING else null
            ConnEvent.Registered -> to = if (from == ConnState.REGISTERING) {
                attempt = 0 // backoff reset after successful registration
                ConnState.CONNECTED
            } else null
            is ConnEvent.Failure -> to = if (from in setOf(ConnState.CONNECTING, ConnState.REGISTERING, ConnState.CONNECTED)) {
                when (event.code.errorClass) {
                    ErrorClass.RETRYABLE -> {
                        val d = policy.delayFor(attempt++)
                        retry = maxOf(d, event.waitAtLeastMs ?: 0)
                        ConnState.RECONNECT_WAIT
                    }
                    ErrorClass.FINAL, ErrorClass.USER_ACTION -> ConnState.FAILED_FINAL
                }
            } else null
            ConnEvent.RetryTimerFired -> to = if (from == ConnState.RECONNECT_WAIT) ConnState.CONNECTING else null
            ConnEvent.UserStop -> to = if (from != ConnState.DISCONNECTED) ConnState.DISCONNECTED else null
        }
        if (to == null) return ConnTransition(from, event, from, ignored = true)
        state = to
        return ConnTransition(from, event, to, retry)
    }
}
