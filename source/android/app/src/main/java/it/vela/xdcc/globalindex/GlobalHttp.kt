package it.vela.xdcc.globalindex

import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URI

/** Minimal HTTP response: lowercase header names; [body] only for 2xx. */
class HttpResponse(
    val status: Int,
    private val headers: Map<String, String>,
    val body: InputStream?,
    private val onClose: () -> Unit,
) : AutoCloseable {
    fun header(name: String): String? = headers[name.lowercase()]
    override fun close() {
        try {
            body?.close()
        } catch (_: IOException) {
            // Closing after an already interrupted connection: nothing to recover.
        }
        onClose()
    }
}

/** HTTP client of the global index (replaceable in tests with a fake local server). */
fun interface GlobalHttp {
    @Throws(IOException::class)
    fun get(url: String, headers: Map<String, String>): HttpResponse

    /**
     * Same as [get]; [onOpen] receives, before any network I/O, an action that closes the
     * connection from another thread (cancellation of a live search, D-052). Clients without a
     * cancellable connection (test fakes) simply ignore it.
     */
    @Throws(IOException::class)
    fun get(url: String, headers: Map<String, String>, onOpen: (abort: () -> Unit) -> Unit): HttpResponse = get(url, headers)
}

/**
 * Second (and last) place in the app that opens HTTP connections, next to
 * PacklistFetcher (NetworkAllowlistTest): GET only to the manifest
 * configured by the user and the data on the same host (M6_DESIGN §2).
 * No automatic redirects (validated by the engine: same host, http/https),
 * no cache or cookies, `Accept-Encoding: identity` because the size and
 * SHA-256 of the manifest refer to the transferred bytes.
 */
class UrlConnectionHttp(
    private val connectTimeoutMs: Int = 15_000,
    private val readTimeoutMs: Int = 30_000,
) : GlobalHttp {
    override fun get(url: String, headers: Map<String, String>): HttpResponse = get(url, headers) {}

    override fun get(url: String, headers: Map<String, String>, onOpen: (abort: () -> Unit) -> Unit): HttpResponse {
        val conn = try {
            URI(url).toURL().openConnection() as HttpURLConnection
        } catch (e: IllegalArgumentException) {
            throw IOException("invalid url", e)
        } catch (e: java.net.URISyntaxException) {
            throw IOException("invalid url", e)
        }
        // disconnect() from another thread closes the socket: a blocked connect or read fails at once.
        onOpen { conn.disconnect() }
        try {
            conn.connectTimeout = connectTimeoutMs
            conn.readTimeout = readTimeoutMs
            conn.instanceFollowRedirects = false
            conn.useCaches = false
            conn.setRequestProperty("Accept-Encoding", "identity")
            for ((k, v) in headers) conn.setRequestProperty(k, v)
            val status = conn.responseCode
            val h = HashMap<String, String>()
            for ((k, v) in conn.headerFields) if (k != null && v.isNotEmpty()) h[k.lowercase()] = v.last()
            val body = if (status in 200..299) conn.inputStream else null
            return HttpResponse(status, h, body) { conn.disconnect() }
        } catch (e: IOException) {
            conn.disconnect()
            throw e
        }
    }
}
