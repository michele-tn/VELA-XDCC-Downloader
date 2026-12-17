package it.vela.xdcc.data.search

/** File type derived from the extension ("Type" filter). */
enum class FileType { VIDEO, AUDIO, DOCUMENT, ARCHIVE, OTHER }

/** Quality/resolution recognized in the name ("Quality" filter). */
enum class Quality { SD, HD720, HD1080, UHD4K }

data class FileTraits(val type: FileType, val quality: Quality?, val languages: Set<String>)

/**
 * Declared heuristics, never presented as certain:
 * extension for the type, common markers in the
 * name for resolution and language.
 */
object FileClassifier {
    private val video = setOf("mkv", "mp4", "avi", "m4v", "mov", "wmv", "mpg", "mpeg", "ts", "m2ts", "webm", "flv", "ogm", "divx", "vob")
    private val audio = setOf("mp3", "flac", "m4a", "aac", "ogg", "opus", "wav", "wma", "ape", "alac", "aiff")
    private val document = setOf("pdf", "epub", "mobi", "azw3", "djvu", "cbr", "cbz", "txt", "doc", "docx", "odt", "rtf", "nfo")
    private val archive = setOf("zip", "rar", "7z", "tar", "gz", "bz2", "xz", "tgz", "iso")

    private val uhd = Regex("""(?i)(?<![a-z0-9])(2160p|4k|uhd)(?![a-z0-9])""")
    private val fhd = Regex("""(?i)(?<![a-z0-9])1080[pi](?![a-z0-9])""")
    private val hd = Regex("""(?i)(?<![a-z0-9])720p(?![a-z0-9])""")
    private val sd = Regex("""(?i)(?<![a-z0-9])(480p|576p|360p|dvdrip|sd)(?![a-z0-9])""")
    private val multiPart = Regex("""(?i)\.(part\d+\.rar|r\d{2}|\d{3})$""")

    /** Language markers → code shown to the user. */
    private val langTokens = mapOf(
        "ita" to "IT", "italian" to "IT", "eng" to "EN", "english" to "EN", "ger" to "DE", "deu" to "DE", "german" to "DE",
        "fre" to "FR", "fra" to "FR", "french" to "FR", "spa" to "ES", "esp" to "ES", "spanish" to "ES",
        "jap" to "JA", "jpn" to "JA", "japanese" to "JA", "multi" to "MULTI",
    )
    private val tokenSplit = Regex("""[^A-Za-z0-9]+""")

    fun extension(name: String): String {
        val dot = name.lastIndexOf('.')
        return if (dot < 0 || dot == name.length - 1) "" else name.substring(dot + 1).lowercase()
    }

    fun classify(name: String): FileTraits {
        val ext = extension(name)
        val type = when {
            ext in video -> FileType.VIDEO
            ext in audio -> FileType.AUDIO
            ext in document -> FileType.DOCUMENT
            ext in archive || multiPart.containsMatchIn(name) -> FileType.ARCHIVE
            else -> FileType.OTHER
        }
        val quality = when {
            uhd.containsMatchIn(name) -> Quality.UHD4K
            fhd.containsMatchIn(name) -> Quality.HD1080
            hd.containsMatchIn(name) -> Quality.HD720
            sd.containsMatchIn(name) -> Quality.SD
            else -> null
        }
        val langs = name.split(tokenSplit).mapNotNull { langTokens[it.lowercase()] }.toSortedSet()
        return FileTraits(type, quality, langs)
    }

    /** Normalized name for the "same file" grouping (CONTRACTS §7). */
    fun normalize(name: String): String =
        name.lowercase().replace(Regex("""[._\-\s]+"""), " ").trim()
}
