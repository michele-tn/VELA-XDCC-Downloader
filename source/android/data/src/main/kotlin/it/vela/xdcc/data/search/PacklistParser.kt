package it.vela.xdcc.data.search

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.longOrNull

enum class PacklistFormat { TEXT, HTML, JSON }

data class PacklistResult(val format: PacklistFormat, val packs: List<ParsedPack>, val skippedLines: Int)

/**
 * Text, HTML or JSON packlist, with tolerant parsers:
 * - text: every line goes through [AnnounceParser];
 * - HTML: tags removed, basic entities decoded, then as text;
 * - JSON: array of objects (or object with a `packs` array) with
 *   number (`number`/`pack`/`n`/`id`), name (`name`/`file`/`filename`),
 *   size in bytes or text (`size`/`sizeBytes`/`bytes`), `gets`, `bot`.
 */
object PacklistParser {
    const val MAX_PACKS = 200_000
    private val json = Json { ignoreUnknownKeys = true; isLenient = true }

    fun detect(text: String): PacklistFormat {
        val t = text.trimStart()
        return when {
            t.startsWith("[") || t.startsWith("{") -> PacklistFormat.JSON
            Regex("""(?i)<(html|body|table|tr|td|br|pre|div)\b""").containsMatchIn(t.take(4096)) -> PacklistFormat.HTML
            else -> PacklistFormat.TEXT
        }
    }

    fun parse(text: String): PacklistResult = when (val f = detect(text)) {
        PacklistFormat.JSON -> parseJson(text)
        PacklistFormat.HTML -> parseText(htmlToText(text)).copy(format = f)
        PacklistFormat.TEXT -> parseText(text)
    }

    fun parseText(text: String): PacklistResult {
        var skipped = 0
        val packs = ArrayList<ParsedPack>()
        for (line in text.lineSequence()) {
            if (line.isBlank()) continue
            val p = AnnounceParser.parseLine(line)
            if (p == null) skipped++ else if (packs.size < MAX_PACKS) packs += p
        }
        return PacklistResult(PacklistFormat.TEXT, packs, skipped)
    }

    fun htmlToText(html: String): String = html
        .replace(Regex("""(?is)<(script|style)\b.*?</\1>"""), "")
        .replace(Regex("""(?i)<\s*(br|/tr|/p|/div|/li|/h\d)\s*/?>"""), "\n")
        .replace(Regex("""(?i)</t[dh]\s*>"""), " ")
        .replace(Regex("""<[^>]+>"""), "")
        .replace("&nbsp;", " ").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&#39;", "'").replace("&amp;", "&")

    private fun parseJson(text: String): PacklistResult {
        val root = runCatching { json.parseToJsonElement(text) }.getOrNull()
            ?: return PacklistResult(PacklistFormat.JSON, emptyList(), 1)
        val items: List<JsonElement> = when (root) {
            is JsonArray -> root
            is JsonObject -> (root["packs"] as? JsonArray) ?: emptyList()
            else -> emptyList()
        }
        var skipped = 0
        val packs = ArrayList<ParsedPack>()
        for (it in items) {
            val o = it as? JsonObject
            val p = o?.let(::fromJson)
            if (p == null) skipped++ else if (packs.size < MAX_PACKS) packs += p
        }
        return PacklistResult(PacklistFormat.JSON, packs, skipped)
    }

    private fun JsonObject.str(vararg keys: String): String? =
        keys.firstNotNullOfOrNull { k -> (this[k] as? JsonPrimitive)?.contentOrNull }

    private fun fromJson(o: JsonObject): ParsedPack? {
        val number = o.str("number", "pack", "n", "id")?.trim()?.trimStart('#')?.toIntOrNull() ?: return null
        val name = o.str("name", "file", "filename")?.trim()?.takeIf { it.isNotEmpty() } ?: return null
        val sizeEl = listOf("sizeBytes", "bytes", "size").firstNotNullOfOrNull { o[it] as? JsonPrimitive }
        val size = sizeEl?.let { el -> el.longOrNull?.takeIf { it > 0 } ?: el.contentOrNull?.let(SizeParser::parse) }
        val gets = o.str("gets", "downloads")?.toIntOrNull()
        if (number <= 0) return null
        return ParsedPack(number, name, size, gets, o.str("bot"))
    }
}
