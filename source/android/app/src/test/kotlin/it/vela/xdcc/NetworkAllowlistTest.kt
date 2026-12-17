package it.vela.xdcc

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import it.vela.xdcc.connection.CommandLog
import it.vela.xdcc.connection.ConnectionManager
import it.vela.xdcc.data.ServerProfile
import it.vela.xdcc.data.SettingsRepository
import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.irc.TransportFactory
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import it.vela.xdcc.sources.FetchResult
import it.vela.xdcc.sources.PacklistFetcher
import org.junit.Test
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.util.Collections

/**
 * Prohibition: network only to hosts chosen by the user. The
 * connection manager opens transports only to the profile's host; the
 * app and data code contains no other network clients.
 */
class NetworkAllowlistTest {

    @Test
    fun connectionManagerOpensOnlyTheProfileHost() = runBlocking {
        val opened = Collections.synchronizedList(mutableListOf<String>())
        val factory = TransportFactory { host, port, _, _ ->
            opened += "$host:$port"
            throw IOException("simulated network missing")
        }
        val dir = Files.createTempDirectory("vela-settings").toFile()
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        try {
            val settings = SettingsRepository(PreferenceDataStoreFactory.create(scope = scope) { File(dir, "s.preferences_pb") })
            val manager = ConnectionManager(scope, settings, CommandLog(), onActiveCountChanged = {}, transportFactory = factory)
            manager.connect(ServerProfile(id = 7, name = "Test", host = "irc.example.net", port = 6697))
            withTimeout(10_000) { manager.connections.first { it[7L]?.state == ConnState.RECONNECT_WAIT } }
            manager.disconnect(7)
            assertTrue("no attempt recorded", opened.isNotEmpty())
            assertEquals(setOf("irc.example.net:6697"), opened.toSet())
            // No preloaded profile: without user action nothing is opened.
            assertEquals(ConnState.DISCONNECTED, manager.connections.value[7L]?.state)
        } finally {
            scope.cancel()
            dir.deleteRecursively()
        }
    }

    @Test
    fun appAndDataSourcesContainNoOtherNetworkClients() {
        val forbidden = listOf("HttpURLConnection", "URL(", "OkHttp", "Retrofit", "Socket(", "DatagramSocket", "WebView", "firebase", "analytics", "crashlytics")
        val roots = listOf("android/app/src/main", "android/data/src/main").map { File(ResourceFiles.repoRoot, it) }
        val offenders = roots.flatMap { r -> r.walkTopDown().filter { it.isFile && it.extension in setOf("kt", "xml") }.toList() }
            .flatMap { f -> forbidden.filter { f.readText().contains(it, ignoreCase = it.first().isLowerCase()) }.map { "${f.name}: $it" } }
        // Declared exceptions: the packlist at the URL chosen by the user and (M6) the global index manifest
        // configured by the user with data on the same host (GlobalHttp.kt, M6_DESIGN §2).
        val allowed = setOf(
            "PacklistFetcher.kt: HttpURLConnection", "PacklistFetcher.kt: URL(",
            "GlobalHttp.kt: HttpURLConnection", "GlobalHttp.kt: URL(",
        )
        assertEquals(emptyList<String>(), offenders - allowed)
    }

    @Test
    fun packlistFetcherAcceptsOnlyHttpUrlsTypedByTheUser() {
        assertTrue(PacklistFetcher.validate("https://example.net/packlist.txt"))
        assertTrue(PacklistFetcher.validate("http://example.net:8080/list"))
        for (bad in listOf("file:///sdcard/x", "ftp://example.net/x", "javascript:alert(1)", "content://x/y", "https://", "notaurl", "")) {
            assertFalse(bad, PacklistFetcher.validate(bad))
            assertTrue(PacklistFetcher.fetch(bad) is FetchResult.Error)
        }
    }
}
