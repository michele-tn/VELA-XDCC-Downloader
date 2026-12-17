package it.vela.xdcc.sources

import it.vela.xdcc.Brand
import it.vela.xdcc.BuildConfig
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URI
import java.net.URISyntaxException
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import java.nio.charset.StandardCharsets

/** Outcome of a packlist download. */
sealed interface FetchResult {
    data class Ok(val text: String) : FetchResult
    data class Error(val code: String, val detail: String) : FetchResult
}

/**
 * The only place in the app that opens HTTP connections (verified by
 * NetworkAllowlistTest): downloads the packlist from the URL entered
 * by the user, http/https only, no cookies, no personal
 * identifier (generic User-Agent), time and size limits.
 * No scraping: one GET request per synchronization.
 */
object PacklistFetcher {
    const val MAX_BYTES = 20L * 1024 * 1024
    private const val CONNECT_TIMEOUT_MS = 15_000
    private const val READ_TIMEOUT_MS = 30_000

    /** Validates the typed URL: http/https scheme and host present. */
    fun validate(url: String): Boolean = try {
        val u = URI(url.trim())
        (u.scheme == "http" || u.scheme == "https") && !u.host.isNullOrEmpty()
    } catch (e: URISyntaxException) {
        false
    }

    fun fetch(url: String): FetchResult {
        if (!validate(url)) return FetchResult.Error("IDX-URL", url)
        val conn = try {
            URI(url.trim()).toURL().openConnection() as HttpURLConnection
        } catch (e: IOException) {
            return FetchResult.Error("NET-CONNECT", e.message ?: e.javaClass.simpleName)
        } catch (e: IllegalArgumentException) {
            return FetchResult.Error("IDX-URL", url)
        }
        return try {
            conn.connectTimeout = CONNECT_TIMEOUT_MS
            conn.readTimeout = READ_TIMEOUT_MS
            conn.instanceFollowRedirects = true // HttpURLConnection does not follow protocol changes (http↔https)
            conn.useCaches = false
            conn.setRequestProperty("User-Agent", "${Brand.NAME}/${BuildConfig.VERSION_NAME}")
            conn.setRequestProperty("Accept", "text/plain, text/html, application/json;q=0.9, */*;q=0.5")
            val code = conn.responseCode
            if (code !in 200..299) return FetchResult.Error("NET-HTTP", code.toString())
            val declared = conn.contentLengthLong
            if (declared > MAX_BYTES) return FetchResult.Error("IDX-SIZE", declared.toString())
            val buf = ByteArrayOutputStream()
            conn.inputStream.use { input ->
                val chunk = ByteArray(32 * 1024)
                while (true) {
                    val n = input.read(chunk)
                    if (n < 0) break
                    buf.write(chunk, 0, n)
                    if (buf.size() > MAX_BYTES) return FetchResult.Error("IDX-SIZE", ">$MAX_BYTES")
                }
            }
            FetchResult.Ok(decode(buf.toByteArray()))
        } catch (e: java.net.SocketTimeoutException) {
            FetchResult.Error("NET-TIMEOUT", e.message ?: "timeout")
        } catch (e: javax.net.ssl.SSLException) {
            FetchResult.Error("NET-TLS", e.message ?: "tls")
        } catch (e: java.net.UnknownHostException) {
            FetchResult.Error("NET-DNS", e.message ?: "dns")
        } catch (e: IOException) {
            FetchResult.Error("NET-CONNECT", e.message ?: e.javaClass.simpleName)
        } finally {
            conn.disconnect()
        }
    }

    /** Strict UTF-8, otherwise ISO-8859-1 (common in bot lists). */
    fun decode(bytes: ByteArray): String = try {
        StandardCharsets.UTF_8.newDecoder()
            .onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT)
            .decode(ByteBuffer.wrap(bytes)).toString()
    } catch (e: CharacterCodingException) {
        String(bytes, StandardCharsets.ISO_8859_1)
    }
}
