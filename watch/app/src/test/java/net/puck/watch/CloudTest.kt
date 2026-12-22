package net.puck.watch

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class CloudTest {
    private fun scenes() = Shape.values().map { Scene(it, 0x5EF2D6, 0xFFFFFF, fill = 0.6f, pace = 90f, ring = if (it == Shape.Ring) 0.4f else -1f, parts = if (it == Shape.Ring) 9 else 0) } +
        Scene(Shape.Phage, 0x5EF2D6, 0xFFB547, ring = 0.7f)

    @Test fun `every shape stays on the screen and is drawn with real numbers, from silence to shouting`() {
        val cloud = Cloud()
        for (s in scenes()) for (level in listOf(0f, 1f)) repeat(60) {
            cloud.step(1 / 30f, s, level)
            if (it % 10 == 0) cloud.kick(2f)
            for (i in 0 until cloud.count) for (k in 0 until Cloud.FLOATS) {
                val v = cloud.dots[i * Cloud.FLOATS + k]
                assertTrue("$s dot $i/$k = $v", v.isFinite() && v > -3f && v < 3f)
            }
        }
    }

    @Test fun `it settles in the new shape within a second, inside the round screen`() {
        val cloud = Cloud()
        for (s in scenes()) {
            repeat(45) { cloud.step(1 / 30f, s, 0f) }
            val out = (0 until cloud.count).count { val x = cloud.dots[it * Cloud.FLOATS]; val y = cloud.dots[it * Cloud.FLOATS + 1]; x * x + y * y > 1f }
            assertTrue("$s: $out outside", out <= cloud.count / 100)
        }
    }

    @Test fun `a fix on the screen - the dots leave the middle to its words, from the phage they were`() {
        val cloud = Cloud()
        repeat(60) { cloud.step(1 / 30f, Scene(Shape.Phage, 0x5EF2D6, 0xFFFFFF), 0f) }
        repeat(45) { cloud.step(1 / 30f, Looks.FIX, 0f) }   // within the second and a half the face is up
        // (the words stand within 90 dp of the middle of a 240 dp screen: 0.75 of the way to its edge)
        val inWords = (0 until cloud.count).count { val x = cloud.dots[it * Cloud.FLOATS]; val y = cloud.dots[it * Cloud.FLOATS + 1]; x * x + y * y < 0.8f * 0.8f }
        assertTrue("$inWords dots among the words", inWords == 0)
    }

    @Test fun `long pauses between frames don't blow it up`() {
        val cloud = Cloud()
        repeat(50) { cloud.step(5f, scenes()[it % scenes().size], 1f); cloud.kick(3f) }
        assertTrue(cloud.dots.all { it.isFinite() })
    }

    /** To look at: PUCK_CLOUD=folder ./gradlew testDebugUnitTest writes each shape's dots. */
    @Test fun draw() {
        val to = System.getenv("PUCK_CLOUD") ?: return
        val cloud = Cloud()
        for ((k, s) in scenes().withIndex()) for (level in listOf(0f, 0.5f)) {
            repeat(50) { cloud.step(1 / 30f, s, level) }
            File(to, "%02d-%s%s-%s.csv".format(k, s.shape, if (s.ring >= 0 && s.shape != Shape.Ring) "+ring" else "", if (level > 0) "loud" else "calm"))
                .writeText(cloud.dots.toList().chunked(Cloud.FLOATS).joinToString("\n") { it.joinToString(",") })
        }
    }
}
