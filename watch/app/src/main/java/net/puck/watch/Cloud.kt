package net.puck.watch

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.random.Random

/** What the dots can be. */
enum class Shape { Phage, Swirl, Sphere, Helix, Wave, Ring, Hourglass, Heart, Battery, Signal, Flask, Vortex, Sun, Globe, Book, Dust, Dot, Curve }

/**
 * What to show: a shape in two colours. [fill] is how full it is (a battery, sand left, a signal),
 * [pace] is in turns or beats a minute, [ring] puts part of the dots around the edge of the screen, lit up
 * to that share in the colour [edge] (a timer running down; below 0: no ring), in [parts] pieces (a protocol's
 * steps). [under]: smaller and lower, below a big number. [path]: the line a [Shape.Curve] is (a reading's spectrum).
 */
data class Scene(val shape: Shape, val colour: Int, val accent: Int, val fill: Float = 1f, val pace: Float = 0f,
                 val ring: Float = -1f, val parts: Int = 0, val edge: Int = accent,
                 val under: Boolean = false, val path: CurvePath? = null)

/**
 * A line for the dots to lie along, worked out once for each reading (Readings.pathOf): [xy] is the line as points
 * equally far apart along it (x, y, x, y..., in the cloud's own space, -1..1 with y up), so the dots, spread evenly
 * over it, light a steep rise as brightly as a flat stretch; [heights] is the line's height at evenly spaced x from
 * [left] to [right], for the faint dust under it; [marks] are the x of faint dotted lines straight up the height
 * [bottom]..[top] of it (260 nm and the rest). Compared by identity: the same reading is the same line.
 */
class CurvePath(val xy: FloatArray, val heights: FloatArray, val marks: FloatArray,
                val left: Float, val right: Float, val bottom: Float, val top: Float) {
    val points get() = xy.size / 2
}

/**
 * Puck on the watch: a cloud of dots, each on its own spring to its place in the shape of the moment, so
 * one shape flows into the next from wherever the dots are, and a push ([kick]) settles by itself.
 * Voices move it. Plain arithmetic, nothing of Android, so it can be drawn and tested anywhere
 * (CloudTest); CloudView puts [dots] on the screen.
 */
class Cloud(private val n: Int = 1100, seed: Int = 7) {
    /** For each dot: x, y (-1..1, y up), size (a share of the screen's width), red, green, blue. */
    val dots = FloatArray(n * FLOATS)
    val count get() = n

    private val u = FloatArray(n); private val v = FloatArray(n); private val w = FloatArray(n)   // each dot's own dice
    private val p = FloatArray(n * 3); private val vel = FloatArray(n * 3)
    private val tint = FloatArray(n); private val light = FloatArray(n)
    private var t = 0f
    private var loud = 0f
    private var yaw = 0f; private var pitch = 0.2f
    private var size = 1f; private var down = 0f
    private var turn = 0f                       // the flask's or the vortex's own turning
    private val base = FloatArray(3); private val accent = FloatArray(3); private val edge = FloatArray(3)
    private val dice = Random(seed)
    private var begun = false

    // place() writes here: where the dot belongs, how far towards the accent colour, how bright.
    private var px = 0f; private var py = 0f; private var pz = 0f; private var pTint = 0f; private var pLight = 1f

    init {
        for (i in 0 until n) { u[i] = dice.nextFloat(); v[i] = dice.nextFloat(); w[i] = dice.nextFloat() }
    }

    /**
     * Every dot in its place in [scene] at once, drawn [scale] times as big, growing back to full size by itself
     * from there: Puck as the tile showed it (TileFace.SCALE), coming alive.
     */
    fun wake(scene: Scene, scale: Float = 1f) {
        step(0f, scene, 0f)
        size = scale
    }

    /** Puck's eyes shut, whatever the time: the tile's picture of it blinking (Portrait). */
    var eyesShut = false

    /** A push outward: a tap was felt, the next step came up. */
    fun kick(strength: Float = 1f) {
        for (i in 0 until n) {
            val x = p[i * 3]; val y = p[i * 3 + 1]
            val r = max(0.15f, sqrt(x * x + y * y))
            val s = strength * (0.6f + 1.4f * w[i])
            vel[i * 3] += x / r * s + (u[i] - 0.5f) * s
            vel[i * 3 + 1] += y / r * s + (v[i] - 0.5f) * s
            vel[i * 3 + 2] += (w[i] - 0.5f) * 2 * s
        }
    }

    /** [dt] seconds on, towards [scene], with a voice of [level] (0..1). */
    fun step(dt: Float, scene: Scene, level: Float) {
        val d = dt.coerceIn(0f, 0.05f)
        t += d
        val heard = sqrt(level.coerceIn(0f, 1f))
        loud += (heard - loud) * min(1f, d * if (heard > loud) 22f else 7f)
        for (c in 0..2) {
            val shift = shift(d)
            base[c] += (channel(scene.colour, c) - base[c]) * shift
            accent[c] += (channel(scene.accent, c) - accent[c]) * shift
            edge[c] += (channel(scene.edge, c) - edge[c]) * shift
        }
        // Some shapes turn, the ones with a front only look around.
        val spin = when (scene.shape) { Shape.Sphere -> 0.5f; Shape.Helix -> 1.7f; Shape.Hourglass -> 0.6f; Shape.Sun -> 0.3f; Shape.Globe -> 0.9f; else -> 0f }
        if (spin != 0f) yaw += spin * d else {
            val look = when (scene.shape) { Shape.Phage -> 0.38f * sin(t * 0.6f); Shape.Heart -> 0.35f * sin(t * 0.8f); Shape.Book -> 0.22f * sin(t * 0.7f); else -> 0f }
            yaw += wrap(look - yaw) * min(1f, d * 4f)
        }
        val tilt = when (scene.shape) { Shape.Swirl -> 1.0f; Shape.Vortex -> 0.45f; Shape.Globe -> 0.35f; Shape.Book -> 0.5f; Shape.Phage, Shape.Sphere -> 0.2f; Shape.Hourglass, Shape.Flask -> 0.15f; else -> 0f }
        pitch += (tilt - pitch) * min(1f, d * 3f)
        size += ((if (scene.under) 0.78f else 1f) - size) * shift(d)
        down += ((if (scene.under) 0.17f else 0f) - down) * shift(d)
        turn = wrap(turn + 2 * PI.toFloat() * min(scene.pace / 60f, MOST_TURNS) * d)
        for (i in 0 until n) {
            place(i, scene)
            val j = i * 3
            if (!begun) { p[j] = px; p[j + 1] = py; p[j + 2] = pz; tint[i] = pTint; light[i] = pLight }
            val k = 45f + 90f * w[i]
            val c = 1.7f * sqrt(k)   // a touch under critical: they overshoot a little, and settle
            vel[j] += (k * (px - p[j]) - c * vel[j]) * d
            vel[j + 1] += (k * (py - p[j + 1]) - c * vel[j + 1]) * d
            vel[j + 2] += (k * (pz - p[j + 2]) - c * vel[j + 2]) * d
            p[j] += vel[j] * d; p[j + 1] += vel[j + 1] * d; p[j + 2] += vel[j + 2] * d
            tint[i] += (pTint - tint[i]) * min(1f, d * 8f)
            light[i] += (pLight - light[i]) * min(1f, d * 8f)
        }
        begun = true
        show(scene)
    }

    private fun shift(d: Float) = if (begun) min(1f, d * 5f) else 1f

    private fun onRing(i: Int, s: Scene) = s.shape == Shape.Ring || (s.ring >= 0f && i % 5 == 0)

    private fun show(scene: Scene) {
        val cy = cos(yaw); val sy = sin(yaw); val cp = cos(pitch); val sp = sin(pitch)
        val beat = if (scene.shape == Shape.Heart && scene.pace > 0) exp(-5f * frac(t * scene.pace / 60f)) * 0.14f else 0f
        val swing = if (scene.shape == Shape.Flask && scene.pace > 0) 0.09f else 0f
        for (i in 0 until n) {
            var x = p[i * 3]; var y = p[i * 3 + 1]; var z = p[i * 3 + 2]
            if (!onRing(i, scene)) {   // the ring stays flat on the edge, whatever the rest does
                val grown = 1f + beat
                x *= grown; y *= grown; z *= grown
                val x1 = x * cy + z * sy; val z1 = z * cy - x * sy
                val y1 = y * cp - z1 * sp; val z2 = z1 * cp + y * sp
                val near = 1f / (1f - 0.35f * z2.coerceIn(-1.5f, 1.5f))
                x = (x1 * near + swing * cos(turn)) * size; y = (y1 * near + swing * 0.35f * sin(turn)) * size - down; z = z2
            }
            val depth = (0.62f + 0.55f * z).coerceIn(0.22f, 1.15f)
            val bright = light[i] * depth * (0.8f + 0.2f * sin(t * (1.5f + 3f * u[i]) + 20f * v[i]))   // they twinkle
            val o = i * FLOATS
            dots[o] = x; dots[o + 1] = y
            dots[o + 2] = (0.013f + 0.012f * w[i]) * (0.65f + 0.55f * depth) * (1f + 0.35f * loud)
            val other = if (onRing(i, scene)) edge else accent
            for (c in 0..2) dots[o + 3 + c] = ((base[c] + (other[c] - base[c]) * tint[i]) * bright).coerceIn(0f, 1f)
        }
    }

    /** Where dot [i] belongs, into px, py, pz. The middle 60 percent of the screen: words go above and below. */
    private fun place(i: Int, s: Scene) {
        pTint = 0f; pLight = 1f
        if (onRing(i, s)) return ring(i, s)
        val a = u[i]; val b = v[i]; val c = w[i]
        val f = (i + 0.5f) / n           // which part of the shape: the same dots always make the same part
        val full = 2 * PI.toFloat()
        when (s.shape) {
            Shape.Phage -> phage(f, a, b, c)
            Shape.Ring -> Unit
            Shape.Swirl -> {
                val r = 0.1f + 0.55f * sqrt(a)
                val arm = floor(b * 3f) / 3f * full + (c - 0.5f) * 0.7f + 3.2f * r - t * 1.6f / (0.35f + r)
                at(r * cos(arm), (a * 7 % 1f - 0.5f) * 0.07f, r * sin(arm)); pTint = 1 - r / 0.65f
            }
            Shape.Sphere -> {
                val y = 1 - 2 * f; val r = sqrt(max(0f, 1 - y * y)); val th = i * 2.399963f
                val x = r * cos(th); val z = r * sin(th)
                // ripples that run over it with the voice, and a slow swell without one
                val wave = sin(7f * x + 5f * t) * sin(6f * y - 6f * t) + 0.6f * sin(9f * z + 7f * t)
                val size = 0.43f * (1 + 0.025f * sin(t * 1.7f) + loud * (0.22f + 0.26f * wave))
                at(x * size, y * size, z * size); pTint = (loud * (0.5f + 0.5f * wave)).coerceIn(0f, 1f)
            }
            Shape.Helix -> {
                val y = (f * 2 - 1) * 0.6f
                val th = y * 8f
                if (i % 4 == 0) {   // the rungs, a base pair every so often
                    val rung = (floor((y + 0.6f) / 0.075f) + 0.5f) * 0.075f - 0.6f
                    val q = (a * 2 - 1) * 0.26f
                    at(q * cos(rung * 8f), rung, q * sin(rung * 8f)); pTint = if (q > 0) 1f else 0f; pLight = 0.55f
                } else {
                    val strand = if (i % 2 == 0) 0f else PI.toFloat()
                    at(0.28f * cos(th + strand) + (a - .5f) * .035f, y, 0.28f * sin(th + strand) + (b - .5f) * .035f)
                    pTint = if (i % 2 == 0) 0f else 1f
                }
            }
            Shape.Wave -> {
                val x = (a * 2 - 1) * 0.78f
                val line = floor(b * 5f) - 2f
                val bow = (1 - (x / 0.8f).pow(2)).coerceAtLeast(0f)
                val h = (0.035f + 0.5f * loud) * bow
                at(x, h * sin(x * (6f + line) + t * (5f + line)) + line * 0.022f * bow + (c - 0.5f) * 0.02f, line * 0.08f)
                pTint = (abs(py) * 3.5f).coerceIn(0f, 1f)
            }
            Shape.Hourglass -> {
                val left = s.fill.coerceIn(0f, 1f)
                val th = b * full
                when {
                    i % 10 < 3 -> {   // the glass
                        val y = (a * 2 - 1) * 0.5f; val r = 0.04f + 0.3f * (abs(y) / 0.5f).pow(1.4f)
                        at(r * cos(th), y, r * sin(th)); pLight = 0.45f
                    }
                    i % 10 == 3 -> at((a - .5f) * .02f, 0.05f - 0.5f * frac(b + t * 0.9f), (c - .5f) * .02f).also { pTint = 1f; pLight = if (left > 0.01f) 1f else 0f }
                    c < left -> { val y = 0.03f + 0.42f * left * sqrt(a); val r = (0.03f + 0.28f * (y / 0.5f).pow(1.4f)) * sqrt(frac(a * 13)); at(r * cos(th), y, r * sin(th)); pTint = 1f }
                    else -> { val h = 0.34f * (1 - left) * a * a; val r = (0.27f * (1 - a * 0.85f)) * sqrt(frac(a * 13)); at(r * cos(th), -0.48f + h, r * sin(th)); pTint = 1f }
                }
            }
            Shape.Heart -> {
                val th = a * full; val inside = if (i % 3 == 0) sqrt(b) else 0.94f + 0.06f * b
                val k = 0.031f * inside
                at(16 * sin(th).pow(3) * k, (13 * cos(th) - 5 * cos(2 * th) - 2 * cos(3 * th) - cos(4 * th) + 2.5f) * k,
                    (c - 0.5f) * 0.4f * (1 - inside * inside * 0.8f)); pTint = 1 - inside
            }
            Shape.Battery -> {
                if (i % 5 < 2) outline(a, 0.27f, 0.46f).also { pLight = 0.7f; if (i % 25 == 0) at((b - .5f) * .2f, 0.52f, 0f) } else {
                    val y = -0.41f + 0.82f * a
                    at((b * 2 - 1) * 0.215f, if (a < s.fill) y else -0.41f + 0.82f * s.fill * c, (c - .5f) * 0.14f); pTint = 1f
                }
            }
            Shape.Signal -> {
                val bar = i % 8
                if (bar == 0) { val r = 0.06f * sqrt(a); at(r * cos(b * full), -0.38f + r * sin(b * full), 0f) } else {
                    val arc = if (bar < 2) 1 else if (bar < 5) 2 else 3
                    val th = PI.toFloat() * (0.25f + 0.5f * a); val r = arc * 0.235f + (b - .5f) * 0.06f
                    at(r * cos(th), -0.38f + r * sin(th), (c - .5f) * .05f)
                    pLight = if (s.fill * 3.2f >= arc - 0.5f) 1f else 0.16f
                }
            }
            Shape.Flask -> {
                val th = b * full
                when {
                    f < 0.5f -> {   // an Erlenmeyer: the cone, the neck, the lip
                        val y = -0.42f + 0.86f * a; val r = if (y > 0.18f) 0.11f + (if (y > 0.4f) 0.03f else 0f) else 0.11f + 0.29f * (0.18f - y) / 0.6f
                        at(r * cos(th), y, r * sin(th)); pLight = 0.5f
                    }
                    else -> {       // what's in it leans outward as it goes round
                        val r = 0.33f * sqrt(a); val x = r * cos(th); val z = r * sin(th)
                        val lean = if (s.pace > 0) min(0.5f, s.pace / 400f) else 0f
                        val top = -0.2f + lean * (x * cos(turn) + z * sin(turn)) + 0.008f * sin(9 * x + 4 * t)
                        at(x * 0.95f, if (c < 0.55f) top else -0.41f + (top + 0.41f) * b, z * 0.95f); pTint = if (c < 0.55f) 1f else 0.6f
                    }
                }
            }
            Shape.Vortex -> {
                val r = 0.06f + 0.42f * sqrt(a); val th = b * full + turn * (1.1f - r)
                val deep = if (s.pace > 0) min(1f, s.pace / 600f) else 0.1f
                at(r * cos(th), 0.22f - 0.6f * deep * exp(-6f * r) + 0.02f * c, r * sin(th)); pTint = 1 - r / 0.48f
                if (i % 5 == 1) { at(0.46f * cos(b * full), 0.36f - 0.82f * a, 0.46f * sin(b * full)); pTint = 0f; pLight = 0.3f }   // the beaker
                if (i % 12 == 0) at((a * 2 - 1) * 0.17f * cos(turn), -0.44f, (a * 2 - 1) * 0.17f * sin(turn)).also { pTint = 1f }   // the bar
            }
            Shape.Sun -> {
                if (f < 0.55f) { val y = 1 - 2 * f / 0.55f; val r = sqrt(max(0f, 1 - y * y)); val th = i * 2.399963f; at(0.23f * r * cos(th), 0.23f * y, 0.23f * r * sin(th)); pTint = 0.5f } else {
                    val ray = (i % 12) / 12f * full; val r = 0.3f + (0.06f + 0.3f * s.fill) * a * (1 + 0.15f * sin(t * 3 + i % 12))
                    at(r * cos(ray), r * sin(ray), (b - .5f) * .04f); pLight = 1 - 0.6f * a; pTint = a
                }
            }
            Shape.Globe -> {   // its lines only, or it would be the listening ball: seven meridians, five parallels, and something going round it
                val r = 0.43f
                when {
                    i % 12 == 0 -> { val th = t * 2.4f - 0.9f * a; at(0.56f * cos(th), 0.2f * sin(th), 0.56f * sin(th)); pTint = 1f; pLight = 1.2f * (1 - 0.8f * a) }
                    i % 12 < 8 -> { val lon = floor(b * 7f) / 7f * full; val lat = (a - 0.5f) * PI.toFloat(); at(r * cos(lat) * cos(lon), r * sin(lat), r * cos(lat) * sin(lon)) }
                    else -> { val lat = (floor(b * 5f) - 2f) * 0.5f; at(r * cos(lat) * cos(a * full), r * sin(lat), r * cos(lat) * sin(a * full)); pLight = 0.8f }
                }
            }
            Shape.Book -> {    // lying open, lines of writing on both pages, and a leaf being turned
                val wide = 0.5f; val half = 0.33f
                fun page(x: Float) = (0.1f + 0.16f * loud) * sin(PI.toFloat() * (x / wide).pow(0.7f))   // how a page bellies up from the spine, more with a voice
                val side = if (i % 2 == 0) 1f else -1f
                when {
                    i % 7 == 0 -> { val k = frac(t * 0.45f); val th = PI.toFloat() * k; val x = wide * a; at(x * cos(th), page(x) * (1 - 2 * k) + x * sin(th) * 0.9f, (b * 2 - 1) * half); pTint = 1f }
                    i % 7 < 3 -> {   // the edge
                        val q = a * (2 * wide + 2 * half); val x = if (q < wide) q else if (q < wide + 2 * half) wide else q - wide - 2 * half
                        val z = if (q < wide) -half else if (q < wide + 2 * half) q - wide - half else half
                        at(side * x, page(x), z)
                    }
                    else -> { val row = floor(b * 6f); val x = 0.07f + a * (if (row == 5f) 0.2f else 0.36f); at(side * x, page(x), -0.25f + row * 0.1f); pTint = 0.75f; pLight = 0.8f }
                }
            }
            Shape.Dust -> { val q = a * 2 - 1; at(q * 0.5f + 0.02f * sin(t + 9 * b), -0.42f + 0.24f * b * (1 - q * q) + 0.04f * sin(0.7f * t + 7 * c) * c, (c - .5f) * .5f); pLight = 0.6f }
            Shape.Dot -> { val r = 0.05f * sqrt(a); at(r * cos(b * full), r * sin(b * full), (c - .5f) * .06f); pLight = 0.4f }
            Shape.Curve -> curve(i, s.path, a, b, c)
        }
    }

    /**
     * A reading's curve, flat to the screen, where the words leave room for it (Readings.LEFT..TOP): half the dots
     * along the line, a string of beads, brighter and whiter the higher they are, so its peak reads at a glance; every
     * ninth on a faint dotted line up at one of its marks; the rest a faint dust under the line, thickest near it, so
     * the peak glows from below. Every dot alone, as in Puck's own cloud: all of them on the line, their glows added up
     * to a white tube. With no line, a little heap in the middle.
     */
    private fun curve(i: Int, path: CurvePath?, a: Float, b: Float, c: Float) {
        if (path == null || path.points < 2 || path.heights.size < 2) {
            val r = 0.05f * sqrt(a); at(r * cos(b * 6.2832f), r * sin(b * 6.2832f), 0f); pLight = 0.4f; return
        }
        val span = (path.top - path.bottom).coerceAtLeast(0.01f)
        if (path.marks.isNotEmpty() && i % 9 == 0) {
            val x = path.marks[(b * path.marks.size).toInt().coerceAtMost(path.marks.size - 1)]
            at(x + (c - .5f) * 0.006f, path.bottom - 0.02f + (span + 0.04f) * (floor(a * 14f) / 13f), 0f)
            pLight = 0.25f
            return
        }
        if (i % 20 < 10) {   // the line
            val q = a * (path.points - 1)
            val k = floor(q).toInt().coerceIn(0, path.points - 2)
            val f = q - k
            val xy = path.xy
            val x = xy[2 * k] + (xy[2 * k + 2] - xy[2 * k]) * f
            val y = xy[2 * k + 1] + (xy[2 * k + 3] - xy[2 * k + 1]) * f
            at(x + (b - .5f) * 0.007f, y + (c - .5f) * 0.011f, 0f)
            val high = ((y - path.bottom) / span).coerceIn(0f, 1f)
            pTint = high * high
            pLight = 0.75f * (0.75f + 0.6f * high)
            return
        }
        // the dust: evenly across, anywhere from the foot up to the line, brighter towards it
        val h = path.heights
        val q = a * (h.size - 1)
        val k = floor(q).toInt().coerceIn(0, h.size - 2)
        val line = h[k] + (h[k + 1] - h[k]) * (q - k)
        at(path.left + (path.right - path.left) * a, path.bottom + (line - path.bottom) * b.pow(0.6f), 0f)
        val high = ((line - path.bottom) / span).coerceIn(0f, 1f)
        pTint = high * high * 0.5f
        pLight = 0.35f * (0.4f + 0.6f * b * b)
    }

    private fun at(x: Float, y: Float, z: Float) { px = x; py = y; pz = z }

    // The edge of the screen, clockwise from the top. With a voice it bends inward.
    private fun ring(i: Int, s: Scene) {
        var f = frac((i + 0.5f) / n * if (s.shape == Shape.Ring) 1f else 5f)
        if (s.parts in 2..60) {   // a piece for each step, with a gap between
            val piece = floor(f * s.parts); f = (piece + 0.5f + (frac(f * s.parts) - 0.5f) * 0.72f) / s.parts
        }
        val th = PI.toFloat() * (0.5f - 2 * f)
        val thick = if (s.shape == Shape.Ring) 0.035f else 0.012f
        val r = 0.945f - thick * u[i] - 0.13f * loud * (0.5f + 0.5f * sin(11 * th + 8 * t)) * v[i]
        at(r * cos(th), r * sin(th), 0.3f)
        val lit = f <= max(s.ring, 0f)
        pTint = if (lit) 1f else 0f
        pLight = if (lit) 0.95f else 0.2f
    }

    // Half a rounded box's edge: a point [a] of the way round it.
    private fun outline(a: Float, hw: Float, hh: Float) {
        val q = a * 4 * (hw + hh)
        when {
            q < 2 * hw -> at(q - hw, hh, 0f)
            q < 2 * hw + 2 * hh -> at(hw, hh - (q - 2 * hw), 0f)
            q < 4 * hw + 2 * hh -> at(hw - (q - 2 * hw - 2 * hh), -hh, 0f)
            else -> at(-hw, -hh + (q - 4 * hw - 2 * hh), 0f)
        }
    }

    /** Puck himself: a T4 phage with a face. The head is an icosahedron standing on a corner. */
    private fun phage(f: Float, a: Float, b: Float, c: Float) {
        val full = 2 * PI.toFloat()
        val breath = 1 + 0.02f * sin(t * 1.9f)
        when {
            f < 0.11f -> {   // the eyes: on the front, blinking every few seconds
                val side = if (c < 0.5f) -1 else 1
                val blink = if (eyesShut || frac(t / 4.3f) > 0.965f) 0.12f else 1f
                val r = 0.05f * sqrt(a)
                at(side * 0.1f + r * cos(b * full), 0.26f + r * 1.35f * blink * sin(b * full), 0.21f); pTint = 1f; pLight = 1.3f
            }
            f < 0.50f -> {
                val e = EDGES[((f - 0.11f) / 0.39f * EDGES.size).toInt().coerceAtMost(EDGES.size - 1)]
                val from = CORNERS[e.first]; val to = CORNERS[e.second]
                fun mix(k: Int) = from[k] + (to[k] - from[k]) * a
                at(mix(0) * 0.31f * breath + (b - .5f) * .016f, 0.27f + mix(1) * 0.37f * breath + (c - .5f) * .016f, mix(2) * 0.31f * breath)
            }
            f < 0.55f -> { at(0.105f * cos(a * full), -0.125f + (b - .5f) * .015f, 0.105f * sin(a * full)); pTint = 0.5f }
            f < 0.73f -> { val ring = floor(b * 9f) / 8f; at(0.055f * cos(a * full), -0.14f - 0.27f * ring, 0.055f * sin(a * full)); pLight = 0.85f }
            f < 0.78f -> { val r = 0.125f; at(r * cos(a * full), -0.42f, r * sin(a * full)); pTint = 0.5f }
            else -> {   // six legs, bent at the knee, one lifting now and then
                val leg = floor(c * 6f); val th = (leg + 0.5f) / 6f * full
                val lift = 0.05f * max(0f, sin(t * 1.3f + leg * 2.1f)).pow(4)
                val (r, y) = if (a < 0.45f) { val k = a / 0.45f; 0.11f + 0.25f * k to -0.42f + 0.2f * k } else { val k = (a - 0.45f) / 0.55f; 0.36f + 0.13f * k to -0.22f - 0.37f * k }
                at(r * cos(th) + (b - .5f) * .012f, y + lift * a, r * sin(th)); pLight = 0.85f
            }
        }
    }

    companion object {
        const val FLOATS = 6
        private const val MOST_TURNS = 4f   // a second: faster than this the eye sees it run backwards
        private fun channel(rgb: Int, c: Int) = ((rgb shr (16 - 8 * c)) and 0xFF) / 255f
        private fun frac(x: Float) = x - floor(x)
        private fun wrap(x: Float): Float { val f = (2 * PI).toFloat(); var r = x % f; if (r > PI) r -= f; if (r < -PI) r += f; return r }

        private val CORNERS: List<FloatArray> = buildList {
            add(floatArrayOf(0f, 1f, 0f))
            for (k in 0 until 5) { val th = k * 2 * PI / 5 + PI / 2; add(floatArrayOf((0.894 * cos(th)).toFloat(), 0.447f, (0.894 * sin(th)).toFloat())) }
            for (k in 0 until 5) { val th = (k + 0.5) * 2 * PI / 5 + PI / 2; add(floatArrayOf((0.894 * cos(th)).toFloat(), -0.447f, (0.894 * sin(th)).toFloat())) }
            add(floatArrayOf(0f, -1f, 0f))
        }
        private val EDGES: List<Pair<Int, Int>> = buildList {
            for (i in CORNERS.indices) for (j in i + 1 until CORNERS.size) {
                val d = (0..2).sumOf { ((CORNERS[i][it] - CORNERS[j][it]) * (CORNERS[i][it] - CORNERS[j][it])).toDouble() }
                if (d < 1.3) add(i to j)   // neighbours are 1.05 apart, the next nearest 1.7
            }
        }
    }
}
