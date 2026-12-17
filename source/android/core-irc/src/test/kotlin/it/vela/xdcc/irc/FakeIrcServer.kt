package it.vela.xdcc.irc

import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.PrintWriter
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.Base64
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/**
 * Fake IRC server on loopback for integration tests (no real server
 * contacted). Replies per RFC 2812 and IRCv3 (CAP 302, SASL PLAIN)
 * with a minimal configurable script.
 */
class FakeIrcServer(
    private val takenNicks: Set<String> = emptySet(),
    private val saslAccount: String? = null,
    private val saslPassword: String? = null,
    private val silentAfterWelcome: Boolean = false,
    private val closeAfterWelcomeTimes: Int = 0,
    /** Numeric replies to JOIN per channel (e.g. "#closed" to "474"). */
    private val channelErrors: Map<String, String> = emptyMap(),
    /** Bot script: receives the client nick, the message and the send function. */
    private val bot: ((nick: String, msg: IrcMessage, send: (String) -> Unit) -> Unit)? = null,
    /** Lines sent in response to LIST ("{nick}" replaced by the client nick). */
    private val listReply: List<String> = emptyList(),
) : AutoCloseable {
    private val server = ServerSocket(0, 50, InetAddress.getLoopbackAddress())
    val port: Int get() = server.localPort
    val received = CopyOnWriteArrayList<String>()
    val connections = CopyOnWriteArrayList<Socket>()
    @Volatile var welcomes = 0
        private set

    init {
        thread(isDaemon = true, name = "fake-ircd") {
            while (!server.isClosed) {
                val s = try { server.accept() } catch (_: Exception) { break }
                connections += s
                thread(isDaemon = true) { session(s) }
            }
        }
    }

    private fun session(s: Socket) {
        val input = BufferedReader(InputStreamReader(s.getInputStream(), Charsets.UTF_8))
        val out = PrintWriter(s.getOutputStream(), true)
        fun send(line: String) = out.print("$line\r\n").also { out.flush() }
        var nick: String? = null
        var user = false
        var capDone = false
        var registered = false
        try {
            while (true) {
                val line = input.readLine() ?: break
                received += line
                val m = IrcParser.parse(line) ?: continue
                when (m.command) {
                    "CAP" -> when (m.params.getOrNull(0)) {
                        "LS" -> {
                            send(":fake.server CAP * LS * :multi-prefix away-notify")
                            send(":fake.server CAP * LS :sasl server-time")
                        }
                        "REQ" -> send(":fake.server CAP * ACK :${m.params.last()}")
                        "END" -> capDone = true
                    }
                    "AUTHENTICATE" -> {
                        val v = m.params.first()
                        if (v == "PLAIN") send("AUTHENTICATE +") else {
                            val decoded = String(Base64.getDecoder().decode(v), Charsets.UTF_8)
                            if (decoded == "$saslAccount\u0000$saslAccount\u0000$saslPassword") {
                                send(":fake.server 900 * * $saslAccount :You are now logged in")
                                send(":fake.server 903 * :SASL authentication successful")
                            } else send(":fake.server 904 * :SASL authentication failed")
                        }
                    }
                    "NICK" -> {
                        val n = m.params.first()
                        if (n in takenNicks) send(":fake.server 433 * $n :Nickname is already in use") else nick = n
                    }
                    "USER" -> user = true
                    "PONG" -> Unit
                    "MODE" -> send(":$nick!u@h MODE $nick :${m.params.getOrElse(1) { "" }}")
                    "JOIN" -> {
                        val ch = m.params.first()
                        val err = channelErrors[ch]
                        if (err != null) send(":fake.server $err $nick $ch :Cannot join channel") else send(":$nick!u@h JOIN $ch")
                    }
                    "PRIVMSG", "NOTICE" -> bot?.invoke(nick ?: "*", m, ::send)
                    "LIST" -> listReply.forEach { send(it.replace("{nick}", nick ?: "*")) }
                    "PING" -> if (!silentAfterWelcome) send(":fake.server PONG fake.server :${m.params.last()}")
                    "QUIT" -> {
                        send("ERROR :Closing Link: (Quit)")
                        break
                    }
                }
                if (!registered && nick != null && user && capDone) {
                    registered = true
                    welcomes++
                    send(":fake.server 001 $nick :Welcome to the fake network $nick")
                    if (welcomes <= closeAfterWelcomeTimes) {
                        s.close()
                        break
                    }
                    if (!silentAfterWelcome) send("PING :fake-token")
                }
            }
        } catch (_: Exception) {
            // Socket closed by the client or the test: expected end of session.
        } finally {
            s.close()
        }
    }

    override fun close() {
        server.close()
        connections.forEach { it.close() }
    }
}
