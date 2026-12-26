package net.puck.watch

import androidx.wear.protolayout.ActionBuilders
import androidx.wear.protolayout.ColorBuilders
import androidx.wear.protolayout.LayoutElementBuilders
import androidx.wear.protolayout.LayoutElementBuilders.Arc
import androidx.wear.protolayout.LayoutElementBuilders.ArcLine
import androidx.wear.protolayout.LayoutElementBuilders.Box
import androidx.wear.protolayout.LayoutElementBuilders.Column
import androidx.wear.protolayout.LayoutElementBuilders.Image
import androidx.wear.protolayout.LayoutElementBuilders.LayoutElement
import androidx.wear.protolayout.LayoutElementBuilders.Row
import androidx.wear.protolayout.LayoutElementBuilders.SpanText
import androidx.wear.protolayout.LayoutElementBuilders.Spannable
import androidx.wear.protolayout.LayoutElementBuilders.Text
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TileTest {
    private val now = 1_800_000_000_000L
    private val wrist = TileFace.Wrist(heartRate = 107, steps = 5960)
    private fun timer(label: String, leftS: Int, of: Int, ringing: Boolean = false) =
        Timers.Timer(1, label, now + leftS * 1000L, of, ringing)
    private fun face(timers: List<Timers.Timer> = emptyList(), w: TileFace.Wrist = wrist, red: Boolean = false, lively: Boolean = true) =
        TileFace.layout("net.puck.watch", 240f, 240f, timers, w, now, red, lively)

    private fun all(e: LayoutElement): List<Any> = listOf<Any>(e) + when (e) {
        is Box -> e.contents.flatMap { all(it) }
        is Row -> e.contents.flatMap { all(it) }
        is Column -> e.contents.flatMap { all(it) }
        is Arc -> e.contents
        is Spannable -> e.spans
        else -> emptyList()
    }
    private fun texts(e: LayoutElement) = all(e).mapNotNull { (it as? Text)?.text?.value ?: (it as? SpanText)?.text?.value }.joinToString("")
    private fun colours(e: LayoutElement): List<ColorBuilders.ColorProp> = all(e).mapNotNull {
        when (it) { is Text -> it.fontStyle?.color; is SpanText -> it.fontStyle?.color; is ArcLine -> it.color; else -> null }
    }

    @Test fun `a tap anywhere opens Puck already listening, as a tap in the app does`() {
        val root = face() as Box
        val open = root.modifiers!!.clickable!!.onClick as ActionBuilders.LaunchAction
        assertEquals(MainActivity::class.java.name, open.androidActivity!!.className)
        assertEquals(true, (open.androidActivity!!.keyToExtraMapping[MainActivity.EXTRA_TALK] as ActionBuilders.AndroidBooleanExtra).value)
        assertEquals("Talk to Puck", root.modifiers!!.semantics!!.contentDescription!!.value)
        assertEquals(listOf(TileFace.PUCK, TileFace.PUCK_SHUT), all(root).filterIsInstance<Image>().map { it.resourceId!!.value })
    }

    @Test fun `Puck breathes and blinks, forever while it is shown, and a renderer that can't shows it still with its eyes open`() {
        val root = face() as Box
        val puck = root.contents.first() as Box
        val breath = puck.modifiers!!.transformation!!.scaleX!!
        assertEquals(1f, breath.value, 0f)
        assertEquals(1f + TileFace.BREATH, animated(breath.dynamicValue!!, "getToValue") as Float, 1e-6f)
        assertTrue("without end", spec(breath.dynamicValue!!).repeatable!!.hasInfiniteIteration())
        val shut = all(root).filterIsInstance<Image>().single { it.resourceId!!.value == TileFace.PUCK_SHUT }.modifiers!!.opacity!!
        assertEquals("unseen unless the renderer runs the blink", 0f, shut.value, 0f)
        // One pass of 0 to 2 makes the shut picture's opacity 0, 1, 0: below 1 the pass itself, above it 2 less it.
        val opacity = shut.dynamicValue!!
        assertEquals("ConditionalFloatOp", opacity.javaClass.simpleName)
        val pass = animated(opacity, "getValueIfTrue")!!
        assertEquals(2f, animated(pass, "getToValue") as Float, 0f)
        val blink = spec(pass).repeatable!!
        assertTrue("without end", blink.hasInfiniteIteration())
        assertEquals("each pass from 0 again", androidx.wear.protolayout.expression.AnimationParameterBuilders.REPEAT_MODE_RESTART, blink.repeatMode)
        assertEquals("a few seconds open before each", TileFace.BLINK_MS, blink.forwardRepeatOverride!!.delayMillis)
    }
    // The animated value's class is the library's own; its getters are public.
    private fun animated(v: Any, getter: String) = v.javaClass.getMethod(getter).apply { isAccessible = true }.invoke(v)
    private fun spec(v: Any) = animated(v, "getAnimationSpec") as androidx.wear.protolayout.expression.AnimationParameterBuilders.AnimationSpec

    @Test fun `a renderer too old for the blink gets Puck still, eyes open, and never the shut picture`() {
        assertTrue(TileFace.lively(1, 400)); assertTrue(TileFace.lively(1, 500)); assertTrue(TileFace.lively(2, 0))
        assertTrue(!TileFace.lively(1, 300) && !TileFace.lively(1, 0))   // Wear OS 5 and before: its emulator says 1.300
        val f = face(listOf(timer("pcr", 450, 900)), lively = false)
        assertEquals(listOf(TileFace.PUCK), all(f).filterIsInstance<Image>().map { it.resourceId!!.value })
        assertTrue("no transformation or opacity it would drop", all(f).filterIsInstance<Box>().none { it.modifiers?.transformation != null })
        assertTrue("the timer is still there", all(f).any { it is Arc })
    }

    @Test fun `a renderer that can't count says when the timer ends, and its ring is round dots lit for what was left`() {
        assertTrue(TileFace.ticking(1, 200, 30) && TileFace.ticking(1, 400, 30) && TileFace.ticking(2, 0, 30))
        assertTrue("the Wear OS 3 emulator's renderer: 1.0, on Android 11", !TileFace.ticking(1, 0, 30) && !TileFace.ticking(1, 100, 30))
        assertTrue("Wear OS 4's emulator says 1.0 too, and counts", TileFace.ticking(1, 0, 33) && TileFace.ticking(1, 0, 36))
        fun old(timers: List<Timers.Timer>) = TileFace.layout("net.puck.watch", 198f, 198f, timers, wrist, now, false,
            lively = false, ticking = false) { "14:32" }
        val f = old(listOf(timer("pcr", 450, 900), timer("eggs", 900, 900)))
        assertTrue(texts(f), texts(f).startsWith("pcr at 14:32  +1"))
        val dots = all(f).filterIsInstance<Arc>().flatMap { it.contents }.filterIsInstance<ArcLine>()
        assertEquals("a dot each, and nothing over them", TileFace.DOTS, dots.size)
        assertEquals("the first half lit, from the top", List(TileFace.DOTS) { if (it < 30) 0xFFFFB547.toInt() else 0xFF1E4A43.toInt() },
            dots.map { it.color!!.argb })
        assertTrue("no value it would only show as it was when asked", all(f).none {
            (it as? Text)?.text?.dynamicValue != null || (it as? ArcLine)?.length?.dynamicValue != null })
        assertTrue("no line ends it can't draw", dots.all { it.strokeCap == null && it.length!!.value == TileFace.SLIVER })
        assertTrue("its sizes are the smaller watch's", dots.all { it.thickness!!.value == 3.5f * TileFace.scale(198f) })
        val long = old(listOf(timer("overnight digest", 450, 900)))
        assertTrue("no wider than the countdown's row: ${texts(long)}", texts(long).startsWith("overnight at 14:32"))
        val done = old(listOf(timer("eggs", -5, 300, ringing = true)))
        assertTrue(texts(done), texts(done).startsWith("eggs done"))
        assertTrue(all(done).filterIsInstance<ArcLine>().all { it.color!!.argb == 0xFFFFB547.toInt() })
    }

    @Test fun `with nothing running it is Puck and the wrist, nothing else`() {
        val f = face()
        assertTrue(all(f).none { it is Arc })
        assertEquals("107 bpm   5,960 steps", texts(f))
        assertEquals("", texts(face(w = TileFace.Wrist(null, null))))
        assertEquals("72 bpm", texts(face(w = TileFace.Wrist(72, null))))
    }

    private fun litArc(f: LayoutElement) = all(f).filterIsInstance<Arc>().flatMap { it.contents }.filterIsInstance<ArcLine>()
        .single { it.color!!.argb == 0xFFFFB547.toInt() }

    @Test fun `a timer is a ring of dots lit for the share still to run, and counts down by itself`() {
        val f = face(listOf(timer("pcr", leftS = 450, of = 900)))
        val lines = all(f).filterIsInstance<Arc>().flatMap { it.contents }.filterIsInstance<ArcLine>()
        assertEquals("the unlit dots, one lit arc, the cuts between the dots", 2 * TileFace.DOTS + 1, lines.size)
        val lit = litArc(f)
        assertEquals(180f, lit.length!!.value, 0.5f)
        assertNotNull("the renderer shortens it by the second", lit.length!!.dynamicValue)
        val dynamic = lines.count { it.length?.dynamicValue != null || it.color?.dynamicValue != null }
        assertEquals("one live value for the whole ring: the renderer has a limit", 1, dynamic)
        val time = all(f).filterIsInstance<Text>().first { it.text!!.value.contains(":") }
        assertEquals("7:30", time.text!!.value)
        assertNotNull("and the renderer counts it down", time.text!!.dynamicValue)
        assertTrue(texts(f).startsWith("pcr "))
    }

    @Test fun `the cuts lie between the dots, never on them`() {
        val arcs = all(face(listOf(timer("pcr", 450, 900)))).filterIsInstance<Arc>()
        fun spans(colour: Int) = arcs.filter { a -> a.contents.any { (it as? ArcLine)?.color?.argb == colour } }.single().let { a ->
            var at = a.anchorAngle!!.value
            a.contents.mapNotNull { e ->
                val len = (e as? ArcLine)?.length?.value ?: (e as LayoutElementBuilders.ArcSpacer).length!!.value
                val span = if (e is ArcLine) at to at + len else null
                at += len; span
            }
        }
        val dots = spans(0xFF1E4A43.toInt()); val cuts = spans(0xFF000000.toInt())
        assertEquals(TileFace.DOTS, dots.size); assertEquals(TileFace.DOTS, cuts.size)
        assertEquals(3f, (dots[0].first + dots[0].second) / 2, 0.01f)   // the first dot halfway along its sixth of a minute
        for (i in 0 until TileFace.DOTS) {
            assertEquals("cut $i starts where dot $i ends", dots[i].second, cuts[i].first, 0.01f)
            assertEquals("and ends where the next begins", if (i + 1 < TileFace.DOTS) dots[i + 1].first else dots[0].first + 360f, cuts[i].second, 0.01f)
        }
    }

    @Test fun `a timer ringing is done, the whole ring lit, and nothing left to count`() {
        val f = face(listOf(timer("eggs", leftS = -5, of = 300, ringing = true)))
        val lit = litArc(f)
        assertEquals(360f, lit.length!!.value, 0.01f)
        assertNull(lit.length!!.dynamicValue)
        val time = all(f).filterIsInstance<Text>().first { it.text!!.value == "done" }
        assertNull(time.text!!.dynamicValue)
    }

    @Test fun `the soonest timer is the one shown, and the others are counted`() {
        val f = face(listOf(timer("later", leftS = 3000, of = 3600), timer("soon", leftS = 60, of = 120), timer("third", 5000, 6000)))
        assertTrue(texts(f), texts(f).startsWith("soon 1:00  +2"))
    }

    /** Every size on the face that isn't the pictures' (those are the screen's own): gaps, words, how thick the ring is. */
    private fun sizes(e: LayoutElement): List<Float> = all(e).flatMap { x ->
        when (x) {
            is Box -> x.modifiers?.padding?.let { p -> listOfNotNull(p.top, p.bottom, p.start, p.end).map { it.value } }.orEmpty()
            is Text -> listOfNotNull(x.fontStyle?.size?.value)
            is SpanText -> listOfNotNull(x.fontStyle?.size?.value)
            is ArcLine -> listOfNotNull(x.thickness?.value)
            else -> emptyList()
        }
    }
    private fun dot(f: LayoutElement) = all(f).filterIsInstance<Arc>().flatMap { it.contents }.filterIsInstance<ArcLine>()
        .first { it.color!!.argb == 0xFF1E4A43.toInt() }.length!!.value
    private fun at(widthDp: Float, w: TileFace.Wrist = TileFace.Wrist(142, 23_456)) =
        TileFace.layout("net.puck.watch", widthDp, widthDp, listOf(timer("pcr", 450, 900), timer("eggs", 900, 900)), w, now, false)

    @Test fun `on a smaller watch it is the same face made smaller, as Puck's picture is, and on the Pixel Watch 4 just as it was`() {
        assertEquals(1f, TileFace.scale(240f), 0f)
        assertEquals("a 40 mm Galaxy Watch, 396 px", 0.825f, TileFace.scale(198f), 1e-6f)
        val laidOut = sizes(at(240f))
        // At 240 dp the sizes it always had: 25 dp in from the top and bottom, the time 17 sp, its label and the
        // others 13, the wrist's numbers 15 and their units 12, a ring 3.5 dp thick inset 6 dp, its cuts 5.5 inset 5.
        assertEquals(setOf(25f, 17f, 13f, 15f, 12f, 3.5f, 6f, 5.5f, 5f), laidOut.toSet())
        assertEquals("square dots on a 240 dp screen, as before", 3.5f / 113f * 57.29578f, dot(at(240f)), 0f)
        // Every watch from the first Pixel Watches (192 dp) to a fifth bigger than the Pixel Watch 4: all in step with the width.
        for (w in listOf(192f, 198f, 208f, 216f, 225f, 228f, 233f, 248f, 288f)) {
            val sized = sizes(at(w))
            assertEquals("$w dp: as many sizes", laidOut.size, sized.size)
            for ((i, s) in sized.withIndex()) assertEquals("$w dp, size $i", laidOut[i] * w / 240f, s, 1e-3f)
            assertEquals("$w dp: the same dots round the same ring", dot(at(240f)), dot(at(w)), 1e-3f)
            assertEquals("what it says doesn't change", texts(at(240f)), texts(at(w)))
        }
    }

    @Test fun `past a fifth smaller or bigger the words stop shrinking or growing, and the ring still keeps to the edge`() {
        assertEquals(0.8f, TileFace.scale(150f), 0f); assertEquals(1.2f, TileFace.scale(400f), 0f)
        assertEquals(sizes(at(192f)), sizes(at(170f)))
        assertEquals(sizes(at(288f)), sizes(at(320f)))
        // The ring still runs the real width's way round, as far in from the edge as at 192 dp: its dots a little
        // longer round it, never running into each other.
        val small = dot(at(170f))
        assertTrue("$small", small > dot(at(192f)) && small < 360f / TileFace.DOTS / 2)
    }

    @Test fun `in blackout mode every colour on it is red only`() {
        val f = face(listOf(timer("pcr", 450, 900)), red = true)
        val cs = colours(f)
        assertTrue(cs.size > 2 * TileFace.DOTS)
        for (c in cs) assertEquals("%08x".format(c.argb), 0, c.argb and 0xFFFF)
        assertTrue(TileFace.version(true) != TileFace.version(false))
    }

    @Test fun `a label is cut between characters as people count them, never in half of one`() {
        val tubes = "a\uD83E\uDDEA\uD83E\uDDEA\uD83E\uDDEA\uD83E\uDDEA\uD83E\uDDEA\uD83E\uDDEA\uD83E\uDDEA"   // a and seven test tubes
        assertEquals("a\uD83E\uDDEA", TileFace.cut(tubes, 2))
        assertEquals("pcr", TileFace.cut("pcr", 12))
        for (ticking in listOf(true, false)) {
            val f = TileFace.layout("net.puck.watch", 240f, 240f, listOf(timer(tubes, 450, 900)), wrist, now, false, ticking = ticking) { "14:32" }
            val label = all(f).filterIsInstance<Text>().first().text!!.value
            assertTrue("'$label'", label.none { it.isSurrogate() } || label.indices.all { i ->
                !label[i].isHighSurrogate() || i + 1 < label.length && label[i + 1].isLowSurrogate() })
            assertTrue("'$label'", label.startsWith("a\uD83E\uDDEA"))
        }
    }

    @Test fun `what people count as one character stays whole - flags, families, skin tones, accents, keycaps`() {
        val us = "\uD83C\uDDFA\uD83C\uDDF8"; val gb = "\uD83C\uDDEC\uD83C\uDDE7"
        val scientist = "\uD83D\uDC69\u200D\uD83D\uDD2C"                       // woman, ZWJ, microscope
        val family = "\uD83D\uDC68\uD83C\uDFFD\u200D\uD83D\uDC69\u200D\uD83D\uDC67"   // with a skin tone in it
        val thumb = "\uD83D\uDC4D\uD83C\uDFFD"
        val england = "\uD83C\uDFF4\uDB40\uDC67\uDB40\uDC62\uDB40\uDC65\uDB40\uDC6E\uDB40\uDC67\uDB40\uDC7F"   // a flag of tags
        val keycap = "1\uFE0F\u20E3"
        assertEquals(us, TileFace.cut(us + gb, 1))
        assertEquals(us + gb, TileFace.cut(us + gb + us, 2))
        assertEquals(scientist, TileFace.cut(scientist + scientist, 1))
        assertEquals(scientist + scientist, TileFace.cut(scientist + scientist + "x", 2))
        assertEquals(family, TileFace.cut(family + "x", 1))
        assertEquals(thumb, TileFace.cut("$thumb ok", 1))
        assertEquals("e\u0301", TileFace.cut("e\u0301tude", 1))
        assertEquals(england, TileFace.cut(england + us, 1))
        assertEquals(keycap + "2", TileFace.cut(keycap + "23", 2))
        assertEquals("pcr", TileFace.cut("pcr digest", 3))
        assertEquals("", TileFace.cut("pcr", 0))
    }

    @Test fun `a long timer is shown in hours and minutes, as the renderer counts it, and fits`() {
        fun time(leftS: Int, of: Int) = all(face(listOf(timer("digest", leftS, of)))).filterIsInstance<Text>()
            .first { it.text?.dynamicValue != null }
        val day = time(16 * 3600 + 20 * 60, 24 * 3600)
        assertEquals("16:20h", day.text!!.value)
        assertEquals("as wide as the most it says, 24:00h", "00:00h", day.layoutConstraintsForDynamicText!!.patternForLayout)
        assertEquals("the minute rounded up", "1:40h", time(99 * 60 + 1, 100 * 60).text!!.value)
        assertEquals("0:01h", time(30, 100 * 60).text!!.value)
        assertEquals("under 100 minutes, as before", "99:00", time(99 * 60, 99 * 60).text!!.value)
        assertEquals("00:00", time(99 * 60, 99 * 60).layoutConstraintsForDynamicText!!.patternForLayout)
        for (s in listOf(16 * 3600L + 20 * 60, 100 * 60L, 59L, 1L)) {   // the app's line says the same
            assertEquals(time(s.toInt(), 24 * 3600).text!!.value, TileFace.clock(s, 24 * 3600))
        }
        // The renderer's own count: hours, a colon, minutes, and the h.
        val live = day.text!!.dynamicValue!!.let { it.javaClass.getMethod("toDynamicStringProto").apply { isAccessible = true }.invoke(it).toString() }
        assertTrue(live, live.contains("value: \"h\"") && live.contains("value: \":\""))
    }

    @Test fun `when a timer ends is told as the watch tells the time, 12 hours or 24`() {
        val at = 1_800_000_000_000L
        assertTrue(TileFace.endsAt(true, java.util.Locale.US)(at).matches(Regex("""\d{1,2}:\d{2}""")))
        val half = TileFace.endsAt(false, java.util.Locale.US)(at)
        assertTrue("'$half': 2:32 alone could be either", half.matches(Regex("""\d{1,2}:\d{2} [AP]M""")))
        val f = TileFace.layout("net.puck.watch", 198f, 198f, listOf(timer("overnight digest", 13 * 3600, 16 * 3600)), wrist, now, false,
            lively = false, ticking = false, endsAt = TileFace.endsAt(false, java.util.Locale.US))
        val row = texts(f)
        assertTrue(row, row.matches(Regex("""overnig at \d{1,2}:\d{2} [AP]M.*""")) || row.matches(Regex("""overni at \d{1,2}:\d{2} [AP]M.*""")))
    }

    @Test fun `the red button is on it when there is something to stop, and a touch there freezes and doesn't talk`() {
        assertTrue("nothing to stop, no button", all(face()).none { (it as? Image)?.resourceId?.value == TileFace.FREEZE })
        for (w in listOf(192f, 240f, 288f)) {
            val k = TileFace.scale(w)
            val root = TileFace.layout("net.puck.watch", w, w, emptyList(), wrist, now, false, freeze = true) as Box
            assertEquals("the rest of it still talks", MainActivity.EXTRA_TALK, opened(root))
            val place = root.contents.last() as Box   // (the last one lies over the others)
            val button = place.contents.single() as Box
            assertEquals(MainActivity.EXTRA_FREEZE, opened(button))
            assertEquals("Freeze the machines", button.modifiers!!.semantics!!.contentDescription!!.value)
            assertEquals(TileFace.FREEZE, (button.contents.single() as Image).resourceId!!.value)
            // Where it is in the app: in the middle of what the gaps leave, so by half of each from the screen's own middle.
            val gaps = place.modifiers!!.padding!!
            assertEquals(RedSpot.RIGHT * k, gaps.start!!.value / 2, 1e-3f)
            assertEquals(RedSpot.DOWN * k, gaps.top!!.value / 2, 1e-3f)
            val touch = (button.width as androidx.wear.protolayout.DimensionBuilders.DpProp).value
            assertTrue("a finger's width at least: $touch", touch >= 44f)
            assertTrue("and there is room for it", touch <= w - gaps.start!!.value && touch <= w - gaps.top!!.value)
            // All of it on the round screen, inside the timer's ring.
            assertTrue(kotlin.math.hypot(RedSpot.RIGHT, RedSpot.DOWN) + RedSpot.SIZE / 2 <= 113f)
        }
    }
    private fun opened(b: Box) = (b.modifiers!!.clickable!!.onClick as ActionBuilders.LaunchAction).androidActivity!!.keyToExtraMapping.keys.single()

    @Test fun `the pictures it asks for are the ones for its mode`() {
        for (red in listOf(false, true)) {
            val r = TileFace.resources(TileFace.version(red), 120)
            assertTrue("the red button too", r.idToImageMapping[TileFace.FREEZE]!!.inlineResource!!.data.contentEquals(RedSpot.png(15, red)))
            for ((id, shut) in listOf(TileFace.PUCK to false, TileFace.PUCK_SHUT to true)) {
                val png = r.idToImageMapping[id]!!.inlineResource!!.data
                assertTrue("$id red=$red", png.contentEquals(Portrait.png(120, TileFace.SCALE, TileFace.LIFT, red, shut)))
            }
        }
    }
}
