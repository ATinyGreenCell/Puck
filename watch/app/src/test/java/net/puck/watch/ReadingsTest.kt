package net.puck.watch

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.hypot

class ReadingsTest {
    /** A dsDNA spectrum as a NanoDrop gives it, 220-350 nm, absorbance at 10 mm: the peak at 260, A280 at 0.54 of it
     *  (260/280 1.86), a trough near 230 at 0.47 of it (260/230 2.1), rising again below, next to nothing by 320. */
    private fun dna(peak: Double = 3.05): JSONArray {
        val y = JSONArray()
        for (nm in 220..350) {
            val band = exp(-((nm - 259.0) / 26.8).let { it * it })
            val shoulder = 0.9 * exp(-((nm - 210.0) / 15.2).let { it * it })
            y.put(peak * (band + shoulder) + 0.004 * ((nm * 7) % 5 - 2))
        }
        return y
    }

    private fun args(y: JSONArray? = dna(), seconds: Double? = null) = JSONObject()
        .put("title", "NanoDrop \u00b7 dsDNA").put("value", "152.3").put("unit", "ng/\u00b5L")
        .put("lines", JSONArray().put("260/280  1.86").put("260/230  2.10"))
        .put("note", "")
        .apply { if (y != null) put("curve", JSONObject().put("x0", 220).put("dx", 1).put("y", y).put("marks", JSONArray().put(230).put(260).put(280))) }
        .apply { if (seconds != null) put("seconds", seconds) }

    @Test fun `a reading goes up with its curve, marks where they belong, and stays five minutes unless told otherwise`() {
        val r = Readings()
        val answer = r.call(Readings.TOOL, args(), now = 1_000L)!!
        assertTrue(answer.getBoolean("shown"))
        val card = r.shown.value!!
        assertEquals("152.3", card.value)
        assertEquals(listOf("260/280  1.86", "260/230  2.10"), card.lines)
        assertEquals(1_000L + 300_000L, card.untilMs)
        assertEquals(listOf("230", "260", "280"), card.marks.map { it.label })
        // 260 nm is 40 of the 130 nm across, from LEFT to RIGHT
        val x260 = Readings.LEFT + (Readings.RIGHT - Readings.LEFT) * 40f / 130f
        assertEquals(x260, card.marks[1].x, 1e-4f)
        assertEquals(x260, card.path!!.marks[1], 1e-4f)
    }

    @Test fun `another tool is none of its business, and seconds 0 takes the reading down`() {
        val r = Readings()
        assertNull(r.call("self.screen.protocol", args()))
        r.call(Readings.TOOL, args())
        val cleared = r.call(Readings.TOOL, JSONObject().put("seconds", 0))!!
        assertFalse(cleared.getBoolean("shown"))
        assertNull(r.shown.value)
    }

    @Test fun `a newer reading takes the place of the one up, and putting the old one away leaves it`() {
        val r = Readings()
        r.call(Readings.TOOL, args())
        val first = r.shown.value!!
        r.call(Readings.TOOL, args().put("value", "88.0"))
        val second = r.shown.value!!
        assertEquals("88.0", second.value)
        r.dismiss(first.id)   // (the first one's time running out, after the second came)
        assertEquals(second, r.shown.value)
        r.dismiss(second.id)
        assertNull(r.shown.value)
    }

    @Test fun `what can't be shown is refused, and said why`() {
        val r = Readings()
        val nothing = r.call(Readings.TOOL, JSONObject().put("title", "NanoDrop"))!!
        assertFalse(nothing.getBoolean("shown"))
        assertTrue(nothing.getString("reason").isNotEmpty())
        assertNull(r.shown.value)
        assertFalse(r.call(Readings.TOOL, args().put("seconds", "soon"))!!.getBoolean("shown"))
    }

    @Test fun `a curve that can't be drawn is left out, and the number still shows`() {
        val r = Readings()
        val mostlyGone = JSONArray().apply { repeat(131) { put(if (it % 3 == 0) it * 0.01 else JSONObject.NULL) } }
        r.call(Readings.TOOL, args(mostlyGone))
        assertNull("two thirds missing", r.shown.value!!.path)
        assertEquals("152.3", r.shown.value!!.value)
        r.call(Readings.TOOL, args().put("curve", JSONObject().put("x0", 220).put("dx", -1).put("y", dna())))
        assertNull("a step backwards", r.shown.value!!.path)
        r.call(Readings.TOOL, args().put("curve", JSONObject().put("y", JSONArray().apply { repeat(Readings.MOST_POINTS + 1) { put(0.1) } })))
        assertNull("too many points", r.shown.value!!.path)
    }

    @Test fun `a few missing numbers are drawn straight across`() {
        val y = doubleArrayOf(Double.NaN, 1.0, Double.NaN, Double.NaN, 4.0, Double.NaN)
        Readings.fill(y)
        assertEquals(listOf(1.0, 1.0, 2.0, 3.0, 4.0, 4.0), y.toList())
    }

    @Test fun `words from the server are one short line each, and no more than three lines`() {
        val r = Readings()
        r.call(Readings.TOOL, args().put("title", "Nano\nDrop\u0007 " + "x".repeat(80))
            .put("lines", JSONArray().put("a").put("b").put("c").put("d")).put("note", "low\u2028260/230"))
        val card = r.shown.value!!
        assertTrue(card.title.length <= 40 && '\n' !in card.title && '\u0007' !in card.title)
        assertEquals(listOf("a", "b", "c"), card.lines)
        assertEquals("low 260/230", card.note)
    }

    @Test fun `seconds are kept between five and thirty minutes`() {
        val r = Readings()
        r.call(Readings.TOOL, args(seconds = 1.0), now = 0L)
        assertEquals(5_000L, r.shown.value!!.untilMs)
        r.call(Readings.TOOL, args(seconds = 1e9), now = 0L)
        assertEquals(1_800_000L, r.shown.value!!.untilMs)
    }

    @Test fun `the path is evenly spaced along the line, inside its box, peak at the top`() {
        val y = DoubleArray(131) { dna().getDouble(it) }
        val xy = Readings.pathOf(y)
        assertEquals(Readings.ALONG * 2, xy.size)
        val steps = (1 until Readings.ALONG).map { hypot(xy[2 * it] - xy[2 * it - 2], xy[2 * it + 1] - xy[2 * it - 1]) }
        val mean = steps.average()
        assertTrue("uneven: ${steps.min()}..${steps.max()} around $mean", steps.all { abs(it - mean) < mean * 0.05 })
        for (j in 0 until Readings.ALONG) {
            assertTrue(xy[2 * j] in Readings.LEFT - 1e-4f..Readings.RIGHT + 1e-4f)
            assertTrue(xy[2 * j + 1] in Readings.BOTTOM - 1e-4f..Readings.TOP + 1e-4f)
        }
        assertEquals(Readings.TOP, (0 until Readings.ALONG).maxOf { xy[2 * it + 1] }, 0.01f)
    }

    @Test fun `water reads as a flat line along the foot, not noise blown up`() {
        val xy = Readings.pathOf(DoubleArray(131) { 0.004 * ((it * 7) % 5 - 2) })
        val highest = (0 until Readings.ALONG).maxOf { xy[2 * it + 1] }
        assertTrue("highest $highest", highest < Readings.BOTTOM + 0.05f * (Readings.TOP - Readings.BOTTOM) + 0.02f)
    }

    private fun settled(path: CurvePath): Cloud {
        val cloud = Cloud()
        repeat(60) { cloud.step(1 / 30f, Scene(Shape.Phage, 0x5EF2D6, 0xFFFFFF), 0f) }
        repeat(60) { cloud.step(1 / 30f, Scene(Shape.Curve, 0x5EF2D6, 0xD6FFF4, path = path), 0f) }
        return cloud
    }

    @Test fun `the dots become the curve, between the number above and the lines below`() {
        val card = Readings().apply { call(Readings.TOOL, args()) }.shown.value!!
        val cloud = settled(card.path!!)
        var inBox = 0; var inWords = 0
        for (i in 0 until cloud.count) {
            val x = cloud.dots[i * Cloud.FLOATS]; val y = cloud.dots[i * Cloud.FLOATS + 1]
            if (x in Readings.LEFT - 0.03f..Readings.RIGHT + 0.03f && y in Readings.BOTTOM - 0.05f..Readings.TOP + 0.05f) inBox++
            // the number's band (above 0.4) and the lines' band (below -0.42): no dot of the curve there
            if (y > 0.40f || y < -0.42f) inWords++
        }
        assertTrue("$inBox of ${cloud.count} on the curve", inBox >= cloud.count * 98 / 100)
        assertTrue("$inWords among the words", inWords <= cloud.count / 200)
    }

    @Test fun `its peak is drawn brighter than its foot`() {
        val card = Readings().apply { call(Readings.TOOL, args()) }.shown.value!!
        val cloud = settled(card.path!!)
        val green = { i: Int -> cloud.dots[i * Cloud.FLOATS + 4] }
        val high = (0 until cloud.count).filter { i -> i % 9 != 0 && cloud.dots[i * Cloud.FLOATS + 1] > Readings.TOP - 0.06f }
        val low = (0 until cloud.count).filter { i -> i % 9 != 0 && cloud.dots[i * Cloud.FLOATS + 1] < Readings.BOTTOM + 0.04f }
        assertTrue(high.size > 20 && low.size > 20)
        assertTrue(high.map(green).average() > low.map(green).average() * 1.2)
    }

    @Test fun `half the dots make the line, the dust stays under it, and the marks stand at theirs`() {
        val card = Readings().apply { call(Readings.TOOL, args()) }.shown.value!!
        val path = card.path!!
        val cloud = settled(path)
        fun lineAt(x: Float): Float {   // the line's height at x, from the path itself
            var best = Float.MAX_VALUE; var y = 0f
            for (j in 0 until path.points) { val d = abs(path.xy[2 * j] - x); if (d < best) { best = d; y = path.xy[2 * j + 1] } }
            return y
        }
        var onLine = 0; var dust = 0
        for (i in 0 until cloud.count) {
            val x = cloud.dots[i * Cloud.FLOATS]; val y = cloud.dots[i * Cloud.FLOATS + 1]
            when {
                i % 9 == 0 -> assertTrue("mark dot $i at $x", path.marks.any { abs(it - x) < 0.01f })
                i % 20 < 10 -> { if (abs(y - lineAt(x)) < 0.03f) onLine++ }
                else -> { dust++; assertTrue("dust dot $i at $x,$y over the line ${lineAt(x)}", y <= lineAt(x) + 0.03f && y >= Readings.BOTTOM - 0.01f) }
            }
        }
        assertTrue("$onLine on the line", onLine > cloud.count * 4 / 10)
        assertTrue("$dust dust", dust > cloud.count * 4 / 10)
    }

    @Test fun `a curve scene with no line, or kicked hard, stays finite and on the screen`() {
        val cloud = Cloud()
        repeat(40) { cloud.step(1 / 30f, Scene(Shape.Curve, 0x5EF2D6, 0xFFFFFF), 1f); if (it % 7 == 0) cloud.kick(3f) }
        assertTrue(cloud.dots.all { it.isFinite() })
        val card = Readings().apply { call(Readings.TOOL, args()) }.shown.value!!
        repeat(40) { cloud.step(5f, Scene(Shape.Curve, 0x5EF2D6, 0xFFFFFF, path = card.path), 1f); cloud.kick(3f) }
        assertTrue(cloud.dots.all { it.isFinite() })
    }

    /** To look at: PUCK_CLOUD=folder ../tools/watch-build :app:testDebugUnitTest writes the reading's dots too. */
    @Test fun draw() {
        val to = System.getenv("PUCK_CLOUD") ?: return
        val card = Readings().apply { call(Readings.TOOL, args()) }.shown.value!!
        val cloud = settled(card.path!!)
        File(to, "reading-dsDNA.csv").writeText(cloud.dots.toList().chunked(Cloud.FLOATS).joinToString("\n") { it.joinToString(",") })
        assertNotNull(card.path)
    }
}
