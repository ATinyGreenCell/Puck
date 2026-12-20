package net.puck.watch

import net.puck.watch.Taps.Means.Act
import net.puck.watch.Taps.Means.Nothing
import net.puck.watch.Taps.Means.Quiet
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class QuietTest {
    private fun taps(vararg at: Long) = Taps().let { t -> at.map { t.tap(it) } }

    @Test fun `one tap acts at once`() = assertEquals(listOf(Act), taps(0))

    @Test fun `three in a row are quiet, and the second doesn't set it listening`() =
        assertEquals(listOf(Act, Nothing, Quiet), taps(1000, 1300, 1600))

    @Test fun `tapping on and on stays quiet`() =
        assertEquals(listOf(Act, Nothing, Quiet, Nothing, Nothing, Nothing), taps(0, 300, 600, 900, 1200, 1500))

    @Test fun `slower taps right after quiet don't start it again`() =
        assertEquals(listOf(Act, Nothing, Quiet, Nothing, Act), taps(0, 300, 600, 1500, 4000))

    @Test fun `an interruption and then a question are two taps`() =
        assertEquals(listOf(Act, Act, Act), taps(0, 1000, 2000))

    @Test fun `volume is never silent, and all of it is all of it`() {
        assertEquals(1, Device.step(0, 15))
        assertEquals(1, Device.step(1, 15))
        assertEquals(11, Device.step(73, 15))
        assertEquals(15, Device.step(100, 15))
    }

    // Blackout mode: Puck's own screen in red only, and dim.

    @Test fun `blackout mode lets nothing through but red`() {
        val m = Device.RED_ONLY
        assertEquals(20, m.size)
        for (i in 5 until 15) assertEquals("green and blue get nothing, whatever is drawn", 0f, m[i])
        assertEquals(listOf(0f, 0f, 0f, 1f, 0f), m.slice(15 until 20))   // what is see-through stays see-through
        for (i in 0 until 3) assertEquals("no colour is left out of the red: ${m[i]}", true, m[i] > 0.2f)
        assertEquals("nothing is added to black", 0f, m[4])
    }

    @Test fun `blackout mode is dim, at a level of its own`() {
        assertEquals(0.15f, Device.screenBrightness("", blackout = true, dark = Device.DARK, brightness = 0))
        assertEquals(0.15f, Device.screenBrightness("", blackout = true, dark = Device.DARK, brightness = 90))
        assertEquals(0.4f, Device.screenBrightness("", blackout = true, dark = 40, brightness = 90))
        assertEquals(0.9f, Device.screenBrightness("", blackout = false, dark = 40, brightness = 90))
        assertEquals("left to the watch", Device.NONE, Device.screenBrightness("", blackout = false, dark = Device.DARK, brightness = 0))
    }

    @Test fun `a light asked for is a light, in blackout mode too`() {
        for (colour in listOf("white", "red")) {
            assertEquals(1f, Device.screenBrightness(colour, blackout = true, dark = Device.DARK, brightness = 0))
            assertEquals(1f, Device.screenBrightness(colour, blackout = false, dark = Device.DARK, brightness = 20))
        }
        assertEquals("asked for white, it is white", false, Device.red("white", blackout = true))
        assertEquals(true, Device.red("red", blackout = true))
        assertEquals(true, Device.red("", blackout = true))
        assertEquals(false, Device.red("", blackout = false))
        assertEquals(false, Device.red("red", blackout = false))
    }

    @Test fun `the tile in blackout mode is red only`() {
        for (c in listOf(0xFF5EF2D6.toInt(), 0xFFFFB547.toInt(), 0xFFFFFFFF.toInt(), 0xFF0E2A22.toInt(), 0xFF9DB0AA.toInt())) {
            val r = Device.redOnly(c)
            assertEquals("green and blue of %08x".format(c), 0, r and 0xFFFF)
            assertEquals("its alpha", c ushr 24, r ushr 24)
            assertTrue("something of %08x is left to see".format(c), r shr 16 and 0xFF > 0)
        }
        assertEquals("black stays black", 0xFF000000.toInt(), Device.redOnly(0xFF000000.toInt()))
    }
}
