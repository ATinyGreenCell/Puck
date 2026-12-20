package net.puck.watch

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.sign
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * A flick of the wrist: out and back, quickly, and still before and after. For hands in gloves: the next
 * step of a protocol, or a ringing timer's "stop". Fed the gyroscope; x runs along the forearm.
 *
 * What it must not take for a flick: raising the wrist to look (one turn, no return), shaking or
 * inverting a tube (more than one return), pouring (slow), an arm that swings (other axes).
 */
class Flick {
    private class Turn(val way: Float, val from: Long) { var until = from; var peak = 0f; var angle = 0f; var aside = 0f }

    private val turns = ArrayList<Turn>()
    private var now: Turn? = null
    private var last = 0L
    private var restUntil = 0L
    /** What the last movement looked like, for the log: how the limits are to be judged. */
    var seen = ""; private set

    /** [ns]: the sensor's own clock; the rest in radians a second. True once for each flick. */
    fun feed(ns: Long, x: Float, y: Float, z: Float): Boolean {
        val dt = if (last == 0L) 0f else ((ns - last) / 1e9f).coerceIn(0f, 0.1f)
        last = ns
        if (abs(x) >= MOVING) {
            val on = now?.takeIf { it.way == sign(x) } ?: Turn(sign(x), ns).also { now = it; turns.add(it) }
            on.until = ns; on.angle += abs(x) * dt
            on.peak = max(on.peak, abs(x)); on.aside = max(on.aside, max(abs(y), abs(z)))
        } else now = null
        if (turns.isEmpty() || ns - turns.last().until < STILL_NS) {
            if (turns.size > 40) turns.clear()   // minutes on a vortexer
            return false
        }
        val big = turns.filter { it.peak >= BIG }
        val first = turns.first().from; val end = turns.last().until
        turns.clear(); now = null
        if (big.isEmpty()) return false
        seen = big.joinToString(" ") { "%+.1f/%.0f°".format(it.way * it.peak, it.angle * 180 / PI) } + " in ${(end - first) / 1_000_000} ms"
        val flicked = big.size == 2 && big[0].way != big[1].way && big[0].peak >= FAST && big[1].peak >= BACK &&
            big[0].angle >= FAR && abs(big[0].angle - big[1].angle) <= 0.6f * big[0].angle &&
            big.all { it.aside <= 0.85f * it.peak } && end - first <= QUICK_NS && first >= restUntil
        restUntil = end + REST_NS
        return flicked
    }

    companion object {
        private const val MOVING = 1.5f; private const val BIG = 3.5f
        private const val FAST = 6.5f; private const val BACK = 4.5f     // rad/s: 370 and 260 degrees a second
        private const val FAR = 0.6f                                     // rad: 35 degrees
        private const val STILL_NS = 180_000_000L; private const val QUICK_NS = 900_000_000L
        private const val REST_NS = 500_000_000L
    }
}

/**
 * How fast something goes round, from a sensor that goes round with it or feels it pass: the acceleration of
 * a shaker's platform, the field of a stir bar's magnet. The strongest steady frequency of the last
 * [seconds], by its own timestamps, read between the bins.
 */
class Turning(private val lowHz: Double, private val highHz: Double, private val weakest: Double, private val seconds: Double = 8.0) {
    class Reading(val rpm: Double, val strength: Double, val steady: Boolean)

    private val at = ArrayDeque<Long>()
    private val axes = List(3) { ArrayDeque<Float>() }

    @Synchronized fun feed(ns: Long, x: Float, y: Float, z: Float) {
        if (at.isNotEmpty() && ns <= at.last()) return
        at.addLast(ns); axes[0].addLast(x); axes[1].addLast(y); axes[2].addLast(z)
        while (ns - at.first() > seconds * 1e9) { at.removeFirst(); axes.forEach { it.removeFirst() } }
    }

    /** Null until there are a few seconds of it, or when nothing goes round. */
    fun read(): Reading? {
        val t: DoubleArray; val s: List<DoubleArray>
        synchronized(this) {
            if (at.size < 60 || at.last() - at.first() < 0.45 * seconds * 1e9) return null
            val end = at.last()
            t = DoubleArray(at.size) { (at[it] - end) / 1e9 }
            s = axes.map { a -> DoubleArray(a.size) { a[it].toDouble() } }
        }
        val span = -t[0]
        val fastest = minOf(highHz, 0.48 * (t.size - 1) / span)   // nothing above half the rate it really came at
        val hann = DoubleArray(t.size) { 0.5 - 0.5 * cos(2 * PI * (t[it] + span) / span) }
        val sum = hann.sum()
        for (a in s) {   // its slow drift and its middle (gravity, the Earth's field) out
            val mean = a.indices.sumOf { a[it] * hann[it] } / sum
            for (i in a.indices) a[i] = (a[i] - mean) * hann[i]
        }
        val bin = 0.5 / span
        val count = ((fastest - lowHz) / bin).toInt()
        if (count < 8) return null
        val power = DoubleArray(count) { k ->
            val w = 2 * PI * (lowHz + k * bin)
            s.sumOf { a ->
                var re = 0.0; var im = 0.0
                for (i in a.indices) { re += a[i] * cos(w * t[i]); im += a[i] * sin(w * t[i]) }
                re * re + im * im
            }
        }
        val k = power.indices.maxByOrNull { power[it] }!!
        val strength = 2 * sqrt(power[k]) / sum
        if (k == 0 || k == count - 1 || strength < weakest) return null
        val (a, b, c) = listOf(ln(power[k - 1] + 1e-30), ln(power[k] + 1e-30), ln(power[k + 1] + 1e-30))
        val between = if (a - 2 * b + c == 0.0) 0.0 else (0.5 * (a - c) / (a - 2 * b + c)).coerceIn(-0.5, 0.5)
        val peak = (max(0, k - 4)..minOf(count - 1, k + 4)).sumOf { power[it] }
        // Full window, and what it feels is this one turning rather than hands, steps or a bump.
        return Reading(60 * (lowHz + (k + between) * bin), strength, span >= 0.9 * seconds && peak >= 0.7 * power.sum())
    }
}
