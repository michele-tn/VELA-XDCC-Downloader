package it.vela.xdcc.data.search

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
import java.io.File

class SearchParsersTest {
    private fun cases(name: String): List<JsonObject> =
        Json.parseToJsonElement(File(System.getProperty("vela.fixtures"), name).readText()).jsonObject["cases"]!!.jsonArray.map { it.jsonObject }

    @Test
    fun announceFixtures() {
        for (c in cases("announce_parse.json")) {
            val id = c["id"]!!.jsonPrimitive.content
            val got = AnnounceParser.parseLine(c["input"]!!.jsonObject["line"]!!.jsonPrimitive.content)
            val exp = c["expected"]!!
            if (exp is JsonNull) { assertNull(id, got); continue }
            val e = exp.jsonObject
            val g = got ?: throw AssertionError("$id: line not recognized")
            assertEquals(id, e["number"]!!.jsonPrimitive.int, g.number)
            assertEquals(id, e["name"]!!.jsonPrimitive.content, g.name)
            assertEquals(id, e["sizeBytes"]!!.takeIf { it !is JsonNull }?.jsonPrimitive?.long, g.sizeBytes)
            assertEquals(id, e["gets"]!!.takeIf { it !is JsonNull }?.jsonPrimitive?.int, g.gets)
        }
    }

    @Test
    fun queryFixtures() {
        for (c in cases("query_parse.json")) {
            val id = c["id"]!!.jsonPrimitive.content
            val q = QueryParser.parse(c["input"]!!.jsonObject["query"]!!.jsonPrimitive.content)
            val e = c["expected"]!!.jsonObject
            fun terms(k: String) = e[k]!!.jsonArray.map { t ->
                val o = t.jsonObject
                QueryTerm(o["text"]!!.jsonPrimitive.content, o["phrase"]!!.jsonPrimitive.boolean, o["prefix"]!!.jsonPrimitive.boolean)
            }
            assertEquals(id, terms("include"), q.include)
            assertEquals(id, terms("exclude"), q.exclude)
            assertEquals(id, e["match"]!!.jsonPrimitive.content, QueryParser.toMatch(q.include))
        }
    }

    @Test
    fun classifierDetectsTypeQualityLanguage() {
        val t = FileClassifier.classify("Some.Movie.2019.1080p.ITA.ENG.mkv")
        assertEquals(FileType.VIDEO, t.type)
        assertEquals(Quality.HD1080, t.quality)
        assertEquals(setOf("EN", "IT"), t.languages)
        assertEquals(Quality.UHD4K, FileClassifier.classify("x.2160p.mkv").quality)
        assertEquals(Quality.HD720, FileClassifier.classify("x 720p.mp4").quality)
        assertNull(FileClassifier.classify("x10800p.mkv").quality)
        assertEquals(FileType.AUDIO, FileClassifier.classify("track.FLAC").type)
        assertEquals(FileType.ARCHIVE, FileClassifier.classify("a.part1.rar").type)
        assertEquals(FileType.ARCHIVE, FileClassifier.classify("a.r01").type)
        assertEquals(FileType.DOCUMENT, FileClassifier.classify("book.epub").type)
        assertEquals(FileType.OTHER, FileClassifier.classify("noext").type)
        assertEquals("some movie 2019", FileClassifier.normalize("Some.Movie_2019"))
    }

    @Test
    fun packlistFormats() {
        val text = "Bot packlist\n#1 2x [10M] a.mkv\nrubbish line\n#2 0x [1G] b.mkv\n"
        val tr = PacklistParser.parse(text)
        assertEquals(PacklistFormat.TEXT, tr.format)
        assertEquals(listOf(1, 2), tr.packs.map { it.number })
        assertEquals(2, tr.skippedLines)

        val html = "<html><body><table><tr><td>#3</td><td>1x</td><td>[5M]</td><td>c &amp; d.mp3</td></tr><script>x</script></table></body></html>"
        val hr = PacklistParser.parse(html)
        assertEquals(PacklistFormat.HTML, hr.format)
        assertEquals("c & d.mp3", hr.packs.single().name)

        val json = """{"packs":[{"pack":"#4","name":"e.pdf","size":"2M","bot":"B"},{"number":5,"file":"f.zip","sizeBytes":123},{"name":"no number"}]}"""
        val jr = PacklistParser.parse(json)
        assertEquals(PacklistFormat.JSON, jr.format)
        assertEquals(listOf(4, 5), jr.packs.map { it.number })
        assertEquals(2L * 1024 * 1024, jr.packs[0].sizeBytes)
        assertEquals("B", jr.packs[0].bot)
        assertEquals(123L, jr.packs[1].sizeBytes)
        assertEquals(1, jr.skippedLines)
        assertTrue(PacklistParser.parse("{not json").packs.isEmpty())
    }

    @Test
    fun sizeParser() {
        assertEquals(1024L, SizeParser.parse("1K"))
        assertEquals(1536L * 1024 * 1024, SizeParser.parse("1.5 GB"))
        assertEquals(700L, SizeParser.parse("700"))
        assertNull(SizeParser.parse("abc"))
        assertNull(SizeParser.parse("0M"))
    }
}
