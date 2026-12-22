package net.puck.watch

import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONObject
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/**
 * A reading from one of the lab's machines, on the wrist: the server's `self.screen.reading` (the NanoDrop's DNA
 * concentration first). The big number and its unit, a few short lines under it (260/280, 260/230), a warning in amber,
 * and the curve it came from, which the cloud's own dots become (Shape.Curve): Puck turns into the spectrum, and back
 * into Puck when it goes. A newer reading takes the place of the one up; a tap puts it away, and so do its time running
 * out, three taps, and a new question (Screen.kt). Kept only while the app runs: a reading is for now, and the server
 * writes it in the notebook for good.
 */
class Readings {
    /** [path]: the curve as the dots draw it, worked out once ([pathOf]); [marks]: where its labels go, and what they say. */
    data class Card(val id: Long, val title: String, val value: String, val unit: String, val lines: List<String>,
                    val note: String, val path: CurvePath?, val marks: List<Mark>, val untilMs: Long)

    /** A mark's label, [x] in the cloud's space (-1..1). */
    data class Mark(val x: Float, val label: String)

    val shown = MutableStateFlow<Card?>(null)
    private var made = 0L

    /** A tool call from the server; null for a tool that isn't this one. */
    @Synchronized fun call(name: String, args: JSONObject, now: Long = System.currentTimeMillis()): JSONObject? {
        if (name != TOOL) return null
        val seconds = if (args.has("seconds")) args.optDouble("seconds", Double.NaN) else DEFAULT_S
        if (!seconds.isFinite()) return JSONObject().put("shown", false).put("reason", "seconds isn't a number")
        if (seconds <= 0.0) {
            shown.value = null
            return JSONObject().put("shown", false).put("reason", "cleared")
        }
        val card = parse(args, made + 1, now + (seconds.coerceIn(MIN_S, MOST_S) * 1000).toLong())
            ?: return JSONObject().put("shown", false).put("reason", "nothing to show: no value and no curve")
        made = card.id
        shown.value = card
        return JSONObject().put("shown", true)
    }

    /** Put away: tapped, or its time is up. Only that one: a newer reading that came meanwhile stays. */
    @Synchronized fun dismiss(id: Long) { if (shown.value?.id == id) shown.value = null }

    /** Three taps: whatever is up goes. */
    @Synchronized fun clear() { shown.value = null }

    companion object {
        const val TOOL = "self.screen.reading"
        const val DEFAULT_S = 300.0
        const val MIN_S = 5.0
        const val MOST_S = 1800.0
        const val MOST_POINTS = 1000   // a curve of more is refused: the NanoDrop's 220-350 nm is 131
        const val MOST_LINES = 3
        const val MOST_MARKS = 6
        /** Where the curve goes on the round screen, in the cloud's space: under the number, over the lines. Laid out on
         *  the 240 dp Pixel Watch 4: from 84 dp down to 144 dp, 168 dp wide, clear of the round edge. */
        const val LEFT = -0.70f
        const val RIGHT = 0.70f
        const val BOTTOM = -0.20f
        const val TOP = 0.30f
        /** Points along the line the dots are spread over. */
        const val ALONG = 256
        /** Heights of the line across the screen, for the dust under it. */
        const val ACROSS = 64
        /** The least absorbance the curve's height stands for (10 mm; about 25 ng/µL of dsDNA at its peak): water or
         *  a blank, whose noise is a few hundredths, stays a flat line along the foot, not noise blown up to fill the space,
         *  and a weak sample looks weak. */
        const val LEAST_SPAN = 0.5

        fun parse(args: JSONObject, id: Long, untilMs: Long): Card? {
            val value = clean(args.optString("value"), 14)
            val lines = args.optJSONArray("lines")?.let { a ->
                (0 until min(a.length(), MOST_LINES)).map { clean(a.optString(it), 32) }.filter { it.isNotEmpty() }
            } ?: emptyList()
            val curve = args.optJSONObject("curve")?.let(::curve)
            if (value.isEmpty() && curve == null) return null
            return Card(id, clean(args.optString("title"), 40), value, clean(args.optString("unit"), 12), lines,
                clean(args.optString("note"), 60), curve?.first, curve?.second ?: emptyList(), untilMs)
        }

        /** Words from a server, made safe to put on a screen: one line, no control characters, at most [most] long. */
        fun clean(s: String, most: Int): String =
            s.replace(Regex("[\\u0000-\\u001f\\u007f-\\u009f\\u2028\\u2029]"), " ").trim().take(most).trim()

        /** The curve and its marks' labels, or null for one that can't be drawn (too few real numbers, a step that isn't one). */
        fun curve(o: JSONObject): Pair<CurvePath, List<Mark>>? {
            val sent = o.optJSONArray("y") ?: return null
            val n = sent.length()
            if (n < 2 || n > MOST_POINTS) return null
            val y = DoubleArray(n) { sent.optDouble(it, Double.NaN) }
            if (y.count { it.isFinite() } < max(2, (n + 1) / 2)) return null
            fill(y)
            val x0 = o.optDouble("x0", 0.0)
            val dx = o.optDouble("dx", 1.0)
            if (!x0.isFinite() || !dx.isFinite() || dx <= 0.0) return null
            val x1 = x0 + dx * (n - 1)
            val marks = o.optJSONArray("marks")?.let { a -> (0 until min(a.length(), 24)).map { a.optDouble(it, Double.NaN) } }
                ?.filter { it.isFinite() && it >= x0 && it <= x1 }?.distinct()?.take(MOST_MARKS) ?: emptyList()
            val at = marks.map { LEFT + (RIGHT - LEFT) * ((it - x0) / (x1 - x0)).toFloat() }
            val path = CurvePath(pathOf(y), across(y), at.toFloatArray(), LEFT, RIGHT, BOTTOM, TOP)
            return path to marks.zip(at) { m, x -> Mark(x, if (m == Math.rint(m)) m.toLong().toString() else String.format(java.util.Locale.ROOT, "%.1f", m)) }
        }

        /** A missing number (NaN, from the server's null) between real ones: the straight line across; at either end: the
         *  nearest real one. Needs one real number at least. */
        internal fun fill(y: DoubleArray) {
            var last = -1
            for (k in y.indices) {
                if (!y[k].isFinite()) continue
                if (last < 0) { for (j in 0 until k) y[j] = y[k] }
                else for (j in last + 1 until k) y[j] = y[last] + (y[k] - y[last]) * (j - last) / (k - last)
                last = k
            }
            for (j in last + 1 until y.size) y[j] = y[last]
        }

        /** Each number's height on the screen, [BOTTOM]..[TOP]: absorbance from 0 (or below, if any is) up to the
         *  highest, and never less than [LEAST_SPAN] of it, so a flat line stays flat. */
        fun heightsOn(y: DoubleArray): FloatArray {
            val lo = min(0.0, y.min())
            val hi = max(y.max(), lo + LEAST_SPAN)
            return FloatArray(y.size) { (BOTTOM + (TOP - BOTTOM) * ((y[it] - lo) / (hi - lo))).toFloat() }
        }

        /** The line's height at [ACROSS] evenly spaced x from [LEFT] to [RIGHT]: where the dust under it goes up to. */
        fun across(y: DoubleArray): FloatArray {
            val py = heightsOn(y)
            val n = py.size
            return FloatArray(ACROSS) { j ->
                val q = j * (n - 1f) / (ACROSS - 1)
                val k = q.toInt().coerceAtMost(n - 2)
                py[k] + (py[k + 1] - py[k]) * (q - k)
            }
        }

        /**
         * The curve where it goes on the screen ([LEFT]..[RIGHT], [BOTTOM]..[TOP], [heightsOn]), as [ALONG] points
         * equally far apart along the line itself: x, y, x, y...
         */
        fun pathOf(y: DoubleArray): FloatArray {
            val n = y.size
            val px = FloatArray(n) { LEFT + (RIGHT - LEFT) * it / (n - 1f) }
            val py = heightsOn(y)
            val run = FloatArray(n)
            for (k in 1 until n) run[k] = run[k - 1] + hypot(px[k] - px[k - 1], py[k] - py[k - 1])
            val total = run[n - 1]
            val out = FloatArray(ALONG * 2)
            var k = 1
            for (j in 0 until ALONG) {
                val want = total * j / (ALONG - 1)
                while (k < n - 1 && run[k] < want) k++
                val piece = run[k] - run[k - 1]
                val f = if (piece > 0f) ((want - run[k - 1]) / piece).coerceIn(0f, 1f) else 0f
                out[2 * j] = px[k - 1] + (px[k] - px[k - 1]) * f
                out[2 * j + 1] = py[k - 1] + (py[k] - py[k - 1]) * f
            }
            return out
        }
    }
}
