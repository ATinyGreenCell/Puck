package net.puck.watch

import net.puck.watch.Protocol.Moved
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ProtocolTest {
    private fun sent(step: Int, withSteps: Boolean = true, slug: String = "colony") = JSONObject().put("step", step).put("of", 3).put("slug", slug)
        .put("title", "Colony Cracking").put("text", "cue $step").apply {
            if (withSteps) put("steps", JSONArray().apply { for (k in 1..3) put(JSONObject().put("cue", "cue $k").put("seconds", if (k == 2) 180 else 0)) })
        }
    private val open = Protocol.shown(null, sent(1), 1000)!!

    @Test fun `the server opens it, moves it and closes it`() {
        assertEquals(listOf("cue 1", "cue 2", "cue 3"), open.steps.map { it.cue })
        val two = Protocol.shown(open, sent(2, withSteps = false), 2000)!!
        assertEquals("cue 2", two.now.cue); assertEquals(180, two.now.seconds); assertTrue(two.told)
        assertNull(Protocol.shown(two, JSONObject().put("step", 0).put("of", 0), 3000))
    }
    @Test fun `a step moved here is shown at once and told later`() {
        val (two, what) = Protocol.moved(open, 1, 5000)
        assertEquals(Moved.Yes, what); assertEquals(2, two.step); assertEquals(false, two.told); assertEquals(5000, two.moved)
    }
    @Test fun `a wrist never finishes a protocol or goes before its start`() {
        assertEquals(open to Moved.First, Protocol.moved(open, -1, 5000))
        val last = open.copy(step = 3)
        assertEquals(last to Moved.Last, Protocol.moved(last, 1, 5000))
    }
    @Test fun `left for hours, the first flick only says where it is`() {
        val (same, what) = Protocol.moved(open, 1, 1000 + 5 * 3600_000L)
        assertEquals(Moved.Stale, what); assertEquals(1, same.step)
        assertEquals(2, Protocol.moved(same, 1, 1000 + 5 * 3600_000L + 3000).first.step)
    }
    @Test fun `a step that was never sent is never shown as an empty screen`() {
        val one = Protocol.shown(null, sent(1, withSteps = false), 1000)!!
        assertEquals("cue 1", one.now.cue)
        assertEquals(Moved.Unknown, Protocol.moved(one, 1, 2000).second)
    }
    @Test fun `it survives the app being closed`() = assertEquals(open.copy(step = 2, told = false, timerAt = 2), Protocol.read(Protocol.write(open.copy(step = 2, told = false, timerAt = 2))))
    @Test fun `nonsense on disk is no protocol`() { assertNull(Protocol.read("{")); assertNull(Protocol.read("""{"slug":"x","steps":[],"title":"","step":1,"moved":1,"told":true}""")) }
    @Test fun `a long title keeps the step's number`() {
        assertEquals("Colony Cracking step 2", PuckClient.stepLabel("Colony Cracking", 2))
        assertEquals("Stable Transformation of step 12", PuckClient.stepLabel("Stable Transformation of Lettuce Leaf Disks", 12))
    }
    @Test fun `each thing Puck does looks different`() {
        val looks = PuckClient.Phase.values().map { Looks.scene(it, null, null, null, -1f, false, 0) }
        assertEquals(looks.size, looks.map { it.shape }.toSet().size)
        assertEquals(looks.size, looks.map { it.colour }.toSet().size)
        assertEquals(Shape.Dot, Looks.scene(PuckClient.Phase.Idle, null, null, null, -1f, true, 0).shape)
        val ring = Looks.scene(PuckClient.Phase.Idle, null, open.copy(step = 2), null, -1f, false, 0)
        assertEquals(Shape.Ring, ring.shape); assertEquals(3, ring.parts); assertEquals(2 / 3f, ring.ring, 0.001f)
    }
}
