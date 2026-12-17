package it.vela.xdcc

import it.vela.xdcc.dcc.DownloadState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * Every `AREA-NNN` error code produced by the download engine, DCC
 * validator, fetcher and synchronization has what/cause/action in IT and EN; every
 * download state has its label; every security warning of the
 * engine has its template with the same placeholders.
 */
class DownloadResourcesTest {
    private val langs = mapOf("it" to ResourceFiles.italian, "en" to ResourceFiles.english, "de" to ResourceFiles.german)
    private val sources = listOf(
        "android/core-dcc/src/main/kotlin",
        "android/core-irc/src/main/kotlin/it/vela/xdcc/download",
        "android/app/src/main/java/it/vela/xdcc/sources",
        "android/app/src/main/java/it/vela/xdcc/globalindex",
        "android/app/src/main/java/it/vela/xdcc/download",
        "android/data/src/main/kotlin",
    ).flatMap { File(ResourceFiles.repoRoot, it).walkTopDown().filter { f -> f.isFile && f.extension == "kt" }.toList() }
        .joinToString("\n") { it.readText() }

    @Test
    fun everyErrorCodeHasWhatCauseActionInBothLanguages() {
        val codes = Regex("\"((?:DCC|XDCC|FS|IRC|NET|IDX)-[A-Z0-9]+)\"").findAll(sources).map { it.groupValues[1] }.toMutableSet()
        // The engine generates "IRC-<numeric>" for JOIN rejections (RFC 2812 §5.2).
        codes += listOf("IRC-403", "IRC-471", "IRC-473", "IRC-474", "IRC-475")
        assertTrue("code extraction failed: $codes", codes.size >= 25)
        for (code in codes) {
            val key = "err_" + code.lowercase().replace('-', '_')
            for ((lang, map) in langs) for (part in listOf("what", "cause", "action")) {
                assertNotNull("$lang: missing ${key}_$part", map["${key}_$part"])
            }
        }
    }

    @Test
    fun everyDownloadStateHasALabel() {
        for (s in DownloadState.entries) for ((lang, map) in langs) assertNotNull("$lang: missing dl_state_${s.name}", map["dl_state_${s.name}"])
    }

    @Test
    fun securityNoticeTemplatesExistWithSamePlaceholders() {
        val ids = Regex("\"(explain\\.security\\.[a-z_]+)\"").findAll(sources).map { it.groupValues[1] }.toSet()
        assertEquals(setOf("explain.security.dcc_blocked", "explain.security.dcc_unexpected"), ids)
        for (id in ids) {
            val key = id.replace('.', '_')
            val it = ResourceFiles.italian[key] ?: throw AssertionError("it: missing $key")
            val en = ResourceFiles.english[key] ?: throw AssertionError("en: missing $key")
            assertEquals(key, ResourceFiles.placeholders(it), ResourceFiles.placeholders(en))
        }
    }

    @Test
    fun formatArgumentsMatchBetweenLanguages() {
        for ((k, v) in ResourceFiles.italian) {
            val en = ResourceFiles.english[k] ?: throw AssertionError("en: missing $k")
            assertEquals(k, ResourceFiles.formatArgs(v), ResourceFiles.formatArgs(en))
        }
        assertEquals(ResourceFiles.italian.keys, ResourceFiles.english.keys)
    }
}
