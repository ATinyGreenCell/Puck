package net.puck.watch

import android.content.Intent
import fakes.FakeContext
import fakes.World
import net.puck.watch.PuckClient.Phase
import okhttp3.WebSocket
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/** What the audit of 2026-12-22 found in the app (done without a look at any audit before it), kept: the tests of faults
 *  failed before their fix; those under "as it was" hold the fixes back. Others of it are beside their likes: TimersTest,
 *  AlertsTest, GaugesTest, WayTest. */
class AuditBlindTest {
    /** The app's context, and what the service was asked for the microphone. */
    private class Watch : FakeContext(Files.createTempDirectory("puck").toFile()) {
        val asked = CopyOnWriteArrayList<String>()
        override fun startService(i: Intent): android.content.ComponentName? { asked += i.action.orEmpty().substringAfterLast('.'); World.say("service: ${i.action}"); return null }
    }
    private lateinit var server: ClientTest.Server
    private lateinit var c: Watch
    private lateinit var puck: PuckClient

    @Before fun up() { World.reset(); server = ClientTest.Server(PORT); c = Watch(); puck = here(c); World.reset() }
    @After fun down() { PuckService.stopEverything(c); puck.close(); Thread.sleep(50); runCatching { server.http.shutdown() } }
    private fun waitFor(what: String, ms: Long = 5000, ok: () -> Boolean) {
        val end = System.nanoTime() + ms * 1_000_000
        while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what (phase ${puck.phase.value})"); Thread.sleep(2) }
    }
    private fun startTalking() { puck.tap(); waitFor("listening") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() } }

    // ---- a protocol's step and its timer ----

    /** Step 2 of a transformation, as the server sends it. */
    private fun atTheHeatShock() = puck.protocol.call("self.screen.protocol", JSONObject("""{"step":2,"of":3,"title":"Transformation",
        "slug":"transformation","text":"Heat shock","steps":[{"cue":"Thaw the cells on ice","seconds":0},
        {"cue":"Heat shock at 42 degrees","seconds":45},{"cue":"Back on ice","seconds":120}]}""")).let { puck.protocol.open.value!! }
    private fun running() = Timers(c).all().filter { !it.ringing }.map { it.label }

    // The mark that it was started stayed for good: no button any more, and a start did nothing.
    @Test fun `a step's timer can be started again once it is over - for a second rack, or begun too early`() {
        val step = atTheHeatShock()
        puck.startStepTimer()
        Timers(c).ring(Timers(c).all().single().id); Timers(c).dismissRinging()   // gone off, and stopped
        assertFalse("no button for the second rack", puck.stepTimerRuns(step))
        puck.startStepTimer()
        assertEquals("the second rack's", listOf("Transformation step 2"), running())
        Timers(c).call("self.timer.cancel", JSONObject().put("label", "Transformation step 2"))   // "cancel the timer": begun too early
        puck.startStepTimer()
        assertEquals(listOf("Transformation step 2"), running())
    }

    @Test fun `started again after it went off and wasn't stopped - the old one doesn't go off in the middle of the new`() {
        atTheHeatShock()
        puck.startStepTimer()
        val old = Timers(c).all().single()
        Timers(c).ring(old.id); Alert.start(c)   // (buzzing, or between two of its rings)
        puck.startStepTimer()
        assertEquals("one timer, the new one", listOf("Transformation step 2"), running())
        assertEquals(1, Timers(c).all().size)
        assertEquals("the old one's next ring is still to come", null, Timers(c).ring(old.id))
        assertFalse(World.vibrating)
    }

    @Test fun `a step's timer already running is never started twice, by hand or after it was by voice`() {
        val step = atTheHeatShock()
        puck.startStepTimer(); puck.startStepTimer()
        assertEquals(1, Timers(c).all().size)
        Timers(c).call("self.timer.cancel", JSONObject().put("all", true))
        Timers(c).call("self.timer.set", JSONObject().put("seconds", 45).put("label", "Transformation step 2"))   // "start the timer"
        assertTrue("the button offers a second one", puck.stepTimerRuns(step))
        puck.startStepTimer()
        assertEquals(1, Timers(c).all().size)
    }

    // ---- the service's microphone (PuckService.microphone): without it, silence once the wrist is lowered ----

    // The tile opens Puck and it listens in the same moment, before Android has started the service.
    @Test fun `the question that opens Puck has the service's microphone too`() {
        PuckService.start(c)   // MainActivity.onCreate...
        puck.tap()             // ...and the tile's "talk", in it
        waitFor("listening") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }
        assertTrue("the service was never told: ${c.asked}", "MIC_ON" in c.asked)
    }

    /** Puck says [words]; "tts stop" with [then]. */
    private fun puckSays(words: String, then: String = "") {
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"stt","text":"..."}""")
        server.say("""{"type":"tts","state":"sentence_start","text":"$words"}"""); server.voice(5)
        waitFor("the microphone off while Puck speaks") { World.mics.isEmpty() && puck.said.value == words }
        server.say("""{"type":"tts","state":"stop"$then}""")
    }
    private fun theirTurn() { waitFor("their turn") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() } }

    // Let go of while Puck spoke, and with the wrist lowered by then Android doesn't give it again.
    @Test fun `their turn again after Puck has spoken - the service has kept the microphone all along`() {
        PuckService.start(c)
        startTalking()
        puckSays("Measuring the room. Stay quiet for a minute.", ""","listening":true,"capturing":true""")
        theirTurn()
        assertEquals("a minute of the room", listOf("MIC_ON"), c.asked.toList())
        puck.tap()   // "that was all"
        waitFor("listen stop") { server.got.any { "\"stop\"" in it } }
        puckSays("How many minutes?", ""","listening":true""")
        theirTurn()
        assertEquals("a question of Puck's, after a tap", listOf("MIC_ON"), c.asked.toList())
    }

    @Test fun `a printer alert's conversation has it from the start, for the answer to the alert`() {
        PuckService.start(c)
        puck.alerted(listOf(7))
        waitFor("Puck's turn") { puck.phase.value == Phase.Thinking }
        assertTrue("on before the alert was said", World.mics.isEmpty())
        puckSays("The Prusa has stopped.")
        theirTurn()
        assertEquals(listOf("MIC_ON"), c.asked.toList())
    }

    @Test fun `once it isn't their turn, the service lets it go - an answer, a tap, leaving, nothing to answer`() {
        PuckService.start(c)
        fun letGo(how: String, end: () -> Unit) {
            c.asked.clear()
            startTalking()
            end()
            waitFor("$how: let go (${c.asked})", ms = 6000) { c.asked.toList() == listOf("MIC_ON", "MIC_OFF") }
            waitFor("idle") { puck.phase.value == Phase.Idle }
            Thread.sleep(100)
            assertEquals(how, listOf("MIC_ON", "MIC_OFF"), c.asked.toList())
        }
        letGo("an answer") { puckSays("It is ten past nine.") }
        letGo("cut off by a tap") {
            server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"It is"}""")
            waitFor("Puck speaking") { puck.phase.value == Phase.Speaking && World.mics.isEmpty() }
            puck.tap(); server.say("""{"type":"tts","state":"stop"}""")
        }
        letGo("nothing to answer") { puck.tap() }
        letGo("left") { puck.hush("left", finish = true) }
    }

    @Test fun `Puck stopped in the middle of a question - its closing screen doesn't start the service again`() {
        PuckService.start(c)
        startTalking()
        c.asked.clear()
        PuckService.stopEverything(c)
        puck.close()
        assertEquals(emptyList<String>(), c.asked.toList())
    }

    // ---- leaving with the crown right after a question ----

    /** As MainActivity: onUserLeaveHint, then onStop. */
    private fun crown() { puck.hush("left", finish = true, byHand = true); puck.hush("out of sight", finish = true) }
    /** A server that has heard "set a timer for ten minutes" once it is told that was all: the timer, and then a sentence. */
    private fun serverSetsATimer(): () -> Int {
        var heard = -1
        server.onText = { ws, m -> if (m.optString("type") == "listen" && m.optString("state") == "stop") {
            heard = server.frames
            thread {
                ws.send("""{"type":"tts","state":"start"}"""); ws.send("""{"type":"stt","text":"set a timer for ten minutes"}""")
                Thread.sleep(200)
                ws.send("""{"type":"mcp","payload":{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"self.timer.set","arguments":{"seconds":600,"label":"10 minute"}}}}""")
                Thread.sleep(200)
                ws.send("""{"type":"tts","state":"sentence_start","text":"Timer set for 10 minutes."}""")
            }
        } }
        return { heard }
    }
    private fun theTimerIsSetInSilence(heard: () -> Int, packets: Int) {
        assertEquals("quiet at once", Phase.Idle, puck.phase.value)
        waitFor("the timer") { Timers(c).all().map { it.label } == listOf("10 minute") }
        waitFor("ended once Puck would speak") { server.got.any { "\"abort\"" in it } }
        Thread.sleep(400)
        assertTrue("said out loud: '${puck.said.value}'", puck.said.value.isEmpty() && World.tracks.isEmpty() && World.mics.isEmpty())
        assertTrue("the last of it didn't go along: ${heard()} packets of $packets before listen stop, ${server.frames} in all",
            heard() >= packets && server.frames == heard())
        assertEquals("told twice", 1, server.got.count { "\"stop\"" in it })
        assertEquals("the Wi-Fi is let go", 0, World.wifiHeld)
    }

    // The server takes half a second of quiet for the end of a question. Until then it wasn't "thinking", and what they had
    // asked for was dropped, without a sign.
    @Test fun `the crown right after the last word - the timer asked for is still set, and nothing is said`() {
        val heard = serverSetsATimer()
        startTalking(); Thread.sleep(600)
        crown()
        theTimerIsSetInSilence(heard, packets = 25)
    }

    @Test fun `a tap and the crown right behind it - the timer is still set`() {
        val heard = serverSetsATimer()
        startTalking(); Thread.sleep(600)
        puck.tap(); crown()
        theTimerIsSetInSilence(heard, packets = 25)
    }

    @Test fun `left with the crown twice in a few seconds - both questions are over, and no connection stays open`() {
        startTalking(); val first = server.ws!!
        val closed = CopyOnWriteArrayList<WebSocket>()
        server.onText = { ws, m -> if (m.optString("type") == "abort") closed += ws }   // (this server says nothing to a "listen stop")
        Thread.sleep(200); crown()
        waitFor("the first question told") { server.got.count { "\"stop\"" in it } == 1 }
        startTalking(); Thread.sleep(200); crown()
        waitFor("the first is ended by the second") { closed.toList() == listOf(first) }
        waitFor("the second, ten seconds later", ms = 12_000) { closed.size == 2 }
        waitFor("the Wi-Fi let go") { World.wifiHeld == 0 }
    }

    // ---- the server restarts: it closes with 1001 (app.py, on its way down), a conversation that is over with 1000 ----

    private fun toldItIsLost() {
        val before = felt()
        server.ws!!.close(1001, "restarting")
        waitFor("told") { puck.phase.value == Phase.Error }
        waitFor("said and felt") { puck.said.value == "Puck is restarting: tap again in a moment." && felt() > before }
    }
    private fun felt() = World.log.count { "nudge" in it }

    // It went back to "Tap to talk", as after an answer: "pause the Prusa", and nothing paused it.
    @Test fun `the server restarts while Puck thinks - they are told, and feel it`() {
        startTalking()
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"stt","text":"pause the prusa"}""")
        waitFor("thinking") { puck.phase.value == Phase.Thinking }
        toldItIsLost()
    }

    @Test fun `the server restarts in the middle of its answer - they are told`() {
        startTalking()
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"Add"}"""); server.voice(5)
        waitFor("speaking") { puck.phase.value == Phase.Speaking && World.tracks.isNotEmpty() }
        toldItIsLost()
    }

    @Test fun `the server restarts just as Puck has asked something - they are told, not left answering nobody`() {
        startTalking()
        puckSays("How many minutes?", ""","listening":true""")
        waitFor("their turn") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }
        Thread.sleep(2_100)   // (within two seconds it was told already: a tap that crossed the server's goodbye)
        toldItIsLost()
    }

    // ---- a call in the middle of a lab entry: Android says only that its screen covers Puck, as when the watch face does ----

    private fun writing() {
        startTalking()
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"note","state":"open"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"Go ahead."}""")
        server.say("""{"type":"tts","state":"stop","listening":true,"capturing":true}""")
        waitFor("writing") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() && puck.note.value == PuckClient.Note.Open }
    }

    // What was said into the phone went on into the notebook.
    @Test fun `a call cuts a lab entry off, whoever takes it, and they are told once they are back`() {
        for (call in listOf(1, 2, 3)) {   // it rings; it was taken; one of an app's own
            writing()
            assertTrue("(the watch face coming up by itself doesn't end it)", puck.outlivesScreen)
            World.audioMode = call
            assertFalse("taken for the watch face", puck.outlivesScreen)   // MainActivity.onStop, and the look a second after the screen lit
            waitFor("cut off by itself (behind the watch face already, nothing says that a call began)", ms = 2500) { World.mics.isEmpty() }
            assertEquals(PuckClient.Note.Left, puck.note.value)
            Thread.sleep(200)   // (the last of what was said before that is still on its way)
            val heard = server.frames
            Thread.sleep(300)
            assertEquals("still going into the notebook", heard, server.frames)
            World.audioMode = 0
            val before = felt()
            puck.seen()
            assertTrue("back on the screen, and nothing says that it waits", felt() > before)
            waitFor("idle") { puck.phase.value == Phase.Idle }
        }
    }

    @Test fun `an entry begun in the middle of a call goes on, and only the next one cuts it off`() {
        World.audioMode = 2
        writing()
        Thread.sleep(1500)
        assertEquals("they tapped with the call on: it is Puck they talk to", PuckClient.Note.Open, puck.note.value)
        World.audioMode = 0
        Thread.sleep(1200)
        World.audioMode = 1
        waitFor("cut off by the next", ms = 2500) { puck.note.value == PuckClient.Note.Left && World.mics.isEmpty() }
    }

    // ---- Puck not on the lit screen, though they didn't leave (MainActivity.outOfSight) ----

    // A look at the watch, or a message that lit it, ended an entry dictated behind the watch face, and nothing was felt. And a
    // timer that went off cut Puck off in the middle of an answer.
    @Test fun `a recording goes on behind the watch face, and anything under Puck's own alarm - the rest is quiet, as before`() {
        for (alarm in listOf(true, false)) assertEquals(MainActivity.Unseen.GoesOn, MainActivity.unseen(onScreen = false, recording = true, ownAlarm = alarm))
        assertEquals(MainActivity.Unseen.LookAgain, MainActivity.unseen(onScreen = false, recording = false, ownAlarm = true))
        assertEquals(MainActivity.Unseen.Quiet, MainActivity.unseen(onScreen = false, recording = false, ownAlarm = false))
        for (alarm in listOf(true, false)) assertEquals(MainActivity.Unseen.GoesOn, MainActivity.unseen(onScreen = true, recording = false, ownAlarm = alarm))
    }

    // ---- as it was ----

    @Test fun `a restart after an answer that was complete is no news`() {
        startTalking()
        puckSays("It is ten past nine.")
        server.ws!!.close(1001, "restarting")   // (the last of it still in the speaker)
        waitFor("idle") { puck.phase.value == Phase.Idle }
        Thread.sleep(600)
        assertEquals(Phase.Idle, puck.phase.value)
        startTalking(); puckSays("It is eleven past nine."); waitFor("idle") { puck.phase.value == Phase.Idle }; Thread.sleep(300)
        server.ws!!.close(1001, "restarting")   // (the connection still open after it, nothing going on)
        Thread.sleep(900)
        assertEquals(Phase.Idle, puck.phase.value)
    }

    @Test fun `three quick taps drop what was said, as before`() {
        startTalking(); Thread.sleep(200)
        puck.hush("three taps")   // Quiet.kt
        waitFor("aborted") { server.got.any { "\"abort\"" in it } }
        Thread.sleep(600)
        assertTrue(server.got.none { "\"stop\"" in it })
    }

    @Test fun `something covers Puck by itself in the middle of a sentence - half of it isn't acted on`() {
        startTalking(); Thread.sleep(200)
        puck.hush("out of sight", finish = true)   // MainActivity.onStop, with no onUserLeaveHint before it
        waitFor("aborted") { server.got.any { "\"abort\"" in it } }
        Thread.sleep(600)
        assertTrue(server.got.none { "\"stop\"" in it })
    }

    @Test fun `the crown in a lab entry leaves it to be gone on with`() {
        startTalking()
        server.say("""{"type":"note","state":"open"}"""); waitFor("the entry open") { puck.note.value == PuckClient.Note.Open }
        crown()
        assertEquals(PuckClient.Note.Left, puck.note.value)
        waitFor("aborted: the server keeps what there is of it") { server.got.any { "\"abort\"" in it } }
        Thread.sleep(600)
        assertTrue("an entry they walked away from isn't finished", server.got.none { "\"stop\"" in it })
    }
}
