package it.vela.xdcc.dcc

/**
 * Sanitization of file names proposed by bots (CONTRACTS §2): no
 * paths, characters illegal on Android/Windows/FAT, Windows reserved
 * names, leading (hidden files) or trailing dots; length limited
 * while keeping the extension. Collisions resolved with the suffix " (n)".
 */
object FileNames {
    private val illegal = Regex("""[\u0000-\u001F\u007F<>:"/\\|?*]""")
    private val reserved = Regex("""^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$""", RegexOption.IGNORE_CASE)
    const val MAX_LENGTH = 180
    const val FALLBACK = "download"

    fun sanitize(raw: String): String {
        // Only the last segment of any path.
        var name = raw.substringAfterLast('/').substringAfterLast('\\')
        name = illegal.replace(name, "_").trim().trimStart('.').trimEnd('.', ' ')
        if (name.isEmpty() || name == "_") return FALLBACK
        if (reserved.matches(name)) name = "_$name"
        if (name.length > MAX_LENGTH) {
            val ext = extension(name)
            val keep = MAX_LENGTH - (if (ext.isEmpty()) 0 else ext.length + 1)
            name = name.substring(0, keep).trimEnd('.', ' ') + if (ext.isEmpty()) "" else ".$ext"
        }
        return name
    }

    fun extension(name: String): String {
        val dot = name.lastIndexOf('.')
        return if (dot <= 0 || dot == name.length - 1 || name.length - dot > 12) "" else name.substring(dot + 1)
    }

    /** First free name among `name`, `name (1).ext`, `name (2).ext`, ... */
    fun unique(name: String, exists: (String) -> Boolean): String {
        if (!exists(name)) return name
        val ext = extension(name)
        val base = if (ext.isEmpty()) name else name.substring(0, name.length - ext.length - 1)
        var i = 1
        while (true) {
            val candidate = if (ext.isEmpty()) "$base ($i)" else "$base ($i).$ext"
            if (!exists(candidate)) return candidate
            i++
        }
    }

    /** Name of the partial file (always `.part`, CONTRACTS §2). */
    fun partName(finalName: String) = "$finalName.part"
}
