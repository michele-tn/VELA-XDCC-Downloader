package it.vela.xdcc.irc

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class XdccTest {
    @Test
    fun pastedCommands() {
        assertEquals(XdccCommand("Bot", listOf(12)), Xdcc.parse("/msg Bot xdcc send #12"))
        assertEquals(XdccCommand("My|Bot-01", listOf(3)), Xdcc.parse("  /MSG My|Bot-01 XDCC GET 3 "))
        assertEquals(XdccCommand("Bot", listOf(5)), Xdcc.parse("/ctcp Bot xdcc send 5"))
        assertEquals(XdccCommand("Bot", listOf(5)), Xdcc.parse("Bot xdcc send #5"))
        assertEquals(XdccCommand("[Bot]", listOf(3, 7, 12, 13, 14, 15)), Xdcc.parse("/msg [Bot] xdcc batch 3,7,12-15"))
        assertNull("send with more than one pack", Xdcc.parse("/msg Bot xdcc send 1,2"))
        assertNull(Xdcc.parse("/msg 1Bot xdcc send 1"))
        assertNull(Xdcc.parse("/msg Bot xdcc list"))
        assertNull(Xdcc.parse("/msg Bot xdcc send #0"))
        assertNull(Xdcc.parse("/join #channel"))
        assertNull(Xdcc.parse("/msg Bot xdcc send 1; /quit"))
    }

    @Test
    fun ranges() {
        assertEquals(listOf(1, 2, 3), Xdcc.parseRange("1-3"))
        assertEquals(listOf(3, 7), Xdcc.parseRange("#3, #7, 3"))
        assertNull(Xdcc.parseRange("5-2"))
        assertNull(Xdcc.parseRange("1,,2"))
        assertNull(Xdcc.parseRange("1-100"))
        assertNull(Xdcc.parseRange("a"))
        assertEquals(XdccText.Send(4), XdccText.parse(Xdcc.parse("Bot xdcc send 4")!!.let { "xdcc send #${it.packs.single()}" }))
    }
}
