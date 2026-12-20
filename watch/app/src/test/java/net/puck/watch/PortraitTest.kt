package net.puck.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.util.zip.CRC32
import java.util.zip.Inflater

class PortraitTest {
    /** The pixels back out of the PNG: its chunks checked, its rows unpacked and unfiltered (Sub, as written). */
    private fun read(png: ByteArray): Pair<Int, IntArray> {
        assertTrue(png.copyOfRange(0, 8).contentEquals(byteArrayOf(0x89.toByte(), 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A)))
        val b = ByteBuffer.wrap(png, 8, png.size - 8)
        var size = 0; val packed = ByteArrayOutputStream(); val types = mutableListOf<String>()
        while (b.hasRemaining()) {
            val n = b.int; val at = b.position()
            val type = String(png, at, 4, Charsets.US_ASCII); types += type
            val data = png.copyOfRange(at + 4, at + 4 + n)
            b.position(at + 4 + n)
            assertEquals("$type's check", CRC32().apply { update(png, at, 4 + n) }.value.toInt(), b.int)
            if (type == "IHDR") { size = ByteBuffer.wrap(data).int; assertEquals(8.toByte(), data[8]); assertEquals(2.toByte(), data[9]) }
            if (type == "IDAT") packed.write(data)
        }
        assertEquals(listOf("IHDR", "IDAT", "IEND"), types)
        val raw = ByteArray(size * (1 + size * 3))
        Inflater().run { setInput(packed.toByteArray()); assertEquals(raw.size, inflate(raw)); assertTrue(finished()); end() }
        val px = IntArray(size * size)
        for (y in 0 until size) {
            val row = y * (1 + size * 3)
            assertEquals(1.toByte(), raw[row])
            var r = 0; var g = 0; var bl = 0
            for (x in 0 until size) {
                val q = row + 1 + x * 3
                r = (r + raw[q]) and 0xFF; g = (g + raw[q + 1]) and 0xFF; bl = (bl + raw[q + 2]) and 0xFF
                px[y * size + x] = (r shl 16) or (g shl 8) or bl
            }
        }
        return size to px
    }

    @Test fun `the PNG holds exactly the pixels drawn`() {
        val (size, px) = read(Portrait.png(160))
        assertEquals(160, size)
        assertTrue(px.contentEquals(Portrait.pixels(160)))
    }

    @Test fun `Puck lit in the middle in its own teal, and the corners black`() {
        val n = 240; val px = Portrait.pixels(n)
        for ((x, y) in listOf(0 to 0, n - 1 to 0, 0 to n - 1, n - 1 to n - 1, n / 2 to 2)) assertEquals("($x, $y)", 0, px[y * n + x])
        val lit = px.count { it != 0 }
        assertTrue("lit: $lit", lit in n * n / 20..n * n / 3)   // dots and glow, not a filled disc nor nothing
        val c = px.maxBy { (it shr 8 and 0xFF) + (it and 0xFF) }
        assertTrue("brightest %06x".format(c), (c shr 8 and 0xFF) > (c shr 16 and 0xFF))
    }

    @Test fun `with the eyes shut nothing else is different`() {
        val n = 240
        val open = Portrait.pixels(n, TileFace.SCALE, TileFace.LIFT); val shut = Portrait.pixels(n, TileFace.SCALE, TileFace.LIFT, shut = true)
        val changed = (0 until n * n).filter { open[it] != shut[it] }
        assertTrue(changed.size > 50)
        val xs = changed.map { it % n }; val ys = changed.map { it / n }
        // The eyes sit just above the middle, a little either side of it: all of the change is there.
        assertTrue("x ${xs.min()}..${xs.max()}", xs.min() > n * 0.35 && xs.max() < n * 0.65)
        assertTrue("y ${ys.min()}..${ys.max()}", ys.min() > n * 0.30 && ys.max() < n * 0.50)
        val lit = { px: IntArray -> changed.sumOf { (px[it] shr 8 and 0xFF) } }
        assertTrue("shut, less of them is lit", lit(shut) < lit(open))
    }

    @Test fun `it is the same picture every time, on this machine and on the watch alike`() {
        assertTrue(Portrait.png(200).contentEquals(Portrait.png(200)))
    }

    @Test fun `blackout mode lights no green and no blue anywhere`() {
        val px = Portrait.pixels(240, red = true)
        assertTrue(px.all { it and 0xFFFF == 0 })
        assertTrue(px.count { it != 0 } > 1000)
    }

    @Test fun `smaller and lower for the tile, and still all on the screen`() {
        val n = 240; val px = Portrait.pixels(n, TileFace.SCALE, TileFace.LIFT)
        val rows = (0 until n).filter { y -> (0 until n).any { x -> px[y * n + x] != 0 } }
        assertTrue("from row ${rows.first()} to ${rows.last()}", rows.first() > 40 && rows.last() < 200)
    }

    @Test fun `small enough to hand to the tile's renderer every time it asks`() {
        val bytes = Portrait.png(480, TileFace.SCALE, TileFace.LIFT).size
        assertTrue("$bytes bytes", bytes < 200_000)
    }

    @Test fun `the tile picker's preview is the picture the tile shows`() {
        // Made by draw() below; a change to how Puck looks (Cloud) has to make it again.
        val kept = File("src/main/res/drawable-nodpi/tile_preview.png").readBytes()
        assertTrue("make it again: PUCK_TILE=src/main/res/drawable-nodpi, then draw()", kept.contentEquals(preview()))
    }
    private fun preview() = Portrait.png(PREVIEW, TileFace.SCALE, TileFace.LIFT)
    private val PREVIEW = 320

    /** To look at: PUCK_TILE=folder ../tools/watch-build :app:testDebugUnitTest --tests '*PortraitTest*' */
    @Test fun draw() {
        val to = System.getenv("PUCK_TILE") ?: return
        File(to, "portrait-app.png").writeBytes(Portrait.png(480))
        File(to, "portrait-tile.png").writeBytes(Portrait.png(480, TileFace.SCALE, TileFace.LIFT))
        File(to, "portrait-tile-red.png").writeBytes(Portrait.png(480, TileFace.SCALE, TileFace.LIFT, red = true))
        File(to, "tile_preview.png").writeBytes(preview())
        File(to, "portrait-tile-shut.png").writeBytes(Portrait.png(480, TileFace.SCALE, TileFace.LIFT, shut = true))
    }
}
