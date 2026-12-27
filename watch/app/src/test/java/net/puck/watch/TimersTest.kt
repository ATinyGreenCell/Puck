package net.puck.watch

import fakes.FakeContext
import fakes.World
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.nio.file.Files

/** What a wearer may expect of a timer. All of this failed before 1.6.3 (2026-12-17). */
class TimersTest {
    private lateinit var c: FakeContext
    private lateinit var t: Timers
    @Before fun fresh() { World.reset(); c = FakeContext(Files.createTempDirectory("puck").toFile()); t = Timers(c) }
    private fun set(label: String, s: Int = 600) { t.call("self.timer.set", JSONObject().put("seconds", s).put("label", label)) }
    private fun cancel(label: String, all: Boolean = false) = t.call("self.timer.cancel", JSONObject().put("label", label).put("all", all))!!
    private fun age(ms: Long) { val p = c.getSharedPreferences("timers", 0); p.edit().putString("list", p.getString("list", "")!!.replace(Regex("\"(rang|end)\":(\\d+)")) { "\"${it.groupValues[1]}\":${it.groupValues[2].toLong() - ms}" }).commit() }
    @Test fun `opening Puck while one rings doesn't ring it again`() { set("gel", 1); t.ring(t.all().first().id); World.alarms.clear(); t.restore(rebooted = false); assertTrue("$soon", soon.isEmpty()) }
    private val soon get() = World.alarms.filterValues { it < System.currentTimeMillis() + 60_000 }
    private fun names() = t.all().map { it.label }

    @Test fun `ten minutes are done, not ten minute`() {
        val said = listOf("10 minute", "90 second", "2 hour", "1 minute", "1 hour", "11 minute", "gel", "", "2 hour digest").map { Timers.done(listOf(it)) }
        assertEquals(listOf("10 minutes done", "90 seconds done", "2 hours done", "1 minute done", "1 hour done", "11 minutes done", "gel done", "Timer done", "2 hour digest done"), said)
        assertEquals("gel, 5 minutes done", Timers.done(listOf("gel", "5 minute")))
    }
    @Test fun `stop by voice stops the ringing one while another runs (as the puck does)`() {
        set("gel", 1); set("PCR", 3600)
        t.ring(t.all().first { it.label == "gel" }.id); Alert.start(c)
        val r = cancel("")     // what the server's "stop" sends (session.py 2378), then says "Timer stopped."
        println("answer: $r, vibrating: ${World.vibrating}")
        assertFalse("still vibrating after 'Timer stopped.'", World.vibrating)
    }
    @Test fun `cancelling one timer by a short name leaves the others alone`() {
        set("plate B"); set("western blot"); set("Bradford"); set("gel")
        println("cancel 'B' -> ${cancel("B").getJSONArray("cancelled").length()} cancelled, left: ${names()}")
        assertTrue("running timers lost: only ${names()} left", names().containsAll(listOf("western blot", "Bradford")))
    }
    @Test fun `two timers that fit the name - none is cancelled, it asks which`() {
        set("PCR one"); set("PCR two")
        val r = cancel("PCR"); println(r)
        assertEquals(2, t.all().size)
    }
    @Test fun `same label twice - cancel one is not cancel both`() {
        set("5 minute", 300); set("5 minute", 300)
        println(cancel("5 minute")); assertTrue("both gone", t.all().isNotEmpty())
    }
    // "Cancel that", right after setting one (the server: session.py, _that_timer). By its name alone the first of two went,
    // minutes along, and the one just set ran on (2026-12-22).
    private fun setting(label: String, s: Int) = t.call("self.timer.set", JSONObject().put("seconds", s).put("label", label))!!.getInt("id")
    private fun cancelThat(label: String, id: Int) = t.call("self.timer.cancel", JSONObject().put("label", label).put("all", false).put("id", id))!!

    @Test fun `cancel that takes the timer just set, not an earlier one of the same length`() {
        val first = setting("5 minute", 300); age(240_000)
        val second = setting("5 minute", 300)
        val r = cancelThat("5 minute", second)
        assertEquals("the one with a minute to go runs on", listOf(first), t.all().map { it.id })
        assertEquals("what Puck says it cancelled", listOf("5 minute"), r.getJSONArray("cancelled").let { a -> (0 until a.length()).map { a.getJSONObject(it).getString("label") } })
        assertFalse(r.getBoolean("ambiguous"))
    }
    @Test fun `cancel that, for a timer stopped meanwhile, takes no other in its place`() {
        val first = setting("5 minute", 300); val second = setting("5 minute", 300); setting("5 minute", 300)
        t.dismiss(second)   // (stopped on the screen)
        val r = cancelThat("5 minute", second)
        assertTrue("another one was cancelled for it", first in t.all().map { it.id } && t.all().size == 2)
        assertFalse("nothing to choose between: that one is gone", r.getBoolean("ambiguous"))
        assertEquals(0, r.getJSONArray("cancelled").length())
    }
    @Test fun `cancel that while an earlier one of the same name buzzes - the buzzing one, as by name`() {
        val first = setting("5 minute", 1); val second = setting("5 minute", 300)
        t.ring(first); Alert.start(c)
        cancelThat("5 minute", second)
        assertFalse("still vibrating", World.vibrating); assertEquals("the one just set is lost", listOf(second), t.all().map { it.id })
    }
    @Test fun `one that rang itself out yesterday doesn't ring again when the watch restarts at night`() {
        set("gel", 1); val id = t.all().first().id
        t.ring(id)
        // it buzzed for 90 s, nobody pressed Stop, and 8 hours later the watch restarts for an update
        val p = c.getSharedPreferences("timers", 0); val long = 8 * 3600_000L
        p.edit().putString("list", p.getString("list", "")!!.replace(Regex("\"(rang|end)\":(\\d+)")) { "\"${it.groupValues[1]}\":${it.groupValues[2].toLong() - long}" }).commit()
        World.alarms.clear()
        Timers(c).restore(rebooted = true)
        println("alarms after the restart: ${World.alarms}")
        assertTrue("it is asked for again, due 8 h ago: rings at once", World.alarms.isEmpty())
    }
    @Test fun `cancelled by name while an old one was never dismissed - the buzzing stops`() {
        set("old", 1); t.ring(t.all().first().id); World.vibrating = false; age(3600_000)   // rang itself out an hour ago, still listed
        set("gel", 1); t.ring(t.all().first { it.label == "gel" }.id); Alert.start(c)
        println(cancel("gel"))
        assertFalse("still vibrating", World.vibrating)
    }
    @Test fun `the app dies while it rings - it rings again when the app comes back`() {
        set("gel", 1); t.ring(t.all().first().id)      // process dies here: Android ends the vibration with it
        World.alarms.clear()
        Timers(c).restore(rebooted = true)            // BootReceiver, after an update as after a restart
        assertFalse("nothing asked for: silent, shown as done", World.alarms.isEmpty())
    }
    @Test fun `no duration is an error, not a one second timer`() {
        val r = runCatching { t.call("self.timer.set", JSONObject().put("label", "gel")) }
        println("answer: $r, timers: ${t.all()}"); assertTrue(t.all().isEmpty())
    }
    @Test fun `not dismissed, it goes off again, four times in all`() {
        set("gel", 1); val id = t.all().first().id
        for (n in 1..Timers.RINGS) {
            assertTrue("ring $n", t.ring(id) != null)
            assertEquals("already ringing", null, t.ring(id))
            val again = World.alarms.values.singleOrNull { it > System.currentTimeMillis() + 60_000 }
            if (n < Timers.RINGS) assertTrue("no alarm for another", again != null) else assertEquals(null, again)
            World.alarms.clear(); age(Timers.AGAIN_MS)
        }
        t.dismiss(id); assertTrue(World.alarms.isEmpty() && t.all().isEmpty())
    }
    @Test fun `dismissed, it doesn't come back`() {
        set("gel", 1); t.ring(t.all().first().id); Alert.start(c)
        assertTrue(t.dismissRinging()); assertFalse(World.vibrating); assertTrue(World.alarms.isEmpty())
    }
    @Test fun `quiet when they leave the alert, and back three minutes later`() {
        set("gel", 1); val id = t.all().first().id; t.ring(id); Alert.start(c)
        Alert.stop(c)   // AlarmActivity.onUserLeaveHint
        assertFalse(World.vibrating); age(Timers.AGAIN_MS); assertTrue(t.ring(id) != null)
    }
    @Test fun `the microphone's tick never takes the place of the buzzing`() {
        set("gel", 1); assertFalse(t.ringing()); t.ring(t.all().first().id); assertTrue(t.ringing()); age(100_000); assertFalse(t.ringing())
    }
    @Test fun `one that has rung all four times doesn't ring a fifth when Puck is updated soon after`() {
        set("gel", 1); val id = t.all().first().id
        for (n in 1..Timers.RINGS) { assertTrue("ring $n", t.ring(id) != null); if (n < Timers.RINGS) age(Timers.AGAIN_MS) }
        age(5 * 60_000L)   // the fourth was five minutes ago, buzzed its 90 s, and nobody pressed Stop
        World.alarms.clear()
        Timers(c).restore(rebooted = true)   // BootReceiver on MY_PACKAGE_REPLACED (tools/watch-install)
        assertTrue("asked for again: ${World.alarms}", World.alarms.isEmpty())
        assertEquals("a fifth time", null, t.ring(id))
    }
    @Test fun `one between its rings still rings again after an update`() {
        set("gel", 1); val id = t.all().first().id
        t.ring(id); age(Timers.AGAIN_MS - 30_000)   // rang 2.5 min ago, once
        World.alarms.clear()
        Timers(c).restore(rebooted = true)
        assertTrue("its next ring is lost", World.alarms.isNotEmpty())
    }
}
