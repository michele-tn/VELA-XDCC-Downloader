package it.vela.xdcc.data.global

import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.io.StringReader

/** Shared fixture `global_format.json` (M6_DESIGN §2), the same one used by the Windows tests. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class GlobalIndexFormatTest {
    private fun cases(): List<JsonObject> =
        Json.parseToJsonElement(File(System.getProperty("vela.fixtures"), "global_format.json").readText()).jsonObject["cases"]!!.jsonArray.map { it.jsonObject }

    @Test
    fun globalFormatFixtures() = runBlocking {
        val all = cases()
        assertTrue(all.size >= 16)
        for (c in all) {
            val id = c["id"]!!.jsonPrimitive.content
            val input = c["input"]!!.jsonObject
            val exp = c["expected"]!!.jsonObject
            val doc = input["doc"]!!.toString()
            val ok = exp["ok"]!!.jsonPrimitive.boolean
            when (input["kind"]!!.jsonPrimitive.content) {
                "manifest" -> {
                    val r = GlobalIndexFormat.parseManifest(doc, input["base_url"]!!.jsonPrimitive.content)
                    if (!ok) {
                        assertEquals(id, exp["error"]!!.jsonPrimitive.content, (r as? ManifestResult.Error)?.code)
                        continue
                    }
                    val m = (r as? ManifestResult.Ok ?: throw AssertionError("$id: $r")).manifest
                    exp["version"]?.let { assertEquals(id, it.jsonPrimitive.long, m.version) }
                    exp["publisher"]?.let { assertEquals(id, it.jsonPrimitive.content, m.publisher) }
                    exp["full_url"]?.let { assertEquals(id, it.jsonPrimitive.content, m.full.url) }
                    exp["delta_url"]?.let { assertEquals(id, it.jsonPrimitive.content, m.delta?.url) }
                    exp["delta_base"]?.let { assertEquals(id, it.jsonPrimitive.long, m.delta?.baseVersion) }
                }
                "data" -> {
                    val packs = mutableListOf<FeedPack>()
                    val sink = object : DataSink {
                        override suspend fun pack(p: FeedPack) { packs += p }
                        override suspend fun delete(d: FeedDelete) = Unit
                    }
                    val r = GlobalIndexFormat.readData(StringReader(doc), sink)
                    if (!ok) {
                        assertEquals(id, exp["error"]!!.jsonPrimitive.content, (r as? DataResult.Error)?.code)
                        continue
                    }
                    val s = (r as? DataResult.Ok ?: throw AssertionError("$id: $r")).summary
                    assertEquals(id, exp["packs"]!!.jsonPrimitive.int, s.packs)
                    assertEquals(id, exp["networks"]!!.jsonPrimitive.int, s.networks.size)
                    assertEquals(id, exp["channels"]!!.jsonPrimitive.int, s.channelCount)
                    assertEquals(id, exp["deletes"]!!.jsonPrimitive.int, s.deletes)
                    assertEquals(id, exp["skipped"]!!.jsonPrimitive.int, s.skipped)
                    exp["type"]?.let { assertEquals(id, it.jsonPrimitive.content, s.type) }
                    exp["base_version"]?.let { assertEquals(id, it.jsonPrimitive.long, s.baseVersion) }
                    exp["first_size"]?.let { e -> if (e is JsonNull) assertNull(id, packs.first().size) else assertEquals(id, e.jsonPrimitive.long, packs.first().size) }
                    exp["first_name_length"]?.let { assertEquals(id, it.jsonPrimitive.int, packs.first().name.length) }
                }
                else -> throw AssertionError("$id: unknown type")
            }
        }
    }

    @Test
    fun decompressedSizeLimitStopsReading() = runBlocking {
        val big = "{\"format\":\"vela-global-index-data\",\"schema\":1,\"padding\":\"" + "x".repeat(4096) + "\"}"
        val limited = LimitedInputStream(big.byteInputStream(), 1024)
        val r = GlobalIndexFormat.readData(limited.reader())
        assertEquals("IDX-SIZE", (r as DataResult.Error).code)
    }

    @Test
    fun trailingGarbageAndNonObjectsAreFormatErrors() = runBlocking {
        for (bad in listOf("not json", "[]", "{\"format\":\"vela-global-index-data\",\"schema\":1,\"version\":1,\"type\":\"full\"} x", "")) {
            assertEquals(bad, "IDX-FORMAT", (GlobalIndexFormat.readData(StringReader(bad)) as DataResult.Error).code)
        }
    }
}
