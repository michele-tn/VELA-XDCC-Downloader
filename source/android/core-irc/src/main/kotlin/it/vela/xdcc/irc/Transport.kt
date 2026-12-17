package it.vela.xdcc.irc

import java.io.BufferedInputStream
import java.io.IOException
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.Socket
import javax.net.ssl.SSLParameters
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory

/** Line-oriented channel to an IRC server. Implementations are blocking: use them on Dispatchers.IO. */
interface IrcTransport {
    /** Reads a line without CR/LF; null at end of stream. */
    fun readLine(): ByteArray?
    fun writeLine(line: String)
    fun close()

    /** Local address of the connection (needed for passive DCC); null if unknown. */
    val localAddress: java.net.InetAddress? get() = null
}

fun interface TransportFactory {
    /** @throws IOException on a network or TLS error. */
    fun open(host: String, port: Int, tls: Boolean, connectTimeoutMs: Int): IrcTransport
}

/**
 * TCP/TLS transport over Java sockets. With TLS the certificate verification uses
 * the system trust store and host name verification is enabled
 * explicitly (endpointIdentificationAlgorithm = "HTTPS"), because
 * SSLSocket alone does not verify the hostname.
 */
class SocketTransportFactory(
    private val sslFactory: SSLSocketFactory = SSLSocketFactory.getDefault() as SSLSocketFactory,
) : TransportFactory {
    override fun open(host: String, port: Int, tls: Boolean, connectTimeoutMs: Int): IrcTransport {
        val plain = Socket()
        try {
            plain.connect(InetSocketAddress(host, port), connectTimeoutMs)
            plain.tcpNoDelay = true
            val socket: Socket = if (tls) {
                val ssl = sslFactory.createSocket(plain, host, port, true) as SSLSocket
                val params: SSLParameters = ssl.sslParameters
                params.endpointIdentificationAlgorithm = "HTTPS"
                ssl.sslParameters = params
                ssl.startHandshake()
                ssl
            } else plain
            return SocketTransport(socket)
        } catch (e: IOException) {
            plain.close()
            throw e
        }
    }
}

class SocketTransport(private val socket: Socket) : IrcTransport {
    override val localAddress: java.net.InetAddress? get() = socket.localAddress

    private val input = BufferedInputStream(socket.getInputStream())
    private val output: OutputStream = socket.getOutputStream()
    private val buffer = java.io.ByteArrayOutputStream(512)

    override fun readLine(): ByteArray? {
        buffer.reset()
        while (true) {
            val b = input.read()
            if (b < 0) return if (buffer.size() > 0) buffer.toByteArray() else null
            if (b == '\n'.code) {
                val bytes = buffer.toByteArray()
                return if (bytes.isNotEmpty() && bytes.last() == '\r'.code.toByte()) bytes.copyOf(bytes.size - 1) else bytes
            }
            // Defensive limit: 8191 bytes of tags + 512 of message (IRCv3 message-tags).
            if (buffer.size() < MAX_LINE) buffer.write(b)
        }
    }

    @Synchronized
    override fun writeLine(line: String) {
        output.write((line + "\r\n").toByteArray(Charsets.UTF_8))
        output.flush()
    }

    override fun close() {
        try {
            socket.close()
        } catch (_: IOException) {
            // Best-effort close: the socket may already be closed by the peer; nothing to recover.
        }
    }

    companion object {
        const val MAX_LINE = 8191 + 512
    }
}
