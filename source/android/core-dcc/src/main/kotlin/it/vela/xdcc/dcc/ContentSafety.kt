package it.vela.xdcc.dcc

import java.io.InputStream
import java.security.MessageDigest

/**
 * Safety of downloaded content:
 * VELA never executes a file; before "Open" it warns about executables,
 * scripts, packages and macro-enabled documents, highlighting the real extension
 * and deceptive double extensions (`movie.mkv.exe`).
 */
object ContentSafety {
    /** Extensions that can run code when opened (conservative, declared list). */
    val RISKY_EXTENSIONS = setOf(
        "exe", "msi", "msp", "com", "scr", "pif", "cpl", "bat", "cmd", "ps1", "psm1", "vbs", "vbe", "js", "jse",
        "wsf", "wsh", "hta", "lnk", "reg", "jar", "apk", "apks", "xapk", "aab", "sh", "run", "bin", "app", "dmg", "pkg",
        "docm", "dotm", "xlsm", "xltm", "xlam", "pptm", "potm", "ppsm",
    )

    /** "Harmless" extensions used to disguise executables (second-to-last extension). */
    private val DECOY = setOf(
        "mkv", "mp4", "avi", "mov", "wmv", "mp3", "flac", "m4a", "ogg", "wav", "jpg", "jpeg", "png", "gif",
        "pdf", "txt", "doc", "docx", "srt", "zip", "rar", "7z", "iso",
    )

    data class Assessment(val extension: String, val risky: Boolean, val disguised: Boolean)

    fun assess(fileName: String): Assessment {
        val ext = FileNames.extension(fileName).lowercase()
        val risky = ext in RISKY_EXTENSIONS
        val base = fileName.substring(0, (fileName.length - ext.length - 1).coerceAtLeast(0))
        val inner = FileNames.extension(base).lowercase()
        // Double extension: "name.mkv.exe", also with spaces before the final extension.
        val disguised = risky && (inner in DECOY || base.trimEnd() != base)
        return Assessment(ext, risky, disguised)
    }

    /** Lowercase hexadecimal SHA-256 of the stream (read to the end, not closed here). */
    fun sha256(input: InputStream, onProgress: (Long) -> Unit = {}): String {
        val md = MessageDigest.getInstance("SHA-256")
        val buf = ByteArray(64 * 1024)
        var total = 0L
        while (true) {
            val n = input.read(buf)
            if (n < 0) break
            md.update(buf, 0, n)
            total += n
            onProgress(total)
        }
        return md.digest().joinToString("") { "%02x".format(it.toInt() and 0xff) }
    }
}
