package it.vela.xdcc.dcc

/** Download states (CONTRACTS §1, binding enum). */
enum class DownloadState {
    QUEUED_LOCAL, CONNECTING, JOINING, REQUEST_SENT, QUEUED_BOT, OFFER_RECEIVED, TRANSFERRING,
    PAUSED_USER, PAUSED_NETWORK, WAITING_RESUME, COMPLETED, FAILED_RETRYABLE, FAILED_FINAL, CANCELLED;

    val terminal: Boolean get() = this == COMPLETED || this == FAILED_FINAL || this == CANCELLED
}

/** Events entering the state machine: user commands, IRC/DCC events, timers. */
enum class DownloadEvent {
    SLOT_AVAILABLE,
    USER_CANCEL,
    REGISTERED,
    NETWORK_ERROR,
    JOIN_CONFIRMED,
    CHANNEL_ERROR,
    QUEUE_NOTICE,
    OFFER_RECEIVED,
    INVALID_PACK_NOTICE,
    OFFER_TIMEOUT,
    DISCONNECTED,
    VALIDATION_OK,
    VALIDATION_FAILED,
    TRANSFER_COMPLETE,
    USER_PAUSE,
    NETWORK_LOST,
    DISK_FULL,
    USER_RESUME,
    NETWORK_BACK,
    RESUME_ACCEPTED,
    RESUME_REJECTED,
    RETRY,
    PROCESS_RESTARTED,
}

/** Actions the engine must perform after a transition. */
enum class DownloadAction {
    OPEN_CONNECTION,
    SEND_JOIN,
    SEND_REQUEST,
    SAVE_QUEUE_POSITION,
    VALIDATE_OFFER,
    OPEN_TRANSFER,
    VERIFY_AND_PUBLISH,
    CLOSE_TRANSFER_KEEP_PART,
    SEND_RESUME,
    SCHEDULE_RETRY,
    REMOVE_FROM_QUEUE,
    ASK_DELETE_PART,
    ASK_RESTART_OR_CANCEL,
    NOTIFY_USER,
    WARN_QUEUE_POSITION_LOST,
}

/** Context needed for conditional transitions. */
data class DownloadContext(
    val hasChannel: Boolean = true,
    val hasPart: Boolean = false,
    val attempts: Int = 0,
    val maxAttempts: Int = 3,
)

data class DownloadTransition(
    val from: DownloadState,
    val event: DownloadEvent,
    val to: DownloadState,
    val actions: List<DownloadAction>,
)

/**
 * Transition table of CONTRACTS §1 as a pure function. Returns
 * null for events not expected in the current state: the caller
 * records and ignores them (never implicit transitions).
 *
 * Additions approved in DECISIONS D-003 (points 7, 8, 9, 10) and D-017:
 * missing channel, offer/NOTICE in WAITING_RESUME, recovery after kill for
 * all states, user cancellation from every non-terminal state.
 */
object DownloadStateMachine {
    private fun t(from: DownloadState, e: DownloadEvent, to: DownloadState, vararg a: DownloadAction) =
        DownloadTransition(from, e, to, a.toList())

    fun next(state: DownloadState, event: DownloadEvent, ctx: DownloadContext = DownloadContext()): DownloadTransition? {
        if (state.terminal) return null
        if (event == DownloadEvent.PROCESS_RESTARTED) return recover(state, ctx)
        if (event == DownloadEvent.USER_CANCEL) {
            return when (state) {
                DownloadState.QUEUED_LOCAL -> t(state, event, DownloadState.CANCELLED, DownloadAction.REMOVE_FROM_QUEUE)
                DownloadState.TRANSFERRING -> t(state, event, DownloadState.CANCELLED, DownloadAction.CLOSE_TRANSFER_KEEP_PART, DownloadAction.ASK_DELETE_PART)
                else -> t(state, event, DownloadState.CANCELLED, *(if (ctx.hasPart) arrayOf(DownloadAction.ASK_DELETE_PART) else emptyArray()))
            }
        }
        return when (state) {
            DownloadState.QUEUED_LOCAL -> when (event) {
                DownloadEvent.SLOT_AVAILABLE -> t(state, event, DownloadState.CONNECTING, DownloadAction.OPEN_CONNECTION)
                else -> null
            }
            DownloadState.CONNECTING -> when (event) {
                DownloadEvent.REGISTERED ->
                    if (ctx.hasChannel) t(state, event, DownloadState.JOINING, DownloadAction.SEND_JOIN)
                    else t(state, event, DownloadState.REQUEST_SENT, DownloadAction.SEND_REQUEST)
                DownloadEvent.NETWORK_ERROR -> t(state, event, DownloadState.FAILED_RETRYABLE, DownloadAction.SCHEDULE_RETRY)
                else -> null
            }
            DownloadState.JOINING -> when (event) {
                DownloadEvent.JOIN_CONFIRMED -> t(state, event, DownloadState.REQUEST_SENT, DownloadAction.SEND_REQUEST)
                DownloadEvent.CHANNEL_ERROR -> t(state, event, DownloadState.FAILED_FINAL, DownloadAction.NOTIFY_USER)
                DownloadEvent.NETWORK_ERROR, DownloadEvent.DISCONNECTED -> t(state, event, DownloadState.FAILED_RETRYABLE, DownloadAction.SCHEDULE_RETRY)
                else -> null
            }
            DownloadState.REQUEST_SENT -> when (event) {
                DownloadEvent.QUEUE_NOTICE -> t(state, event, DownloadState.QUEUED_BOT, DownloadAction.SAVE_QUEUE_POSITION)
                DownloadEvent.OFFER_RECEIVED -> t(state, event, DownloadState.OFFER_RECEIVED, DownloadAction.VALIDATE_OFFER)
                DownloadEvent.INVALID_PACK_NOTICE -> t(state, event, DownloadState.FAILED_FINAL, DownloadAction.NOTIFY_USER)
                DownloadEvent.OFFER_TIMEOUT -> t(state, event, DownloadState.FAILED_RETRYABLE, DownloadAction.SCHEDULE_RETRY)
                DownloadEvent.DISCONNECTED -> t(state, event, DownloadState.FAILED_RETRYABLE, DownloadAction.SCHEDULE_RETRY)
                else -> null
            }
            DownloadState.QUEUED_BOT -> when (event) {
                DownloadEvent.OFFER_RECEIVED -> t(state, event, DownloadState.OFFER_RECEIVED, DownloadAction.VALIDATE_OFFER)
                DownloadEvent.QUEUE_NOTICE -> t(state, event, DownloadState.QUEUED_BOT, DownloadAction.SAVE_QUEUE_POSITION)
                DownloadEvent.DISCONNECTED -> t(state, event, DownloadState.WAITING_RESUME, DownloadAction.WARN_QUEUE_POSITION_LOST)
                else -> null
            }
            DownloadState.OFFER_RECEIVED -> when (event) {
                DownloadEvent.VALIDATION_OK -> t(state, event, DownloadState.TRANSFERRING, DownloadAction.OPEN_TRANSFER)
                DownloadEvent.VALIDATION_FAILED -> t(state, event, DownloadState.FAILED_FINAL, DownloadAction.NOTIFY_USER)
                else -> null
            }
            DownloadState.TRANSFERRING -> when (event) {
                DownloadEvent.TRANSFER_COMPLETE -> t(state, event, DownloadState.COMPLETED, DownloadAction.VERIFY_AND_PUBLISH, DownloadAction.NOTIFY_USER)
                DownloadEvent.USER_PAUSE -> t(state, event, DownloadState.PAUSED_USER, DownloadAction.CLOSE_TRANSFER_KEEP_PART)
                DownloadEvent.NETWORK_LOST, DownloadEvent.DISCONNECTED ->
                    t(state, event, DownloadState.PAUSED_NETWORK, DownloadAction.CLOSE_TRANSFER_KEEP_PART, DownloadAction.SCHEDULE_RETRY)
                DownloadEvent.DISK_FULL -> t(state, event, DownloadState.PAUSED_USER, DownloadAction.CLOSE_TRANSFER_KEEP_PART, DownloadAction.NOTIFY_USER)
                else -> null
            }
            DownloadState.PAUSED_USER -> when (event) {
                DownloadEvent.USER_RESUME -> t(state, event, DownloadState.WAITING_RESUME, DownloadAction.SEND_REQUEST)
                else -> null
            }
            DownloadState.PAUSED_NETWORK -> when (event) {
                DownloadEvent.NETWORK_BACK, DownloadEvent.USER_RESUME -> t(state, event, DownloadState.WAITING_RESUME, DownloadAction.SEND_REQUEST)
                else -> null
            }
            DownloadState.WAITING_RESUME -> when (event) {
                // D-003/8: the bot resends the offer; reply with DCC RESUME at the .part offset.
                DownloadEvent.OFFER_RECEIVED ->
                    if (ctx.hasPart) t(state, event, DownloadState.WAITING_RESUME, DownloadAction.SEND_RESUME)
                    else t(state, event, DownloadState.OFFER_RECEIVED, DownloadAction.VALIDATE_OFFER)
                DownloadEvent.QUEUE_NOTICE -> t(state, event, DownloadState.QUEUED_BOT, DownloadAction.SAVE_QUEUE_POSITION)
                DownloadEvent.RESUME_ACCEPTED -> t(state, event, DownloadState.TRANSFERRING, DownloadAction.OPEN_TRANSFER)
                // D-003/9: rejection = ACCEPT timeout or new offer without ACCEPT.
                DownloadEvent.RESUME_REJECTED -> t(state, event, DownloadState.FAILED_RETRYABLE, DownloadAction.ASK_RESTART_OR_CANCEL)
                DownloadEvent.INVALID_PACK_NOTICE -> t(state, event, DownloadState.FAILED_FINAL, DownloadAction.NOTIFY_USER)
                DownloadEvent.DISCONNECTED -> t(state, event, DownloadState.PAUSED_NETWORK, DownloadAction.SCHEDULE_RETRY)
                else -> null
            }
            DownloadState.FAILED_RETRYABLE -> when (event) {
                DownloadEvent.RETRY ->
                    if (ctx.attempts < ctx.maxAttempts) t(state, event, DownloadState.QUEUED_LOCAL)
                    else t(state, event, DownloadState.FAILED_FINAL, DownloadAction.NOTIFY_USER)
                else -> null
            }
            else -> null
        }
    }

    /** Recovery after the process is killed (CONTRACTS §1 last row + D-003/10). */
    private fun recover(state: DownloadState, ctx: DownloadContext): DownloadTransition? {
        val e = DownloadEvent.PROCESS_RESTARTED
        return when (state) {
            DownloadState.TRANSFERRING, DownloadState.REQUEST_SENT, DownloadState.QUEUED_BOT ->
                t(state, e, DownloadState.PAUSED_NETWORK)
            DownloadState.CONNECTING, DownloadState.JOINING -> t(state, e, DownloadState.QUEUED_LOCAL)
            DownloadState.OFFER_RECEIVED, DownloadState.WAITING_RESUME ->
                t(state, e, if (ctx.hasPart) DownloadState.PAUSED_NETWORK else DownloadState.QUEUED_LOCAL)
            else -> null // QUEUED_LOCAL, PAUSED_*, FAILED_RETRYABLE stay as they are
        }
    }
}
