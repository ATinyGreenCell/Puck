package net.puck.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Random
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

class MotionTest {
    // ---- the flick ----
    private class Wrist { val x = ArrayList<FloatArray>(); private val r = Random(1)
        private fun n() = (r.nextGaussian() * 0.12).toFloat()
        fun still(s: Double) = apply { repeat((s * 50).toInt()) { x.add(floatArrayOf(n(), n(), n())) } }
        /** Half a sine of turning: [peak] rad/s for [s] seconds, with [aside] of it on the other axes. */
        fun turn(peak: Double, s: Double, aside: Double = 0.2) = apply { val k = (s * 50).toInt().coerceAtLeast(2)
            repeat(k) { val v = peak * sin(PI * (it + 0.5) / k); x.add(floatArrayOf(v.toFloat() + n(), (aside * v).toFloat() + n(), (-aside * v).toFloat() + n())) } }
        fun flicks(): Int { val f = Flick(); return x.withIndex().count { (i, g) -> f.feed((i + 1) * 20_000_000L, g[0], g[1], g[2]) } }
    }

    @Test fun `out and back is a flick, either way round`() {
        assertEquals(1, Wrist().still(1.0).turn(10.0, 0.2).turn(-9.0, 0.22).still(1.0).flicks())
        assertEquals(1, Wrist().still(1.0).turn(-9.0, 0.2).turn(8.0, 0.2).still(1.0).flicks())
    }
    @Test fun `two flicks are two steps`() =
        assertEquals(2, Wrist().still(1.0).turn(10.0, 0.2).turn(-9.0, 0.22).still(1.2).turn(10.0, 0.2).turn(-9.0, 0.22).still(1.0).flicks())
    @Test fun `raising the wrist to look isn't one`() =
        assertEquals(0, Wrist().still(1.0).turn(7.0, 0.35).turn(-2.0, 0.15).still(1.0).flicks())
    @Test fun `shaking a tube isn't one`() =
        assertEquals(0, Wrist().still(1.0).apply { repeat(8) { turn(10.0, 0.15); turn(-10.0, 0.15) } }.still(1.0).flicks())
    @Test fun `inverting a tube isn't one`() =
        assertEquals(0, Wrist().still(1.0).apply { repeat(4) { turn(5.0, 0.6); turn(-5.0, 0.6) } }.still(1.0).flicks())
    @Test fun `pouring, and back, isn't one`() = assertEquals(0, Wrist().still(1.0).turn(2.5, 0.8).still(1.0).turn(-2.5, 0.8).still(1.0).flicks())
    @Test fun `an arm thrown about isn't one`() =
        assertEquals(0, Wrist().still(1.0).turn(8.0, 0.2, aside = 1.3).turn(-8.0, 0.2, aside = 1.3).still(1.0).flicks())

    // ---- the shaker and the stir plate ----
    private fun turning(hz: Double, size: Double, noise: Double, rate: Double, of: Turning, seconds: Double = 9.0,
                        more: (Double) -> Double = { 0.0 }): Turning.Reading? {
        val r = Random(3); var t = 0.0
        while (t < seconds) {
            of.feed((t * 1e9).toLong() + 1, (size * cos(2 * PI * hz * t) + noise * r.nextGaussian() + more(t)).toFloat(),
                (size * sin(2 * PI * hz * t) + noise * r.nextGaussian()).toFloat(), (9.81 + noise * r.nextGaussian()).toFloat())
            t += (1 + 0.1 * r.nextGaussian()) / rate   // a sensor's clock isn't a metronome
        }
        return of.read()
    }
    private fun shaker() = Turning(0.4, 10.0, 0.06)
    private fun stir() = Turning(0.8, 24.0, 1.5)

    @Test fun `a shaker's speed to within one rpm`() {
        for (rpm in listOf(40, 60, 110, 150, 200, 225, 300)) {
            val w = 2 * PI * rpm / 60
            val got = turning(rpm / 60.0, 0.0095 * w * w, 0.05, 100.0, shaker())!!   // a 19 mm orbit
            assertEquals("$rpm", rpm.toDouble(), got.rpm, 1.0)
            assertTrue("$rpm steady", got.steady)
            assertEquals("$rpm orbit", 19.0, Gauges.orbitMm(got), 1.5)
        }
    }
    @Test fun `a stir bar's speed to within one rpm`() {
        for (rpm in listOf(60, 120, 350, 600, 1000, 1400)) assertEquals("$rpm", rpm.toDouble(), turning(rpm / 60.0, 12.0, 0.6, 50.0, stir())!!.rpm, 1.0)
    }
    @Test fun `on a bench that stands still there is no speed`() {
        assertNull(turning(1.0, 0.0, 0.03, 100.0, shaker())); assertNull(turning(1.0, 0.0, 0.4, 50.0, stir()))
    }
    @Test fun `not steady while somebody bumps it, or before a whole window`() {
        val r = Random(5)
        assertFalse(turning(2.5, 1.0, 0.05, 100.0, shaker()) { if (it % 1.3 < 0.1) 12.0 * r.nextGaussian() else 0.0 }?.steady ?: false)
        assertFalse(turning(2.5, 1.0, 0.05, 100.0, shaker(), seconds = 4.5)?.steady ?: false)
    }
    @Test fun `the top of what the compass can follow isn't said`() =
        assertNull(Gauges.sayable(Turning.Reading(1445.0, 20.0, true)))
}
