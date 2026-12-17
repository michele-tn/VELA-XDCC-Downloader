package it.vela.xdcc.dcc

import java.io.IOException
import java.io.OutputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException

fun interface DccSocketFactory {
    fun connect(address: InetAddress, port: Int, timeoutMs: Int): Socket
}

object PlainDccSocketFactory : DccSocketFactory {
    override fun connect(address: InetAddress, port: Int, timeoutMs: Int): Socket =
        Socket().apply { connect(InetSocketAddress(address, port), timeoutMs) }
}

data class ReceiverConfig(
    val connectTimeoutMs: Int = 30_000,
    val inactivityTimeoutMs: Int = 60_000,
    /** Standard ACKs enabled; "turbo" = false. */
    val sendAcks: Boolean = true,
    val bufferSize: Int = 64 * 1024,
)

sealed interface ReceiveResult {
    /** [verified] = the expected size was known and matches. */
    data class Completed(val position: Long, val verified: Boolean) : ReceiveResult
    data class Interrupted(val position: Long, val error: DccError) : ReceiveResult
    data class Cancelled(val position: Long) : ReceiveResult
}

/**
 * Active DCC SEND receive: connects to the sender, writes the bytes to
 * [sink] starting at [offset] (the caller has already positioned the partial
 * file) and sends 32-bit ACKs with the current position
 * ([DccAck], modulo 2^32 beyond 4 GB). Blocking: must run on an I/O
 * thread. A single writer per `.part` (CONTRACTS §3): the sink belongs
 * to the caller and is not closed here.
 */
class DccReceiver(
    private val sockets: DccSocketFactory = PlainDccSocketFactory,
    private val config: ReceiverConfig = ReceiverConfig(),
) {
    /** Active DCC: connect to the [address]:[port] given by the bot. */
    fun receive(
        address: InetAddress,
        port: Int,
        offset: Long,
        expectedSize: Long?,
        sink: OutputStream,
        onProgress: (position: Long) -> Unit,
        cancelled: () -> Boolean,
        /** Receives the open socket: closing it immediately interrupts a blocked read (pause/cancel). */
        onConnected: (java.io.Closeable) -> Unit = {},
        cfg: ReceiverConfig = config,
    ): ReceiveResult {
        val socket = try {
            sockets.connect(address, port, cfg.connectTimeoutMs)
        } catch (e: IOException) {
            return ReceiveResult.Interrupted(offset, DccError.CONNECT)
        }
        onConnected(socket)
        return transfer(socket, offset, expectedSize, sink, onProgress, cancelled, cfg)
    }

    /**
     * Passive/reverse DCC: [listener] is already open and communicated to the bot;
     * a single connection is awaited within [acceptTimeoutMs]. If the bot
     * does not arrive the error is [DccError.NAT]: the typical case is an address
     * not reachable from the Internet. The listener is closed.
     */
    fun receivePassive(
        listener: ServerSocket,
        acceptTimeoutMs: Int,
        offset: Long,
        expectedSize: Long?,
        sink: OutputStream,
        onProgress: (position: Long) -> Unit,
        cancelled: () -> Boolean,
        onConnected: (java.io.Closeable) -> Unit = {},
        cfg: ReceiverConfig = config,
    ): ReceiveResult {
        onConnected(listener)
        val socket = try {
            listener.use { it.soTimeout = acceptTimeoutMs; it.accept() }
        } catch (e: SocketTimeoutException) {
            return ReceiveResult.Interrupted(offset, DccError.NAT)
        } catch (e: IOException) {
            return if (cancelled()) ReceiveResult.Cancelled(offset) else ReceiveResult.Interrupted(offset, DccError.NAT)
        }
        onConnected(socket)
        return transfer(socket, offset, expectedSize, sink, onProgress, cancelled, cfg)
    }

    private fun transfer(
        socket: Socket,
        offset: Long,
        expectedSize: Long?,
        sink: OutputStream,
        onProgress: (position: Long) -> Unit,
        cancelled: () -> Boolean,
        cfg: ReceiverConfig,
    ): ReceiveResult {
        var position = offset
        socket.use { s ->
            s.soTimeout = cfg.inactivityTimeoutMs
            val input = s.getInputStream()
            val ackOut = s.getOutputStream()
            val buf = ByteArray(cfg.bufferSize)
            while (true) {
                if (cancelled()) return ReceiveResult.Cancelled(position)
                if (expectedSize != null && position >= expectedSize) break
                val n = try {
                    input.read(buf)
                } catch (e: SocketTimeoutException) {
                    return ReceiveResult.Interrupted(position, DccError.TIMEOUT)
                } catch (e: IOException) {
                    // Socket closed by us for pause/cancel, or by the sender.
                    return if (cancelled()) ReceiveResult.Cancelled(position) else ReceiveResult.Interrupted(position, DccError.CLOSED)
                }
                if (n < 0) break
                // Never beyond the declared size: excess bytes discarded.
                val usable = if (expectedSize != null) minOf(n.toLong(), expectedSize - position).toInt() else n
                try {
                    sink.write(buf, 0, usable)
                } catch (e: IOException) {
                    return ReceiveResult.Interrupted(position, DccError.WRITE)
                }
                position += usable
                onProgress(position)
                if (cfg.sendAcks) {
                    try {
                        ackOut.write(DccAck.encode(position)); ackOut.flush()
                    } catch (e: IOException) {
                        // The sender may close right after the last block: the byte count decides.
                        if (expectedSize == null || position < expectedSize) return ReceiveResult.Interrupted(position, DccError.CLOSED)
                    }
                }
            }
        }
        return when {
            expectedSize == null -> ReceiveResult.Completed(position, verified = false)
            position == expectedSize -> ReceiveResult.Completed(position, verified = true)
            else -> ReceiveResult.Interrupted(position, DccError.CLOSED)
        }
    }

    companion object {
        /**
         * Opens a listening port in the range [portMin]..[portMax]
         * (range is configurable). null if none is free.
         */
        fun openListener(portMin: Int, portMax: Int): ServerSocket? {
            for (p in portMin..portMax) {
                try {
                    return ServerSocket(p)
                } catch (e: IOException) {
                    continue // port in use: try the next one
                }
            }
            return null
        }
    }
}
