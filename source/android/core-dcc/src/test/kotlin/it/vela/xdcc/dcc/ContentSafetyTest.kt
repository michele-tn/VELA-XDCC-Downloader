package it.vela.xdcc.dcc

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ContentSafetyTest {
    @Test
    fun riskyAndDisguisedNamesAreFlagged() {
        assertFalse(ContentSafety.assess("Film.2024.1080p.mkv").risky)
        assertTrue(ContentSafety.assess("setup.EXE").risky)
        assertEquals("exe", ContentSafety.assess("setup.EXE").extension)
        val d = ContentSafety.assess("Film.2024.mkv.exe")
        assertTrue(d.risky && d.disguised)
        assertTrue(ContentSafety.assess("Film.mkv     .scr").disguised)
        assertTrue(ContentSafety.assess("report.xlsm").risky)
        assertFalse(ContentSafety.assess("report.xlsm").disguised)
        assertFalse(ContentSafety.assess("noext").risky)
    }

    @Test
    fun sha256MatchesKnownVectors() {
        // FIPS 180-2 vectors: "" and "abc".
        assertEquals("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", ContentSafety.sha256("".byteInputStream()))
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", ContentSafety.sha256("abc".byteInputStream()))
    }
}
