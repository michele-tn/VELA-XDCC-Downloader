package it.vela.xdcc

/** Single branding constant (CONTRACTS §16): working name, to be verified before publication. */
object Brand {
    const val NAME = "VELA"
    const val FULL_NAME = "VELA — XDCC Downloader"

    /** Minimal, honest CTCP VERSION: name and version only, no device data. */
    fun versionReply(): String = "$NAME ${BuildConfig.VERSION_NAME}"
}
