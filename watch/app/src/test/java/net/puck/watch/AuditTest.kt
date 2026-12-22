package net.puck.watch

import android.hardware.SensorManager
import android.media.AudioDeviceInfo
import fakes.FakeContext
import fakes.World
import net.puck.watch.PuckClient.Phase
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.nio.file.Files
import kotlin.math.PI
import kotlin.math.sin

/** What the audit of 2026-12-19 found, kept: each of these failed before its fix (watch 1.6.11). The timer's
 *  is in TimersTest, the tile's in QuietTest. */
class AuditTest {
    private lateinit var server: ClientTest.Server
    private lateinit var c: FakeContext
    private lateinit var puck: PuckClient

    @Before fun up() {
        World.reset(); SensorManager.listening.clear()
        server = ClientTest.Server(18999); c = FakeContext(Files.createTempDirectory("puck").toFile()); puck = here(c); World.reset()
    }
    @After fun down() { puck.close(); Thread.sleep(50); runCatching { server.http.shutdown() } }
    private fun waitFor(what: String, ms: Long = 5000, ok: () -> Boolean) {
        val end = System.nanoTime() + ms * 1_000_000
        while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what (phase ${puck.phase.value})"); Thread.sleep(2) }
    }
    private fun startTalking() { puck.tap(); waitFor("listening") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() } }
    private fun state() = "phase ${puck.phase.value}, said '${puck.said.value}', capturing ${puck.capturing}, mics ${World.mics.size}, speakers ${World.tracks.size}"
    private fun since(mark: Int, what: String) = World.log.toList().drop(mark).count { it.contains(what) }
    /** Android saying an output has gone: earbuds into their case (one call per output, a headset has two). Only through
     *  what PuckClient registered with Android: handed straight to it, as these did until 2026-12-21, they passed while
     *  nothing was registered at all (the callback was still null when it was registered, from 1.6.5 on). */
    private fun gone(type: Int) {
        val f = PuckClient::class.java.getDeclaredField("outputs"); f.isAccessible = true
        val ours = f.get(puck) as android.media.AudioDeviceCallback
        assertTrue("not registered with Android, which would never call it", ours in World.audioCallbacks)
        ours.onAudioDevicesRemoved(arrayOf(AudioDeviceInfo(type, true)))
    }
    /** An answer under way: [packets] of 60 ms, the first of them played. */
    private fun answering(packets: Int) {
        startTalking()
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"stt","text":"read me the protocol"}""")
        server.say("""{"type":"tts","state":"sentence_start","text":"Add four point two millilitres of buffer."}"""); server.voice(packets)
        waitFor("the speaker") { World.tracks.isNotEmpty() }
    }

    @Test fun `a recording's hold on the screen ends with the conversation that asked for it`() {
        startTalking()
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"stt","text":"start a lab entry"}"""); server.say("""{"type":"note","state":"open"}""")
        server.say("""{"type":"tts","state":"sentence_start","text":"Go ahead, I'm writing."}"""); server.voice(12)
        waitFor("the speaker") { World.tracks.isNotEmpty() && World.mics.isEmpty() }
        server.say("""{"type":"tts","state":"stop","listening":true,"capturing":true}""")   // session.stop_tts, an entry open
        waitFor("writing") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }
        assertTrue("while it is being written, the watch face taking over doesn't end it", puck.capturing)
        Thread.sleep(2100)
        // session._watch_once after two minutes of nothing: the entry is saved, and the connection closed. No "tts stop".
        server.say("""{"type":"note","state":"saved"}"""); server.ws!!.close(1000, "")
        waitFor("idle") { puck.phase.value == Phase.Idle }; Thread.sleep(300)
        assertFalse("still capturing after its conversation ended: ${state()}", puck.capturing)
        // Later an ordinary question, and the screen is covered (a call): MainActivity.onStop, line for line.
        startTalking()
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"stt","text":"what did the reviewer say about figure two"}""")
        waitFor("thinking") { puck.phase.value == Phase.Thinking }
        if (!puck.capturing) puck.hush("out of sight", finish = true)
        val mark = World.log.size
        server.say("""{"type":"tts","state":"sentence_start","text":"The reviewer called figure two unconvincing."}"""); server.voice(10)
        Thread.sleep(600)
        assertEquals("it spoke from behind the watch face: ${state()}", 0, since(mark, "SPEAKER ON"))
    }

    @Test fun `earbuds put away after an answer - nothing is said again`() {
        answering(30)
        server.say("""{"type":"tts","state":"stop"}""")
        waitFor("idle", 10_000) { puck.phase.value == Phase.Idle }
        Thread.sleep(800)   // all of it heard; the conversation stays open for a follow-up (session.FOLLOW_UP_WINDOW_S)
        val mark = World.log.size
        gone(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP)
        Thread.sleep(400)
        assertEquals("the answer was said again, aloud, after it had all been heard: ${state()}", 0, since(mark, "SPEAKER ON"))
    }

    @Test fun `earbuds walking off mid-answer - the last of it is said again once, and a tap still stops it at once`() {
        answering(80)
        Thread.sleep(2000)
        val mark = World.log.size
        gone(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP)
        waitFor("said again") { since(mark, "saying") == 1 && World.tracks.isNotEmpty() }
        gone(AudioDeviceInfo.TYPE_BLUETOOTH_SCO)   // the headset's other output goes a moment later
        Thread.sleep(300)
        val t0 = System.nanoTime(); puck.hush("three taps"); val ms = (System.nanoTime() - t0) / 1_000_000   // the main thread, in the app
        Thread.sleep(300)
        assertTrue("quiet waited $ms ms for the repeat to be said", ms < 300)
        assertTrue("still speaking after quiet: ${state()}", World.tracks.isEmpty())
        assertEquals("said again twice", 1, since(mark, "saying"))
    }

    @Test fun `a repeat doesn't hold up the connection - what comes meanwhile is heard at once`() {
        answering(80)
        Thread.sleep(2000)
        gone(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP)
        server.voice(10); server.say("""{"type":"stt","text":"marker"}""")
        // The socket's thread used to wait for the whole repeat; long enough, and the pings went unanswered
        // and the conversation was taken for dead ("sent ping but didn't receive pong", "Lost the connection.").
        // Then the lock (watch 1.6.17): taken straight back by the socket's thread each time it let go, the repeat
        // waited for all of the voice already on its way, 32 ms to 2.9 s, and this failed one run in three.
        waitFor("the message after the voice", 500) { puck.heard.value == "marker" }
        assertTrue(puck.phase.value != Phase.Error)
    }

    @Test fun `the wrist stops being watched when the conversation that asked for it ends, or Puck does`() {
        startTalking()
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"stt","text":"train the flick"}""")
        server.say("""{"type":"gesture","state":"start"}""")   // session.py, training_start "flick"
        waitFor("the gyroscope") { SensorManager.listening.isNotEmpty() }
        server.say("""{"type":"tts","state":"stop","listening":true,"capturing":true}"""); Thread.sleep(300)
        server.ws!!.close(1000, "")   // session._watch_once: minutes without a word; it never says "gesture stop"
        waitFor("the end of it") { SensorManager.listening.isEmpty() && puck.phase.value.let { it == Phase.Idle || it == Phase.Error } }
        // ...and Puck put away in the middle of one
        startTalking(); server.say("""{"type":"gesture","state":"start"}""")
        waitFor("the gyroscope") { SensorManager.listening.isNotEmpty() }
        puck.close()
        assertTrue("the gyroscope ran on after Puck was closed", SensorManager.listening.isEmpty())
    }

    @Test fun `left while it thinks, a timer that can't be set is answered on its own connection`() {
        startTalking()
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"stt","text":"set a timer"}""")
        waitFor("thinking") { puck.phase.value == Phase.Thinking }
        puck.hush("left", finish = true)   // ten seconds more for its timers
        val before = server.got.size
        server.say("""{"type":"mcp","payload":{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"self.timer.set","arguments":{"seconds":0}}}}""")
        server.say("""{"type":"mcp","payload":{"jsonrpc":"2.0","id":8,"method":"tools/call","params":{"name":"self.timer.set","arguments":{"seconds":60,"label":"ok"}}}}""")
        waitFor("both answered", 2000) {
            server.got.drop(before).map(::JSONObject).filter { it.optString("type") == "mcp" }.map { it.getJSONObject("payload").opt("id") }.containsAll(listOf(7, 8))
        }
    }

    @Test fun `a flick recorded a week after the watch started keeps its timing`() {
        val week = 7 * 86_400_000_000_000L
        var got: Movement? = null
        val wrist = Wrist(c, "training", 0L, { got = it }) {}
        // Still, out and back (as MotionTest's flick), still: 50 samples a second.
        val rates = ArrayList<Float>()
        repeat(50) { rates += 0.05f }
        repeat(10) { rates += (10 * sin(PI * (it + 0.5) / 10)).toFloat() }
        repeat(11) { rates += (-9 * sin(PI * (it + 0.5) / 11)).toFloat() }
        repeat(50) { rates += 0.05f }
        rates.forEachIndexed { i, x -> wrist.onSensorChanged(android.hardware.SensorEvent(week + i * 20_000_000L, x, 0.1f * x, -0.1f * x)) }
        val m = got ?: throw AssertionError("no movement was handed over")
        val first = m.samples.first()[0]
        val t = m.samples.map { (it[0] - first).toLong() }   // as PuckClient.watchWrist sends them
        val steps = t.zipWithNext { a, b -> b - a }
        assertTrue("${m.samples.size} samples", m.samples.size > 60)
        assertTrue("20 ms apart, by the sensor: ${steps.map { it / 1_000_000 }.distinct()} ms", steps.all { it in 19_900_000L..20_100_000L })
    }
}
