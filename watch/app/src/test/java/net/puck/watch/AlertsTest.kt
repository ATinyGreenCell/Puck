package net.puck.watch

import android.app.Notification
import fakes.FakeContext
import fakes.World
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import net.puck.watch.PuckClient.Phase
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/** Printer alerts on the watch (1.7.0, 1.7.1): what a review of them found, 2026-12-21. Each of these failed before its
 *  fix. */
class AlertsTest {
    private lateinit var server: ClientTest.Server
    private lateinit var c: FakeContext
    private lateinit var puck: PuckClient

    @Before fun up() {
        World.reset(); server = ClientTest.Server(18999); c = FakeContext(Files.createTempDirectory("puck").toFile()); puck = here(c); World.reset()
        while (PuckService.soon.tryReceive().isSuccess) Unit   // (what other tests left asked)
        while (PuckService.now.tryReceive().isSuccess) Unit
    }
    @After fun down() { puck.close(); Thread.sleep(50); runCatching { server.http.shutdown() } }
    private fun waitFor(what: String, ms: Long = 5000, ok: () -> Boolean) {
        val end = System.nanoTime() + ms * 1_000_000
        while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what (phase ${puck.phase.value})"); Thread.sleep(2) }
    }
    private fun startTalking() { puck.tap(); waitFor("listening") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() } }
    /** Puck has answered, and the watch is idle with the connection still open, as the server leaves it for 20 s. */
    private fun answered() {
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"stop"}""")
        waitFor("idle") { puck.phase.value == Phase.Idle }; Thread.sleep(300)
    }
    /** The printer alerts' check was asked to come soon (PuckService.askSoon), and not yet taken. */
    private fun askedSoon() = PuckService.soon.tryReceive().isSuccess
    /** What the server was sent that carries printer alert [id]: a listen start ("alert"), or an alert of its own ("ids"). */
    private fun carrying(id: Int) = server.got.map(::JSONObject).filter { m ->
        (m.optJSONArray("alert") ?: m.optJSONArray("ids"))?.let { a -> (0 until a.length()).any { a.optInt(it) == id } } == true
    }

    // ---- the service's background check (PuckService.watchPrinters) ----

    @Test fun `a server that takes the connection and never answers - the background check still goes on`() = runBlocking {
        // Paired, with a way from away that takes the connection and then says nothing (the box hung behind Funnel).
        val silent = ServerSocket(0, 50, InetAddress.getLoopbackAddress())
        val taken = CopyOnWriteArrayList<Socket>()
        thread(isDaemon = true) { while (true) taken += runCatching { silent.accept() }.getOrNull() ?: break }
        c.getSharedPreferences("puck", 0).edit().putBoolean("paired", true)
            .putString(Setup.AWAY, "https://127.0.0.1:${silent.localPort}").commit()
        val watching = launch(Dispatchers.Default) { PuckService.watchPrinters(puck, {}, secondMs = 1) }
        try {
            // Its first question is given up on after ServerCheck's 10 s; the next comes 120 "seconds" (ms here) later.
            waitFor("asked again after a question that got no answer in its time", ms = 20_000) { taken.size >= 2 }
        } finally {
            watching.cancelAndJoin(); silent.close(); taken.forEach { it.close() }
        }
    }

    // (Not a fault: what the review asked of it, kept.) Over whatever network is up, and only when it can be answered.
    @Test fun `the background check never wakes Wi-Fi - unpaired, with no way from away, or with no network`() = runBlocking {
        assertEquals("unpaired: no way from away, not asked", 0, puck.alerts().second)
        val prefs = c.getSharedPreferences("puck", 0)
        prefs.edit().putBoolean("paired", true).putString(Setup.AWAY, "").commit()
        assertEquals("no way from away (a ready-made build before Setup): not asked", 0, puck.alerts().second)
        prefs.edit().putString(Setup.AWAY, "https://127.0.0.1:1").commit()   // (nothing there)
        World.online = false   // airplane mode
        assertEquals("no network: asked again in a while", -1, puck.alerts().second)
        World.online = true
        val refused = runCatching { puck.alerts() }.exceptionOrNull()
        assertTrue("an ordinary failure, for the loop to wait out: $refused", refused is java.io.IOException)
        assertTrue("Wi-Fi asked for", World.log.none { it.contains("Wi-Fi asked for") })
    }

    @Test fun `the background check's own client is put away with it`() = runBlocking {
        val own = here(c)   // the service's own, beside the screen's
        val f = PuckClient::class.java.getDeclaredField("outputs"); f.isAccessible = true
        val speakers = f.get(own)
        assertTrue("(it watches which speaker is there)", speakers in World.audioCallbacks)
        val watching = launch(Dispatchers.Default) { PuckService.watchPrinters(own, {}, secondMs = 1) }
        Thread.sleep(200)
        watching.cancelAndJoin()   // the service ends (Puck stopped)
        assertFalse("still registered with Android after the service ended", speakers in World.audioCallbacks)
    }

    // ---- nothing in the background takes the app down ----

    @Test fun `a printer alert the system won't show doesn't take the app down`() {
        World.notifyRefused = true   // (the permission to post notifications taken back, say)
        PrinterAlert.raise(c, listOf(ServerCheck.Note(3, "The Prusa needs you.")))   // (thrown, it ended the app)
        assertTrue("felt all the same", World.vibrations > 0)
    }

    @Test fun `a fault in the service's background work is logged, not a crash`() {
        val crashed = java.util.concurrent.atomic.AtomicReference<Throwable?>()
        val before = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { _, e -> crashed.set(e) }
        try {
            PuckService().scope.launch { throw IllegalStateException("a fault in the background check") }
            Thread.sleep(300)
            assertNull("it reached the uncaught handler: on a watch, the whole app is gone", crashed.get())
        } finally {
            Thread.setDefaultUncaughtExceptionHandler(before)
        }
    }

    // ---- an alert's own conversation ----

    /** Puck says an alert, as the server does: its voice, then "tts stop" (no turn handed back). */
    private fun saysIt() {
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"The Prusa needs you."}""")
        server.voice(5); server.say("""{"type":"tts","state":"stop"}""")
    }

    @Test fun `an alert's conversation listens only once Puck has said the alert`() {
        puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        Thread.sleep(300)
        assertTrue("the room sent to the server before Puck said a word: ${World.mics.size} microphone(s), ${server.frames} frames",
            World.mics.isEmpty() && server.frames == 0)
        saysIt()
        waitFor("listening for the answer to it, once it is said") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }
    }

    @Test fun `without the microphone allowed, the alert is still said`() {
        World.denied += "android.permission.RECORD_AUDIO"
        puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        saysIt()
        waitFor("idle after it") { puck.phase.value == Phase.Idle }
        Thread.sleep(300)
        assertTrue(World.mics.isEmpty())
    }

    /** As the server does after "abort": its answer's own cleanup says "tts stop". */
    private fun stopsWhenTapped() { server.onText = { ws, m -> if (m.optString("type") == "abort") ws.send("""{"type":"tts","state":"stop"}""") } }

    // Tap = quiet, everywhere (the decision, 2026-12-21): a tap that cuts the alert off turned the microphone on after it.
    @Test fun `a tap that cuts the alert off is quiet - no microphone after it`() {
        stopsWhenTapped()
        puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"The Prusa needs you."}""")
        server.voice(5)
        waitFor("saying it") { puck.phase.value == Phase.Speaking }
        puck.tap()   // enough
        waitFor("idle after it") { puck.phase.value == Phase.Idle }
        Thread.sleep(500)
        assertTrue("the microphone on after a tap that cut the alert off: ${World.mics.size} microphone(s), ${server.frames} frames",
            World.mics.isEmpty() && server.frames == 0)
    }

    // All of it had come ("tts stop"), and its last words were still sounding: the microphone was to come on after them, and did.
    @Test fun `a tap in the alert's last words is quiet too`() {
        stopsWhenTapped()
        puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"The Prusa needs you."}""")
        server.voice(8); waitFor("its voice") { World.tracks.isNotEmpty() }
        server.say("""{"type":"tts","state":"stop"}"""); Thread.sleep(200)
        assertEquals("(half a second of it still to be heard)", Phase.Speaking, puck.phase.value)
        puck.tap()   // enough
        waitFor("idle after it") { puck.phase.value == Phase.Idle }
        Thread.sleep(800)
        assertTrue("the microphone on after a tap in its last words: ${World.mics.size} microphone(s), ${server.frames} frames",
            World.mics.isEmpty() && server.frames == 0)
    }

    @Test fun `a tap before Puck said a word of the alert is quiet too`() {
        puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        waitFor("waiting for Puck to say it") { puck.phase.value == Phase.Thinking }
        puck.tap()
        // Its voice was on its way already: begun, then ended by the tap (the server's cleanup).
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"stop"}""")
        waitFor("idle after it") { puck.phase.value == Phase.Idle }
        Thread.sleep(500)
        assertTrue("the microphone on after a tap: ${World.mics.size} microphone(s)", World.mics.isEmpty() && server.frames == 0)
    }

    @Test fun `a tap before Puck said a word, and nothing said after all - the screen still goes back to idle`() {
        puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        waitFor("waiting for Puck to say it") { puck.phase.value == Phase.Thinking }
        puck.tap()   // (the server had not begun: it says nothing at all)
        waitFor("idle, once Puck has said nothing for 15 s", 17_000) { puck.phase.value == Phase.Idle }
    }

    private fun listenStarts() = server.got.map(::JSONObject).filter { it.optString("type") == "listen" && it.optString("state") == "start" }

    // Over the lock screen the server answers only printer questions and acts in an alert's conversation: the watch says
    // when that is (the decision, 2026-12-21). By voice, everything of Puck was in reach there.
    @Test fun `an alert's conversation on a locked watch says so in each listen start, while it is locked`() {
        var locked = true
        puck.lockedNow = { locked }
        puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        assertEquals("the listen start that carries the alert", true, listenStarts().last().opt("locked"))
        saysIt()   // said: the microphone on for the answer to it, with a listen start of its own
        waitFor("listening for the answer") { puck.phase.value == Phase.Listening && listenStarts().size == 2 }
        assertEquals("the answer to it, still locked", true, listenStarts().last().opt("locked"))
        locked = false   // unlocked, to answer it
        // Puck asks something back ("Shall I pause it?") and hands the turn back: the next listen start.
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"Shall I pause it?"}""")
        server.voice(3); server.say("""{"type":"tts","state":"stop","listening":true}""")
        waitFor("the turn handed back") { listenStarts().size == 3 }
        assertEquals("unlocked part way, the next listen start must say so", false, listenStarts().last().opt("locked"))
    }

    @Test fun `a conversation of their own never says locked`() {
        puck.lockedNow = { true }   // (as it can't be: no conversation of theirs goes on behind the lock screen)
        startTalking()
        // (the listen start goes out just after the phase says so: read before it, on a slow machine there was none
        // -- the public CI, 2026-12-22)
        waitFor("a listen start") { listenStarts().isNotEmpty() }
        assertEquals(false, listenStarts().last().opt("locked"))
    }

    // ---- over the lock screen, and opening the screen (MainActivity: OverLock, opening) ----

    @Test fun `over the lock screen, only the alert's own conversation, and only until it ends`() {
        val over = OverLock()
        over.alerted(Phase.Connecting)
        for (p in listOf(Phase.Thinking, Phase.Speaking, Phase.Connecting, Phase.Listening, Phase.Thinking, Phase.Speaking)) {
            over.moved(p); assertTrue("$p (said, then the answer to it)", over.on)
        }
        over.moved(Phase.Idle)
        assertFalse("still over the lock screen once it ended", over.on)
        over.moved(Phase.Connecting)   // a tap in the moment before the lock screen is back
        assertFalse("a tap kept it over the lock screen", over.on)
    }

    @Test fun `on a locked watch a tap starts nothing new - it asks for the watch to be unlocked`() {
        assertFalse(OverLock.mayTalk(locked = true, Phase.Idle))
        assertFalse(OverLock.mayTalk(locked = true, Phase.Error))
        assertTrue("in the alert's own conversation a tap still stops Puck", OverLock.mayTalk(locked = true, Phase.Speaking))
        assertTrue("unlocked, as ever", OverLock.mayTalk(locked = false, Phase.Idle))
    }

    // The alert-only view is for over the lock screen (the decision, 2026-12-21): on an unlocked watch an alert in the
    // middle of a protocol hid it, its flicks too, until that exchange was over.
    @Test fun `on an unlocked watch the alert's conversation leaves the screen as it was`() {
        val over = OverLock()
        over.alerted(Phase.Connecting)
        assertTrue("over the lock screen: only the alert's own conversation", over.only(locked = true))
        assertFalse("on an unlocked watch: only the alert's conversation, the protocol and the rest gone", over.only(locked = false))
        over.moved(Phase.Idle)
        assertFalse(over.only(locked = true))
    }

    @Test fun `an alert that opens the screen while a permission is still to be asked for acts at once, and asks for nothing`() {
        assertEquals(MainActivity.Opening(now = true, ask = false), MainActivity.opening(wanted = true, alert = true))
        assertEquals("a tile's talk waits for the answers, as before", MainActivity.Opening(now = false, ask = true),
            MainActivity.opening(wanted = true, alert = false))
        assertEquals(MainActivity.Opening(now = true, ask = false), MainActivity.opening(wanted = false, alert = false))
    }

    // ---- after the watch restarts, or Puck is updated (BootReceiver) ----

    /** BootReceiver, as Android calls it. (What it hands to Health Services afterwards can't run on this machine.) */
    private fun booted(action: String) { runCatching { BootReceiver().onReceive(c, android.content.Intent(action)) } }

    @Test fun `Puck comes back after a restart or an update if it was on, and not if it was stopped`() {
        PuckService.start(c)   // Puck opened
        World.started.clear()
        booted("android.intent.action.BOOT_COMPLETED")
        assertEquals("after a restart", listOf("PuckService"), World.started.toList())
        World.started.clear()
        booted("android.intent.action.MY_PACKAGE_REPLACED")
        assertEquals("after an update", listOf("PuckService"), World.started.toList())
        PuckService.stopEverything(c)   // stopped: the notification's Stop, or a long press
        booted("android.intent.action.BOOT_COMPLETED")
        assertEquals("stopped, and back by itself", emptyList<String>(), World.started.toList())
    }

    // ---- what an alert's notification keeps (PrinterAlert) ----

    private fun idsUp() = World.shown[PrinterAlert.NOTIFICATION]?.contentIntent?.intent?.getIntArrayExtra(MainActivity.EXTRA_ALERT)?.toList()

    @Test fun `an alert not yet opened is kept with the next one, and opening either says both`() {
        PrinterAlert.raise(c, listOf(ServerCheck.Note(1, "The Prusa paused the box at 40 percent.")))
        PrinterAlert.raise(c, listOf(ServerCheck.Note(2, "The Prusa's print was stopped.")))
        assertEquals("what opening it says", listOf(1, 2), idsUp())
        val text = World.shown[PrinterAlert.NOTIFICATION]!!.bigText.toString()
        assertTrue(text, text.contains("paused") && text.contains("stopped"))
    }

    @Test fun `an alert's notification stays until Puck says it, then goes`() {
        PrinterAlert.raise(c, listOf(ServerCheck.Note(7, "The Prusa needs you.")))
        puck.alerted(PrinterAlert.waiting(c).map { it.id })   // as the screen does, opened for it
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        Thread.sleep(200)
        assertTrue("put away before Puck said a word of it", PrinterAlert.NOTIFICATION in World.notes)
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"The Prusa needs you."}""")
        server.voice(5); waitFor("saying it") { World.tracks.isNotEmpty() }
        assertTrue("put away in the middle of it", PrinterAlert.NOTIFICATION in World.notes)
        server.say("""{"type":"tts","state":"stop"}""")
        waitFor("gone once Puck has said it") { PrinterAlert.NOTIFICATION !in World.notes }
        assertEquals(emptyList<Int>(), PrinterAlert.waiting(c).map { it.id })
    }

    // It went as Puck's answer began. Broken off then, for whatever reason, it left a buzz, and nothing that said which printer;
    // and the server doesn't give it to this watch again.
    @Test fun `an alert broken off - its notification stays, without a second buzz, and opened again it is said`() {
        val breaks = listOf<Pair<String, () -> Unit>>(
            "the server restarts" to { server.ws!!.close(1001, "restarting") },
            "the crown" to { puck.hush("left", finish = true, byHand = true) },
            "covered, or behind the watch face" to { puck.hush("out of sight", finish = true) })
        for ((n, how) in breaks.withIndex()) for (words in listOf(true, false)) {
            val id = 10 + 2 * n + if (words) 1 else 0
            val what = "${how.first}, ${if (words) "in the middle of it" else "before a word of it"}"
            PrinterAlert.raise(c, listOf(ServerCheck.Note(id, "The Prusa needs you.")))
            val buzzed = World.vibrations
            puck.alerted(listOf(id))
            waitFor("told to the server") { carrying(id).isNotEmpty() }
            server.say("""{"type":"tts","state":"start"}""")
            if (words) { server.say("""{"type":"tts","state":"sentence_start","text":"The Prusa"}"""); server.voice(5) }
            waitFor("begun") { puck.phase.value == Phase.Speaking && (!words || World.tracks.isNotEmpty()) }
            how.second()
            waitFor("over: $what") { puck.phase.value == Phase.Error || puck.phase.value == Phase.Idle }
            assertTrue("nothing left of it: $what", PrinterAlert.NOTIFICATION in World.notes)
            assertEquals(what, listOf(id), PrinterAlert.waiting(c).map { it.id })
            assertEquals("a second buzz: $what", buzzed, World.vibrations)
            if (n > 0) Thread.sleep(3_100)   // (left: the moment in which its second delivery would come, see below)
            puck.alerted(listOf(id))   // the notification, tapped
            waitFor("asked for again: $what") { carrying(id).size == 2 }
            saysIt()
            waitFor("said, and gone: $what") { PrinterAlert.waiting(c).isEmpty() && PrinterAlert.NOTIFICATION !in World.notes }
            puck.hush("left", finish = true, byHand = true); Thread.sleep(400)
        }
    }

    @Test fun `an alert tapped quiet in the middle of it is done with - its notification goes`() {
        stopsWhenTapped()
        PrinterAlert.raise(c, listOf(ServerCheck.Note(7, "The Prusa needs you.")))
        puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"The Prusa needs you."}""")
        server.voice(30); waitFor("saying it") { World.tracks.isNotEmpty() }
        Thread.sleep(1_100)
        puck.tap()   // enough
        waitFor("its notification gone") { PrinterAlert.waiting(c).isEmpty() && PrinterAlert.NOTIFICATION !in World.notes }
    }

    // The finger was on its way for what Puck was saying as the alert cut in: a buzz, "The Pr", and nothing said which printer.
    @Test fun `a tap just as the alert begins leaves its notification, and opened again it is said`() {
        stopsWhenTapped()
        for ((id, words) in listOf(7 to false, 8 to true)) {
            PrinterAlert.raise(c, listOf(ServerCheck.Note(id, "The Prusa needs you.")))
            val buzzed = World.vibrations
            startTalking()
            puck.alerted(listOf(id))   // (into the conversation that is open)
            waitFor("told to the server") { carrying(id).isNotEmpty() }
            server.say("""{"type":"tts","state":"start"}""")
            if (words) server.say("""{"type":"tts","state":"sentence_start","text":"The Prusa needs you."}""")
            waitFor("begun") { puck.phase.value == Phase.Speaking && (!words || puck.said.value.isNotEmpty()) }
            puck.tap()
            Thread.sleep(500)   // (the server has stopped it: "tts stop")
            assertEquals("words $words", listOf(id), PrinterAlert.waiting(c).map { it.id })
            assertTrue("nothing left of it (words $words)", PrinterAlert.NOTIFICATION in World.notes)
            assertEquals(buzzed, World.vibrations)
            Thread.sleep(2_700)
            puck.alerted(listOf(id))   // the notification, tapped
            waitFor("asked for again") { carrying(id).size == 2 }
            saysIt()
            waitFor("said, and gone") { PrinterAlert.waiting(c).isEmpty() && PrinterAlert.NOTIFICATION !in World.notes }
            puck.hush("left", finish = true, byHand = true); Thread.sleep(400)
        }
    }

    // Quiet stays quiet (the decision, 2026-12-21): the full-screen notification and PrinterAlert's own start of the screen.
    @Test fun `left right after an alert came, its second delivery doesn't start it again`() {
        puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        puck.hush("left", finish = true, byHand = true)
        Thread.sleep(500)
        puck.alerted(listOf(7))
        Thread.sleep(500)
        assertEquals(Phase.Idle, puck.phase.value)
        assertEquals(1, carrying(7).size)
    }

    @Test fun `an answer to them dropped as an alert comes - its notification goes once the alert is said`() {
        PrinterAlert.raise(c, listOf(ServerCheck.Note(7, "The Prusa needs you.")))
        startTalking()
        puck.alerted(listOf(7))   // (into the conversation that is open)
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        // An answer to what they had said was on its way already: begun, and dropped for the alert (session.alert).
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"stop"}""")
        Thread.sleep(300)
        assertTrue("gone before Puck said a word of it", PrinterAlert.NOTIFICATION in World.notes)
        saysIt()
        waitFor("gone once Puck has said it") { PrinterAlert.NOTIFICATION !in World.notes }
    }

    // The server says an alert at once, over whatever it is saying: another alert, too, which then was never said to its end.
    @Test fun `an alert that comes while another is being said - both are said, and only then done with`() {
        PrinterAlert.raise(c, listOf(ServerCheck.Note(1, "The Prusa paused the box at 83 percent.")))
        puck.alerted(PrinterAlert.waiting(c).map { it.id })
        waitFor("told to the server") { carrying(1).isNotEmpty() }
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"The Prusa"}""")
        waitFor("saying it") { puck.phase.value == Phase.Speaking && puck.said.value.isNotEmpty() }
        PrinterAlert.raise(c, listOf(ServerCheck.Note(2, "The Elegoo finished its print.")))
        puck.alerted(PrinterAlert.waiting(c).map { it.id })
        waitFor("told to the server") { carrying(2).isNotEmpty() }
        assertEquals("the first gives way to it, and is asked for again with it", 2, carrying(1).size)
        server.say("""{"type":"tts","state":"stop"}"""); Thread.sleep(300)   // (it gives way)
        assertEquals("cut off, and taken for said", listOf(1, 2), PrinterAlert.waiting(c).map { it.id })
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"The Prusa paused the box at 83 percent."}""")
        server.say("""{"type":"tts","state":"sentence_start","text":"The Elegoo finished its print."}"""); server.say("""{"type":"tts","state":"stop"}""")
        waitFor("both said, both done with") { PrinterAlert.waiting(c).isEmpty() && PrinterAlert.NOTIFICATION !in World.notes }
    }

    // Two printers that can't be reached any more, found so one look apart: the watch has opened for the first, and the server
    // tells the second by itself, into that conversation. It stops the one and begins the other in one breath (session.alert).
    @Test fun `an alert cut off by one that the server tells by itself stays in the list, and opened again it is said`() {
        PrinterAlert.raise(c, listOf(ServerCheck.Note(1, "I can't reach the Prusa any more.")))
        val buzzed = World.vibrations
        puck.alerted(listOf(1))
        waitFor("told to the server") { carrying(1).isNotEmpty() }
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"I can't reach the Prusa any more."}""")
        waitFor("saying it") { puck.said.value.isNotEmpty() }
        server.say("""{"type":"tts","state":"stop"}"""); server.say("""{"type":"tts","state":"start"}""")
        server.say("""{"type":"tts","state":"sentence_start","text":"I can't reach the Elegoo any more."}""")
        waitFor("saying the second") { "Elegoo" in puck.said.value }
        server.say("""{"type":"tts","state":"stop"}""")
        Thread.sleep(1_500)
        assertEquals("cut off, and taken for said", listOf(1), PrinterAlert.waiting(c).map { it.id })
        assertTrue("nothing left of it", PrinterAlert.NOTIFICATION in World.notes)
        assertEquals(buzzed, World.vibrations)
        Thread.sleep(1_700)
        puck.alerted(listOf(1))   // the notification, tapped
        waitFor("asked for again") { carrying(1).size == 2 }
        saysIt()
        waitFor("said, and gone") { PrinterAlert.waiting(c).isEmpty() && PrinterAlert.NOTIFICATION !in World.notes }
    }

    /** The notification tapped in the watch's list, as Android does it: one that cancels itself on a tap is taken away
     *  as its intent is sent. */
    private fun tapped(id: Int) = World.shown[id]?.let { n ->
        if (n.autoCancel) { World.notes.remove(id); World.shown.remove(id) }
        n.contentIntent?.intent
    }

    @Test fun `an alert's notification tapped in the list stays until Puck says it`() {
        PrinterAlert.raise(c, listOf(ServerCheck.Note(7, "The Prusa needs you.")))
        // The screen was on when it came (another app, the watch face): a heads-up, tapped. Puck opens for it...
        val opened = tapped(PrinterAlert.NOTIFICATION)
        assertEquals(listOf(7), opened?.getIntArrayExtra(MainActivity.EXTRA_ALERT)?.toList())
        // ...and if it can't be said now (no way to the server), the notification is all there is to open it again by.
        assertTrue("taken away by the tap, before Puck said a word of it", PrinterAlert.NOTIFICATION in World.notes)
        PrinterAlert.said(c, listOf(7))
        assertFalse("still up once Puck has said it", PrinterAlert.NOTIFICATION in World.notes)
    }

    /** The notification swiped away, as Android does it: gone, and what it is to send when dismissed sent. */
    private fun swiped(id: Int) {
        val n = World.shown.remove(id) ?: return
        World.notes.remove(id)
        n.deleteIntent?.let { PrinterAlertDismissed().onReceive(c, it.intent) }
    }

    // A swipe is a dismissal (the decision, 2026-12-21): the alert came back with the next one, and was said with it.
    @Test fun `an alert swiped away is forgotten, not said with the next`() {
        PrinterAlert.raise(c, listOf(ServerCheck.Note(1, "The Prusa finished the box.")))
        swiped(PrinterAlert.NOTIFICATION)
        PrinterAlert.raise(c, listOf(ServerCheck.Note(2, "The Prusa's print was stopped.")))
        assertEquals("what opening the next one says", listOf(2), idsUp())
        assertEquals(listOf(2), PrinterAlert.waiting(c).map { it.id })
    }

    // The server's ids are time-based since 2026-12-21: large (under 2^31), not 1, 2, 3 from its start.
    @Test fun `alert ids as large as the server's own go round as they are - kept, shown, sent and said`() {
        val id = 2_147_400_001
        PrinterAlert.raise(c, listOf(ServerCheck.Note(id, "The Prusa needs you.")))
        assertEquals(listOf(id), idsUp())
        puck.alerted(PrinterAlert.waiting(c).map { it.id })
        waitFor("told to the server") { carrying(id).isNotEmpty() }
        saysIt()
        waitFor("said, and its notification gone") { PrinterAlert.waiting(c).isEmpty() && PrinterAlert.NOTIFICATION !in World.notes }
    }

    @Test fun `an alert's notification goes when the server forgets the alert, 10 minutes after it was made`() {
        val now = System.currentTimeMillis()
        PrinterAlert.raise(c, listOf(ServerCheck.Note(1, "The Prusa finished the box.", atS = now / 1000 - 120)), now)   // 2 min old
        assertEquals(8 * 60_000.0, World.shown[PrinterAlert.NOTIFICATION]!!.timeoutAfter.toDouble(), 1_500.0)
        val later = now + 11 * 60_000L
        PrinterAlert.raise(c, listOf(ServerCheck.Note(2, "The Prusa's print was stopped.")), later)
        assertEquals("the first is forgotten", listOf(2), PrinterAlert.waiting(c, later).map { it.id })
        assertEquals(listOf(2), idsUp())
    }

    // ---- given until this watch names it, and kept for as long as it is so (PrinterAlert.given; the server's machines/alerts.py) ----

    /** The server's half, over https as from away. [old]: as 1.28.1 has it, which gives each alert once and says nothing of
     *  whether it is still so (as the new one does for an app that names none). */
    private inner class Box(private val old: Boolean = false) : AutoCloseable {
        val alerts = CopyOnWriteArrayList<Int>()               // what is so now
        val named = CopyOnWriteArrayList<List<Int>?>()         // by each check: what the watch has had
        private val had = java.util.concurrent.ConcurrentHashMap.newKeySet<Int>()
        @Volatile var loses = false                            // its next answer never arrives
        private val ca = HeldCertificate.Builder().certificateAuthority(0).build()
        private val cert = HeldCertificate.Builder().signedBy(ca).addSubjectAlternativeName("localhost").build()
        private val http = MockWebServer()
        init {
            http.useHttps(HandshakeCertificates.Builder().heldCertificate(cert, ca.certificate).build().sslSocketFactory(), false)
            http.protocols = listOf(okhttp3.Protocol.HTTP_1_1)
            http.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest) = MockResponse().setBody(answer(JSONObject(request.body.readUtf8()))).apply {
                    if (loses) { loses = false; socketPolicy = SocketPolicy.DISCONNECT_DURING_RESPONSE_BODY }
                }
            }
            http.start()
            val trusting = HandshakeCertificates.Builder().addTrustedCertificate(ca.certificate).build()
            PuckClient::class.java.getDeclaredField("http").apply { isAccessible = true }.let {
                it.set(puck, (it.get(puck) as okhttp3.OkHttpClient).newBuilder().sslSocketFactory(trusting.sslSocketFactory(), trusting.trustManager).build())
            }
            Setup.set(c.getSharedPreferences("puck", 0), home = null, away = "https://localhost:${http.port}")
            runBlocking { puck.askToPair() }   // (paired with it, by its certificate)
        }
        private fun answer(asked: JSONObject): String {
            val a = JSONObject().put("websocket", JSONObject().put("url", "wss://localhost:${http.port}/xiaozhi/v1/").put("token", "t"))
            if (!asked.optBoolean("alerts")) return a.toString()
            val names = asked.optJSONArray("alerts_had")?.let { l -> List(l.length()) { l.getInt(it) } }
            named += names
            had += names.orEmpty()
            val gives = alerts.filter { it !in had }
            if (old || names == null) had += gives else a.put("alerts_still", JSONArray(alerts.filter { it in names }))
            return a.put("alerts", JSONArray(gives.map { JSONObject().put("id", it).put("text", "Alert $it.") })).put("alerts_every", 20).toString()
        }
        override fun close() = http.shutdown()
    }

    /** A background check, and what the service does with its answer; false if none came. */
    private fun check(): Boolean = runCatching { runBlocking { puck.alerts() } }.onSuccess { (fresh, _) -> PrinterAlert.raise(c, fresh) }.isSuccess
    private fun isUp() = PrinterAlert.NOTIFICATION in World.notes
    private val none = emptyList<Int>()

    // The server gave an alert once, and took it for had: with the answer lost on the way (the phone's link, or the wait over),
    // nobody ever heard of it.
    @Test fun `an alert whose answer was lost comes with the next one, buzzes once, and is named from then on`() {
        Box().use { box ->
            assertTrue(check())
            box.alerts += 7; box.loses = true
            assertFalse("(this answer never came)", check())
            assertFalse(isUp())
            assertTrue(check())
            assertEquals("named before the watch had it", listOf<List<Int>?>(none, none, none), box.named.toList())
            assertEquals(listOf(7), idsUp())
            repeat(3) { check(); assertEquals(listOf(7), box.named.last()) }
            assertEquals("buzzed every 20 seconds", 1, World.vibrations)
            assertEquals(listOf(7), idsUp())
        }
    }

    @Test fun `an alert given again, though named - swiped away, or with the app killed and started in between - is nothing new`() {
        fun givenAgain() = PrinterAlert.given(c, none, listOf(ServerCheck.Note(7, "The Prusa needs you.", kept = true)), emptyList()).map { it.id }
        Box().use { box ->
            box.alerts += 7; check()
            assertEquals("(the two crossed on the way)", none, givenAgain())
            swiped(PrinterAlert.NOTIFICATION)
            check(); assertEquals(none, givenAgain())
            puck.close(); puck = here(c)   // killed, and started: only what was written down is left
            assertEquals(none, givenAgain())
            PrinterAlert.again(c)
            assertFalse("swiped away, and back", isUp())
            assertEquals(1, World.vibrations)
        }
    }

    // The app killed between its answer and the buzz: told that the watch has it, the server never gives it again.
    @Test fun `an alert that was only written down is shown when the service starts again, and one that can't be shown buzzes once`() {
        Box().use { box ->
            box.alerts += 7
            runBlocking { puck.alerts() }   // (and no further)
            PrinterAlert.again(c)
            assertEquals(listOf(7), idsUp())
            check(); assertEquals(listOf(7), idsUp()); assertEquals(0, World.vibrations)
            World.notifyRefused = true   // (the permission to post notifications taken back)
            box.alerts += 8
            repeat(3) { check() }
            assertEquals(1, World.vibrations)
        }
    }

    @Test fun `an alert that is over - its notification goes without a sound, and the others stay`() {
        Box().use { box ->
            box.alerts += listOf(1, 2); check(); check()
            assertEquals(listOf(1, 2), idsUp())
            box.alerts -= 1; check()   // somebody was at the printer
            assertEquals(listOf(2), idsUp())
            assertNull("up over the screen again", World.shown[PrinterAlert.NOTIFICATION]!!.fullScreenIntent)
            box.alerts += 3; box.alerts -= 2; check()   // one over as another comes
            assertEquals(listOf(3), idsUp())
            check(); box.alerts.clear(); check()
            assertFalse(isUp()); assertEquals(none, PrinterAlert.waiting(c).map { it.id })
            assertEquals("a buzz for what is over", 2, World.vibrations)
        }
    }

    @Test fun `an alert that is still so stays, for an hour past the server's last word on it - also one made hours ago`() {
        val min = 60_000L; val t = System.currentTimeMillis()
        fun ids(m: Long) = PrinterAlert.waiting(c, t + m * min).map { it.id }
        fun still(m: Long) = PrinterAlert.given(c, listOf(7), emptyList(), listOf(7), t + m * min)
        // Three hours old: the watch was out of reach, and the printer waits still.
        PrinterAlert.raise(c, PrinterAlert.given(c, none, listOf(ServerCheck.Note(7, "The Prusa needs you.", atS = t / 1000 - 3 * 3600, kept = true)), emptyList(), t), t)
        assertEquals(1, World.vibrations)
        val first = World.shown[PrinterAlert.NOTIFICATION]!!
        assertEquals("(when it was)", t - 180 * min.toDouble(), first.`when`.toDouble(), 1_000.0)
        assertEquals(60 * min.toDouble(), first.timeoutAfter.toDouble(), 1_000.0)
        for (m in 1L..25L) still(m)
        assertTrue("posted anew at every check", first === World.shown[PrinterAlert.NOTIFICATION])
        assertEquals("no network since", listOf(7), ids(50))
        still(50)
        val again = World.shown[PrinterAlert.NOTIFICATION]!!
        assertEquals("not its hour again", 60 * min.toDouble(), again.timeoutAfter.toDouble(), 1_000.0)
        assertTrue("with a sound", again.fullScreenIntent == null && again.groupAlert == Notification.GROUP_ALERT_SUMMARY && again.group != null)
        assertEquals(listOf(7), ids(109)); assertEquals("no word of it for more than an hour", none, ids(111))
        assertEquals(1, World.vibrations)
    }

    @Test fun `with a server that doesn't say what is still so - given once, and gone after ten minutes, as before`() {
        Box(old = true).use { box ->
            box.alerts += 7; check()
            assertEquals(10 * 60_000.0, World.shown[PrinterAlert.NOTIFICATION]!!.timeoutAfter.toDouble(), 1_500.0)
            box.alerts.clear()
            repeat(3) { check(); assertEquals("(it said nothing of it)", listOf(7), idsUp()) }
            assertEquals(1, World.vibrations)
            assertEquals(none, PrinterAlert.waiting(c, System.currentTimeMillis() + 11 * 60_000L).map { it.id })
        }
    }

    // ---- reminders (the server's reminders.py): the same way, but for these ----

    private fun reminder(id: Int) = ServerCheck.Note(id, "You wanted a reminder: check your plates.", kept = true, reminder = true)

    @Test fun `a reminder is called one, and over the lock screen its words aren't shown`() {
        PrinterAlert.raise(c, listOf(reminder(7)))
        World.shown[PrinterAlert.NOTIFICATION]!!.let { n ->
            assertEquals(listOf("Reminder", "reminders", "reminder"), listOf(n.title, n.channel, n.category))
            assertTrue("plates" in n.text && "plates" in n.bigText)
            assertEquals(Notification.VISIBILITY_PRIVATE, n.visibility)
            assertEquals("Unlock your watch for the reminder.", n.publicVersion.text)
        }
        PrinterAlert.raise(c, listOf(ServerCheck.Note(8, "The Prusa needs you.", kept = true)))
        World.shown[PrinterAlert.NOTIFICATION]!!.let { n ->
            assertEquals(listOf("Printer, and a reminder", "printer_alerts", "alarm"), listOf(n.title, n.channel, n.category))
            assertEquals("The Prusa needs you. Unlock your watch for the reminder.", n.publicVersion.text)
        }
        assertTrue(PrinterAlert.reminders(c, listOf(7)) && !PrinterAlert.reminders(c, listOf(7, 8)) && !PrinterAlert.reminders(c, listOf(9)))
        PrinterAlert.said(c, listOf(7))
        World.shown[PrinterAlert.NOTIFICATION]!!.let { n ->
            assertEquals("Printer", n.title); assertNull("a printer's was always shown there", n.publicVersion)
        }
    }

    /** What the screen says while the conversation for these alerts comes. */
    private fun coming(ids: List<Int>): String {
        PrinterAlert.raise(c, listOf(reminder(7), ServerCheck.Note(8, "The Prusa needs you.", kept = true)))
        puck.alerted(ids)
        waitFor("its conversation") { carrying(7).isNotEmpty() }
        return puck.said.value
    }

    @Test fun `the screen says that a reminder comes`() = assertEquals(PuckClient.REMINDER_COMING, coming(listOf(7)))

    @Test fun `with a printer's alert beside it, it says that`() = assertEquals(PuckClient.ALERT_COMING, coming(listOf(7, 8)))

    // Android takes every notification with a restart, and an update takes the app's own.
    @Test fun `after a restart of the watch, what waits is in the list again, without a sound`() {
        PrinterAlert.raise(c, listOf(ServerCheck.Note(7, "The Prusa needs you.", kept = true)))
        World.notes.clear(); World.shown.clear()
        PrinterAlert.again(c)
        val n = World.shown[PrinterAlert.NOTIFICATION]
        assertEquals("gone, and the server has been told that this watch has it", listOf(7), idsUp())
        assertTrue(n!!.fullScreenIntent == null && n.groupAlert == Notification.GROUP_ALERT_SUMMARY && n.group != null)
        assertEquals(1, World.vibrations)
    }

    @Test fun `one that waits from before an update of the app is named too, and doesn't buzz again`() {
        val now = System.currentTimeMillis()   // as 1.7.5 wrote it down
        c.getSharedPreferences("printer_alerts", 0).edit().putString("waiting", """[{"id":7,"text":"The Prusa needs you.","at":$now}]""").commit()
        assertEquals(listOf(7), PrinterAlert.waiting(c).map { it.id })
        Box().use { box ->
            box.alerts += 7; check()
            assertEquals(listOf<List<Int>?>(listOf(7)), box.named.toList())
            assertEquals(0, World.vibrations)
        }
    }

    @Test fun `paired with another server, its alerts are new, whatever their numbers`() {
        Box().use { box -> box.alerts += 7; check(); check(); PrinterAlert.said(c, listOf(7)) }
        Box().use { other ->
            other.alerts += 7; check()
            assertEquals(listOf<List<Int>?>(none), other.named.toList())
            assertEquals(2, World.vibrations)
        }
    }

    @Test fun `the last thirty are named, oldest first`() {
        Box().use { box ->
            for (id in 1..35) { box.alerts += id; if (id % 5 == 0) check() }
            check()
            assertEquals((6..35).toList(), box.named.last())
        }
    }

    // ---- the pace while a print is on, in doze too (PrinterWake, PrinterCheck) ----

    private val printerAlarm = "broadcast:PrinterCheck:401"
    /** One that Android may run late, by up to three quarters of its time, and that comes within [inS] seconds even so. */
    private fun slowAlarm(inS: Int = 900) = printerAlarm in World.late &&
        World.alarms[printerAlarm].let { it != null && 1.75 * (it - android.os.SystemClock.elapsedRealtime()) in (inS - 20) * 1000.0..inS * 1000.0 }

    @Test fun `while a print is on the next check is an alarm that wakes the watch, which sleeps again after it`() = runBlocking {
        var pace = 20   // seconds: a print is on (the server's machines/alerts.py)
        val checks = kotlinx.coroutines.channels.Channel<Unit>(kotlinx.coroutines.channels.Channel.UNLIMITED)
        val watching = launch(Dispatchers.Default) {
            PuckService.watch({ checks.trySend(Unit); emptyList<ServerCheck.Note>() to pace }, {}, PrinterWake(c))
        }
        try {
            PrinterCheck().onReceive(c, android.content.Intent())   // the alarm goes off (here before the loop's own 30 s)
            kotlinx.coroutines.withTimeout(2_000) { checks.receive() }
            // (Once the check is over: `checks` hears of it as it is asked, before the loop has set anything.)
            waitFor("the watch let sleep again after the check", 2_000) { World.wakeLocks.get() == 0 }
            val at = World.alarms[printerAlarm]
            assertTrue("no alarm for the next check: the 20 s are a coroutine's wait, which stops while the watch sleeps", at != null)
            assertEquals(android.os.SystemClock.elapsedRealtime() + 20_000.0, at!!.toDouble(), 1_000.0)
            pace = 300   // the print is over
            PrinterCheck().onReceive(c, android.content.Intent())
            kotlinx.coroutines.withTimeout(2_000) { checks.receive() }
            waitFor("only the slow alarm once the print is over", 2_000) { slowAlarm() }
            assertEquals(0, World.wakeLocks.get())
        } finally {
            watching.cancelAndJoin()
        }
    }

    @Test fun `a check that couldn't be made while a print is on - the next one still comes by an alarm`() = runBlocking {
        var answer: () -> Pair<List<ServerCheck.Note>, Int> = { emptyList<ServerCheck.Note>() to 20 }   // a print is on
        val checks = kotlinx.coroutines.channels.Channel<Unit>(kotlinx.coroutines.channels.Channel.UNLIMITED)
        val watching = launch(Dispatchers.Default) {
            PuckService.watch({ checks.trySend(Unit); answer() }, {}, PrinterWake(c))
        }
        try {
            PrinterCheck().onReceive(c, android.content.Intent())
            kotlinx.coroutines.withTimeout(2_000) { checks.receive() }
            waitFor("the alarm for the next check", 2_000) { World.alarms[printerAlarm] != null && World.wakeLocks.get() == 0 }
            // The box restarting (a deploy, a fix going in), or Funnel not answering in time: the print is still on.
            answer = { throw java.io.IOException("connection refused") }
            PrinterCheck().onReceive(c, android.content.Intent())
            kotlinx.coroutines.withTimeout(2_000) { checks.receive() }
            waitFor("the watch let sleep again after the check", 2_000) { World.wakeLocks.get() == 0 }
            val at = World.alarms[printerAlarm]
            assertTrue("no alarm after a check that failed: in doze the next one waited for something else to wake the watch", at != null)
            assertEquals("asked again in two minutes, as after any failed check", android.os.SystemClock.elapsedRealtime() + 120_000.0, at!!.toDouble(), 1_000.0)
            answer = { emptyList<ServerCheck.Note>() to -1 }   // no network now (it says so, without throwing)
            PrinterCheck().onReceive(c, android.content.Intent())
            kotlinx.coroutines.withTimeout(2_000) { checks.receive() }
            waitFor("the watch let sleep again after the check", 2_000) { World.wakeLocks.get() == 0 }
            assertTrue("no alarm after a second check that couldn't be made", World.alarms[printerAlarm] != null)
            answer = { emptyList<ServerCheck.Note>() to 300 }   // answered: the print is over
            PrinterCheck().onReceive(c, android.content.Intent())
            kotlinx.coroutines.withTimeout(2_000) { checks.receive() }
            waitFor("only the slow alarm once the print is over", 2_000) { slowAlarm() }
        } finally {
            watching.cancelAndJoin()
        }
    }

    // A print started at the printer tells the watch nothing, and the 5 minutes are a coroutine's wait, which stands still while
    // the watch sleeps: one that failed in its first hour was told whenever something else woke the watch.
    @Test fun `with no print on, or the alerts off, a sleeping watch still looks now and then - never by an exact alarm`() = runBlocking {
        var pace = 0
        var given = emptyList<ServerCheck.Note>()
        val checks = kotlinx.coroutines.channels.Channel<Unit>(kotlinx.coroutines.channels.Channel.UNLIMITED)
        val raised = CopyOnWriteArrayList<ServerCheck.Note>()
        val watching = launch(Dispatchers.Default) {
            PuckService.watch({ checks.trySend(Unit); given to pace }, { raised += it }, PrinterWake(c))
        }
        suspend fun check(every: Int) {   // the alarm goes off, and the check is made
            pace = every
            PrinterCheck().onReceive(c, android.content.Intent())
            kotlinx.coroutines.withTimeout(2_000) { checks.receive() }
            waitFor("the watch let sleep again after the check", 2_000) { World.wakeLocks.get() == 0 }
        }
        try {
            check(300); assertTrue("nothing prints: ${World.alarms[printerAlarm]}, late ${World.late}", slowAlarm())
            check(0); assertTrue("the alerts off (they may come on again): ${World.alarms[printerAlarm]}, late ${World.late}", slowAlarm(1800))
            given = listOf(ServerCheck.Note(7, "The Prusa needs you."))   // started at the printer, and failed
            for (s in listOf(20, 60)) {
                check(s)
                assertTrue("a print is on: to the second", printerAlarm !in World.late)
                assertEquals(android.os.SystemClock.elapsedRealtime() + s * 1000.0, World.alarms[printerAlarm]!!.toDouble(), 1_000.0)
            }
            assertEquals(listOf(7, 7), raised.map { it.id })
        } finally {
            watching.cancelAndJoin()
        }
        assertNull("an alarm left behind by a Puck that was stopped", World.alarms[printerAlarm])
    }

    @Test fun `a check that couldn't be made with no print on - only the slow alarm`() = runBlocking {
        val checks = kotlinx.coroutines.channels.Channel<Unit>(kotlinx.coroutines.channels.Channel.UNLIMITED)
        val watching = launch(Dispatchers.Default) {
            PuckService.watch({ checks.trySend(Unit); throw java.io.IOException("connection refused") }, {}, PrinterWake(c))
        }
        try {
            PrinterCheck().onReceive(c, android.content.Intent())
            kotlinx.coroutines.withTimeout(2_000) { checks.receive() }
            waitFor("the watch let sleep again after the check", 2_000) { World.wakeLocks.get() == 0 }
            assertTrue("an alarm every two minutes for a print nobody said was on", slowAlarm())
        } finally {
            watching.cancelAndJoin()
        }
    }

    // Not for ever (the decision, 2026-12-21): with no network for the night, an alarm every two minutes for nothing.
    @Test fun `after five checks in a row that couldn't be made, only the slow alarm until one is answered again`() = runBlocking {
        var answer: () -> Pair<List<ServerCheck.Note>, Int> = { emptyList<ServerCheck.Note>() to 20 }   // a print is on
        val checks = kotlinx.coroutines.channels.Channel<Unit>(kotlinx.coroutines.channels.Channel.UNLIMITED)
        val watching = launch(Dispatchers.Default) {
            PuckService.watch({ checks.trySend(Unit); answer() }, {}, PrinterWake(c))
        }
        suspend fun check() {   // the alarm goes off, and the check is made
            PrinterCheck().onReceive(c, android.content.Intent())
            kotlinx.coroutines.withTimeout(2_000) { checks.receive() }
            waitFor("the watch let sleep again after the check", 2_000) { World.wakeLocks.get() == 0 }
        }
        try {
            check()
            assertTrue(World.alarms[printerAlarm] != null)
            answer = { throw java.io.IOException("no network") }
            for (n in 1..4) { check(); assertTrue("no alarm after failed check $n", World.alarms[printerAlarm] != null && printerAlarm !in World.late) }
            check()   // the fifth in a row
            assertTrue("an alarm every two minutes, for as long as nothing answers", slowAlarm())
            check()
            assertTrue(slowAlarm())
            answer = { emptyList<ServerCheck.Note>() to 20 }   // answered again: the print still on
            check()
            assertTrue("no alarm once a check is answered again", World.alarms[printerAlarm] != null && printerAlarm !in World.late)
        } finally {
            watching.cancelAndJoin()
        }
    }

    // ---- when the check comes soon (PuckService.askSoon) ----

    @Test fun `a conversation the server ends brings the check forward`() {
        startTalking(); answered()
        assertFalse("not while it is open: the server tells an open conversation itself", askedSoon())
        server.ws!!.close(1000, "done")   // nothing said for 20 s: the usual end of a conversation
        waitFor("the conversation over") { World.mics.isEmpty() && puck.phase.value == Phase.Idle }
        Thread.sleep(400)
        assertTrue("a print started in it is watched at the idle pace, 5 minutes", askedSoon())
    }

    @Test fun `left in the middle of a conversation - the check comes soon`() {
        startTalking(); answered()
        puck.hush("left", finish = true)
        assertTrue(askedSoon())
    }

    @Test fun `quiet with nothing open - no check is brought forward`() {
        // MainActivity.lit: the screen lit with Puck behind the watch face, at every raise of the wrist; then onStop.
        puck.hush("behind the watch face", finish = true)
        puck.hush("out of sight", finish = true)
        Thread.sleep(400)
        assertFalse("a printer check (a request over the network) for every raise of the wrist", askedSoon())
    }

    // ---- an alert, brought to the screen (MainActivity.talkIfAsked -> PuckClient.alerted) ----

    @Test fun `an alert while a conversation is on its way is said in it`() {
        World.wifiDelayMs = 700   // the connection takes a moment
        puck.tap(); waitFor("the microphone") { World.mics.isNotEmpty() }
        assertEquals(Phase.Connecting, puck.phase.value)
        puck.alerted(listOf(7))   // given to this watch by the server already: nobody else will say it
        waitFor("listening") { puck.phase.value == Phase.Listening }
        waitFor("the alert told to the server", 2000) { carrying(7).isNotEmpty() }
    }

    @Test fun `an alert whose conversation couldn't be made can be opened again at once`() {
        server.http.shutdown()   // Puck can't be reached (the box restarting, say)
        puck.alerted(listOf(7))
        waitFor("couldn't reach Puck", 15_000) { puck.phase.value == Phase.Error }
        // Its notification is still up (5beaab5), and opening it brings every alert waiting to the screen, which says:
        puck.alerted(listOf(7))
        assertEquals("opened again, it did nothing for 30 s: taken, as if it were the same one brought twice",
            Phase.Connecting, puck.phase.value)
    }

    // One set of alerts sent per conversation, cleared when it ends (the decision, 2026-12-21).
    @Test fun `an alert the server didn't say isn't taken for said by the next conversation's answer`() {
        PrinterAlert.raise(c, listOf(ServerCheck.Note(7, "The Prusa needs you.")))
        puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        server.ws!!.close(1000, "done")   // ended without a word of it (it had forgotten it)
        waitFor("the conversation over") { puck.phase.value == Phase.Idle }
        Thread.sleep(400)
        startTalking()   // a question of their own, within the 15 s
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"It is ten past nine."}""")   // its answer
        waitFor("answering") { puck.phase.value == Phase.Speaking && puck.said.value.isNotEmpty() }
        server.say("""{"type":"tts","state":"stop"}""")
        Thread.sleep(400)
        assertEquals("taken for said by the answer to another question", listOf(7), PrinterAlert.waiting(c).map { it.id })
    }

    @Test fun `two alerts sent before Puck began the first are both taken for said once it has said them`() {
        PrinterAlert.raise(c, listOf(ServerCheck.Note(1, "The Prusa paused the box at 40 percent.")))
        puck.alerted(PrinterAlert.waiting(c).map { it.id })   // as the screen does: every alert waiting
        waitFor("told to the server") { carrying(1).isNotEmpty() }
        waitFor("waiting for Puck to say it") { puck.phase.value == Phase.Thinking }
        PrinterAlert.raise(c, listOf(ServerCheck.Note(2, "The Elegoo finished its print.")))
        puck.alerted(PrinterAlert.waiting(c).map { it.id })   // [1, 2]: 1 is on its way already
        waitFor("the second told to the server") { carrying(2).isNotEmpty() }
        saysIt()   // (the second in the first one's place: session.alert. So the first was asked for again with it)
        assertEquals(2, carrying(1).size)
        waitFor("both taken for said (the first was kept waiting: the second had taken its place)") { PrinterAlert.waiting(c).isEmpty() }
    }

    @Test fun `the link lost after an alert's listen start - brought again, it is tried again at once`() {
        puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        server.http.shutdown()   // the link goes, before a word of it (the box gone, and its connections with it)
        waitFor("the conversation gone", 20_000) { puck.phase.value == Phase.Error || puck.phase.value == Phase.Idle }
        puck.alerted(listOf(7))   // its notification, opened again
        assertEquals("nothing for 30 s: taken, as if it were the same one brought twice", Phase.Connecting, puck.phase.value)
    }

    @Test fun `the same alert brought twice is said once`() {
        startTalking(); answered()   // (the connection stays open after an answer)
        // The full-screen notification and PrinterAlert's own start of the screen can both bring it.
        puck.alerted(listOf(7)); puck.alerted(listOf(7))
        waitFor("told to the server") { carrying(7).isNotEmpty() }
        Thread.sleep(500)
        assertEquals("told to the server twice, which says it twice: ${carrying(7)}", 1, carrying(7).size)
    }
}
