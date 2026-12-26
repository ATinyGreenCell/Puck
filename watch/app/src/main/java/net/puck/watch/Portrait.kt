package net.puck.watch

import java.io.ByteArrayOutputStream
import java.util.zip.CRC32
import java.util.zip.Deflater
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * Puck sitting still for its picture: the app's own cloud (Cloud), at rest and looking straight out, each dot
 * a bright core in a soft glow that adds up where dots meet, as CloudView's shader draws them. For the tile,
 * where none of Puck's code runs while it is on the screen. Plain arithmetic and java.util.zip, so the picture
 * made on this machine (PortraitTest) is the one the watch makes.
 */
object Portrait {
    /** Puck when nothing is going on: what the app shows then (Looks.scene). */
    fun resting(): Scene = Looks.scene(PuckClient.Phase.Idle, null, null, null, -1f, false, 0L)

    /**
     * The whole round screen, [size] pixels square, RGB. [scale] shrinks Puck about the middle of the screen
     * (1: as big as in the app), [lift] raises it, in screen halves. [red]: blackout mode (Device.RED_ONLY).
     */
    fun pixels(size: Int, scale: Float = 1f, lift: Float = 0f, red: Boolean = false, shut: Boolean = false): IntArray {
        // Its first frame: every dot in its place, looking straight out (Cloud.step from nothing). [shut]: the same
        // moment with the eyes shut, and nothing else different, to blink with.
        val cloud = Cloud().apply { eyesShut = shut; step(0f, resting(), 0f) }
        val glow = Glow(size, red)
        val half = size / 2f
        for (i in 0 until cloud.count) {
            val o = i * Cloud.FLOATS
            val cx = (cloud.dots[o] * scale + 1f) * half
            val cy = (1f - cloud.dots[o + 1] * scale - lift) * half
            // gl_PointSize is that share of the width, edge to edge. Not made smaller with the rest: smaller, the
            // dots of a smaller Puck were too faint to make it out.
            glow.dot(cx, cy, cloud.dots[o + 2] * half, cloud.dots[o + 3], cloud.dots[o + 4], cloud.dots[o + 5])
        }
        return glow.pixels()
    }

    /** A black square of [size] pixels that dots of light are added to. [red]: blackout mode (Device.RED_ONLY). */
    class Glow(private val size: Int, private val red: Boolean) {
        private val light = FloatArray(size * size * 3)

        /** One at [cx], [cy], [r] pixels out to where nothing is left of it, in the colour [red0], [green], [blue] (0..1). */
        fun dot(cx: Float, cy: Float, r: Float, red0: Float, green: Float, blue: Float) {
            if (r < 0.3f) return
            var cr = red0; var cg = green; var cb = blue
            if (red) { cr = Device.RED_ONLY[0] * cr + Device.RED_ONLY[1] * cg + Device.RED_ONLY[2] * cb; cg = 0f; cb = 0f }
            for (y in max(0, (cy - r).toInt())..min(size - 1, (cy + r).toInt())) {
                for (x in max(0, (cx - r).toInt())..min(size - 1, (cx + r).toInt())) {
                    val dx = x + 0.5f - cx; val dy = y + 0.5f - cy
                    val d = sqrt(dx * dx + dy * dy) / r
                    if (d >= 1f) continue
                    val a = 1f - d
                    val k = a * a * 0.75f + core(d) * 0.5f   // CloudView.FRAGMENT, line for line
                    val p = (y * size + x) * 3
                    light[p] += cr * k; light[p + 1] += cg * k; light[p + 2] += cb * k
                }
            }
        }

        fun pixels() = IntArray(size * size) { val p = it * 3; (byte(light[p]) shl 16) or (byte(light[p + 1]) shl 8) or byte(light[p + 2]) }

        /** The light alone, to lie over something else: ARGB, as see-through as it is dark. */
        fun over() = IntArray(size * size) {
            val p = it * 3
            val a = max(light[p], max(light[p + 1], light[p + 2])).coerceIn(0f, 1f)
            if (a < 1 / 255f) 0 else (byte(a) shl 24) or (byte(light[p] / a) shl 16) or (byte(light[p + 1] / a) shl 8) or byte(light[p + 2] / a)
        }
    }

    fun png(size: Int, scale: Float = 1f, lift: Float = 0f, red: Boolean = false, shut: Boolean = false): ByteArray =
        encode(pixels(size, scale, lift, red, shut), size)

    // GLSL's smoothstep(0.55, 0.2, d): all of it inside a fifth of the way out, none past a little over half.
    private fun core(d: Float): Float { val t = ((d - 0.55f) / (0.2f - 0.55f)).coerceIn(0f, 1f); return t * t * (3 - 2 * t) }
    private fun byte(v: Float) = (v.coerceIn(0f, 1f) * 255f + 0.5f).toInt()

    /** A PNG of [rgb], [size] pixels square, eight bits a colour; with [alpha], also how see-through each one is (ARGB). */
    fun encode(rgb: IntArray, size: Int, alpha: Boolean = false): ByteArray {
        val raw = ByteArray(size * (1 + size * if (alpha) 4 else 3))
        var q = 0
        for (y in 0 until size) {
            raw[q++] = 1   // each byte as the difference from the one to its left: a glow is mostly small steps
            var pr = 0; var pg = 0; var pb = 0; var pa = 0
            for (x in 0 until size) {
                val c = rgb[y * size + x]; val r = c shr 16 and 0xFF; val g = c shr 8 and 0xFF; val b = c and 0xFF
                raw[q++] = (r - pr).toByte(); raw[q++] = (g - pg).toByte(); raw[q++] = (b - pb).toByte()
                pr = r; pg = g; pb = b
                if (alpha) { val a = c ushr 24; raw[q++] = (a - pa).toByte(); pa = a }
            }
        }
        val packed = ByteArrayOutputStream()
        val deflater = Deflater(Deflater.BEST_COMPRESSION)
        try {
            deflater.setInput(raw); deflater.finish()
            val buf = ByteArray(1 shl 16)
            while (!deflater.finished()) packed.write(buf, 0, deflater.deflate(buf))
        } finally { deflater.end() }
        val out = ByteArrayOutputStream()
        out.write(byteArrayOf(0x89.toByte(), 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A))
        val header = ByteArrayOutputStream().apply { int(size); int(size); write(byteArrayOf(8, if (alpha) 6 else 2, 0, 0, 0)) }   // 8 bits, RGB or RGBA
        out.chunk("IHDR", header.toByteArray())
        out.chunk("IDAT", packed.toByteArray())
        out.chunk("IEND", ByteArray(0))
        return out.toByteArray()
    }

    private fun ByteArrayOutputStream.int(v: Int) { write(v ushr 24); write(v ushr 16 and 0xFF); write(v ushr 8 and 0xFF); write(v and 0xFF) }

    private fun ByteArrayOutputStream.chunk(type: String, data: ByteArray) {
        int(data.size)
        val head = type.toByteArray(Charsets.US_ASCII)
        write(head); write(data)
        int(CRC32().apply { update(head); update(data) }.value.toInt())
    }
}
