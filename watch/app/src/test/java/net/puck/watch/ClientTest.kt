package net.puck.watch

import fakes.FakeContext
import fakes.World
import net.puck.watch.PuckClient.Phase
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/** Always the stand-in on this machine: with the address the app is built with, a plain test run talked to the real Puck. */
/** Where the stand-in server listens: a port of its own in each of the processes the tests run in, side by side (Gradle
 *  numbers them); and on the one below it nobody ever does. */
internal val PORT = 18999 + 2 * ((System.getProperty("org.gradle.test.worker")?.toIntOrNull() ?: 0) % 1000)

internal fun here(c: FakeContext) = PuckClient(c, home = "127.0.0.1:$PORT", away = "https://127.0.0.1:${PORT - 1}")

/** The app's own PuckClient against a stand-in server that behaves as server/session.py does where it matters. */
class ClientTest {
    class Server(port: Int) {
        val http = MockWebServer()
        val got = CopyOnWriteArrayList<String>()
        @Volatile var ws: WebSocket? = null
        @Volatile var frames = 0
        @Volatile var sockets = 0
        @Volatile var onText: (WebSocket, JSONObject) -> Unit = { _, _ -> }
        init {
            http.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse = if (request.path!!.contains("ota"))
                    MockResponse().setBody("""{"websocket":{"url":"ws://127.0.0.1:$port/xiaozhi/v1/","token":"t"}}""")
                else MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) { ws = webSocket; sockets++; World.say("   server: connected") }
                    override fun onMessage(webSocket: WebSocket, text: String) {
                        val m = JSONObject(text); got += text; World.say("   server got ${text.take(110)}")
                        if (m.getString("type") == "hello") webSocket.send("""{"type":"hello"}""") else onText(webSocket, m)
                    }
                    override fun onMessage(webSocket: WebSocket, bytes: ByteString) { frames++ }
                    override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { webSocket.close(1000, null); World.say("   server: closed by the watch ($reason)") }
                    override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) { World.say("   server: lost ($t)") }
                })
            }
            http.start(port)
        }
        fun say(o: String) { ws!!.send(o) }
        fun voice(n: Int) = repeat(n) { ws!!.send(ByteArray(80).toByteString()) }
    }
    private lateinit var server: Server
    private lateinit var c: FakeContext
    private lateinit var puck: PuckClient

    @Before fun up() { World.reset(); server = Server(PORT); c = FakeContext(Files.createTempDirectory("puck").toFile()); puck = here(c); World.reset() }
    @After fun down() { puck.close(); Thread.sleep(50); runCatching { server.http.shutdown() } }
    private fun waitFor(what: String, ms: Long = 5000, ok: () -> Boolean) { val end = System.nanoTime() + ms * 1_000_000; while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what (phase ${puck.phase.value})"); Thread.sleep(2) } }
    private fun tap() { World.say("TAP (screen says ${puck.phase.value})"); puck.tap() }
    private fun startTalking() { tap(); waitFor("listening") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() } }
    /** Puck has answered, and the watch is idle, connection still open: as the server leaves it before its 20 s are up. */
    private fun answered() { server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"stop"}"""); waitFor("idle") { puck.phase.value == Phase.Idle }; Thread.sleep(300) }
    private fun state() = "phase ${puck.phase.value}, said '${puck.said.value}', microphones on ${World.mics.size}, speakers ${World.tracks.size}, Wi-Fi held ${World.wifiHeld}"

    @Test fun `a fix the server sends can be decided while connected, and only then`() {
        startTalking()
        server.say("""{"type":"fixes","nonce":"0123456789abcdef0123456789abcdef","fixes":[{"id":"20261221-0450-1","heard":"where are you running","does":"say where I run","changed":"1 line of commands.py","checked":"all of my tests pass with it"}]}""")
        waitFor("the fix shown") { puck.fixes.waiting.value.isNotEmpty() }
        assertEquals("", puck.decideFix("20261221-0450-1", approve = false))
        waitFor("the decline sent") { server.got.any { it.contains("\"decision\":\"decline\"") } }
        val sent = JSONObject(server.got.first { it.contains("\"decision\"") })
        assertTrue(sent.getString("proof").matches(Regex("[0-9a-f]{64}")))   // (signed with the watch's key)
        assertEquals("Still waiting for Puck's answer.", puck.decideFix("20261221-0450-1", approve = true))
        server.say("""{"type":"fix","id":"20261221-0450-1","state":"declined","said":"Set aside."}""")
        waitFor("the answer heard") { puck.fixes.answer.value == "Set aside." }
        assertEquals(Fixes.LIST_AGAIN, puck.decideFix("20261221-0450-1", approve = true))   // (its nonce is spent)
        waitFor("a fresh list asked for") { server.got.any { it.contains("\"fix_view\"") && it.contains("true") } }
        assertEquals(emptyList<Fixes.Fix>(), puck.fixes.waiting.value)
        server.say("""{"type":"fixes","nonce":"fedcba9876543210fedcba9876543210","fixes":[{"id":"20261221-0450-2","heard":"x","does":"y","changed":"","checked":""}]}""")
        waitFor("the next shown") { puck.fixes.waiting.value.isNotEmpty() }
        answered()
        server.ws!!.close(1000, "done")
        waitFor("the conversation over") { puck.phase.value == Phase.Idle && World.mics.isEmpty() }
        Thread.sleep(400)
        assertEquals(listOf("20261221-0450-2"), puck.fixes.waiting.value.map { it.id })   // still there to open
    }

    @Test fun `a fix still waiting after the conversation - opening it reaches Puck without the microphone, and it can be decided`() {
        startTalking()
        server.say("""{"type":"fixes","nonce":"0123456789abcdef0123456789abcdef","fixes":[{"id":"20261221-0450-1","heard":"where are you running","does":"say where I run","changed":"1 line of commands.py","checked":"all of my tests pass with it"}]}""")
        waitFor("the fix shown") { puck.fixes.waiting.value.isNotEmpty() }
        answered()
        server.ws!!.close(1000, "done")   // the server ends the conversation: nothing said for 20 s
        waitFor("the conversation over") { puck.phase.value == Phase.Idle && World.mics.isEmpty() }
        Thread.sleep(400)
        val before = server.sockets
        server.got.clear()
        puck.fixView(true)   // "A fix is waiting", tapped on the idle screen
        waitFor("a connection for the fix") { server.sockets == before + 1 && server.got.any { it.contains("\"fix_view\"") && it.contains("true") } }
        assertEquals(Phase.Idle, puck.phase.value)
        assertTrue("no microphone for a fix: ${state()}", World.mics.isEmpty())
        assertTrue(server.got.none { it.contains("\"listen\"") })
        assertEquals(Fixes.LIST_AGAIN, puck.decideFix("20261221-0450-1", approve = true))   // (no nonce over this one yet)
        server.say("""{"type":"fixes","nonce":"fedcba9876543210fedcba9876543210","fixes":[{"id":"20261221-0450-1","heard":"where are you running","does":"say where I run","changed":"1 line of commands.py","checked":"all of my tests pass with it"}]}""")
        waitFor("the fresh list") { puck.fixes.whyNot().isEmpty() }
        assertEquals("", puck.decideFix("20261221-0450-1", approve = true))
        waitFor("the yes sent") { server.got.any { it.contains("\"decision\":\"approve\"") && it.contains("fedcba9876543210fedcba9876543210") } }
        server.say("""{"type":"fix","id":"20261221-0450-1","state":"shipping","said":"Putting the fix in: back in a few seconds."}""")
        waitFor("gone once shipping") { puck.fixes.waiting.value.isEmpty() }
        tap()   // and a tap to talk still talks, over the same connection
        waitFor("listening") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }
        assertEquals(before + 1, server.sockets)
    }

    @Test fun `a fix approved and put in - the watch looks back quietly once Puck is up, and hears it is in`() {
        puck.lookBackMs = listOf(300L, 300L, 300L)
        startTalking()
        server.say("""{"type":"fixes","nonce":"0123456789abcdef0123456789abcdef","fixes":[{"id":"20261221-0450-1","heard":"where are you running","does":"say where I run","changed":"","checked":""}]}""")
        waitFor("the fix shown") { puck.fixes.waiting.value.isNotEmpty() }
        answered()
        assertEquals("", puck.decideFix("20261221-0450-1", approve = true))
        server.say("""{"type":"fix","id":"20261221-0450-1","state":"shipping","said":"Putting the fix in: back in a few seconds."}""")
        waitFor("going in") { puck.fixes.goingIn == "20261221-0450-1" }
        val before = server.sockets
        server.got.clear()
        server.ws!!.close(1000, "restarting")   // Puck restarts to take it in
        waitFor("a quiet look back", ms = 5000) { server.sockets == before + 1 }
        assertTrue("no microphone to look back: ${state()}", World.mics.isEmpty())
        assertTrue(server.got.none { it.contains("\"listen\"") || it.contains("\"fix_view\"") })
        server.say("""{"type":"fix","id":"20261221-0450-1","state":"in","said":"The fix is in: I understand \u201cwhere are you running\u201d now."}""")
        waitFor("told") { puck.fixes.goingIn == null && puck.fixes.answer.value.startsWith("The fix is in") }
        Thread.sleep(1200)
        assertEquals("no more looking back once it was heard", before + 1, server.sockets)
        assertEquals(Phase.Idle, puck.phase.value)
    }

    @Test fun `a tap to talk while a fix's connection is on its way - the microphone at once, and one conversation`() {
        startTalking()
        server.say("""{"type":"fixes","nonce":"0123456789abcdef0123456789abcdef","fixes":[{"id":"20261221-0450-1","heard":"x","does":"y","changed":"","checked":""}]}""")
        waitFor("the fix shown") { puck.fixes.waiting.value.isNotEmpty() }
        answered()
        server.ws!!.close(1000, "done")
        waitFor("the conversation over") { puck.phase.value == Phase.Idle && World.mics.isEmpty() }
        Thread.sleep(400)
        puck.fixView(true)   // the face opened: a quiet connection sets off...
        tap()                // ...and they tap to talk before it is there
        waitFor("the microphone on", ms = 300) { World.mics.isNotEmpty() }
        waitFor("listening") { puck.phase.value == Phase.Listening }
        Thread.sleep(600)
        assertEquals("talking, over one connection", Phase.Listening, puck.phase.value)
    }

    @Test fun `quieted while a fix's connection is on its way - nothing is held open`() {
        startTalking()
        server.say("""{"type":"fixes","nonce":"0123456789abcdef0123456789abcdef","fixes":[{"id":"20261221-0450-1","heard":"x","does":"y","changed":"","checked":""}]}""")
        waitFor("the fix shown") { puck.fixes.waiting.value.isNotEmpty() }
        answered()
        server.ws!!.close(1000, "done")
        waitFor("the conversation over") { puck.phase.value == Phase.Idle && World.mics.isEmpty() }
        Thread.sleep(400)
        server.got.clear()
        puck.fixView(true)
        puck.hush("three taps")
        Thread.sleep(1500)
        assertTrue("no face to hold open after quiet: ${server.got}", server.got.none { it.contains("\"fix_view\"") && it.contains("true") })
        assertEquals(Phase.Idle, puck.phase.value)
    }

    @Test fun `a connection whose server sends no list - what waited goes`() {
        puck.listWaitMs = 300L
        startTalking()
        server.say("""{"type":"fixes","nonce":"0123456789abcdef0123456789abcdef","fixes":[{"id":"20261221-0450-1","heard":"x","does":"y","changed":"","checked":""}]}""")
        waitFor("the fix shown") { puck.fixes.waiting.value.isNotEmpty() }
        answered()
        server.ws!!.close(1000, "done")
        waitFor("the conversation over") { puck.phase.value == Phase.Idle && World.mics.isEmpty() }
        Thread.sleep(400)
        assertEquals(1, puck.fixes.waiting.value.size)
        tap()
        waitFor("listening") { puck.phase.value == Phase.Listening }
        waitFor("gone: this server keeps no list for this watch", ms = 2000) { puck.fixes.waiting.value.isEmpty() }
    }

    @Test fun `a fix opened with Puck out of reach - the screen says so, and stays as it was`() {
        startTalking()
        server.say("""{"type":"fixes","nonce":"0123456789abcdef0123456789abcdef","fixes":[{"id":"20261221-0450-1","heard":"x","does":"y","changed":"","checked":""}]}""")
        waitFor("the fix shown") { puck.fixes.waiting.value.isNotEmpty() }
        answered()
        server.ws!!.close(1000, "done")
        waitFor("the conversation over") { puck.phase.value == Phase.Idle && World.mics.isEmpty() }
        server.http.shutdown()
        puck.fixView(true)
        waitFor("told", ms = 20_000) { puck.fixes.answered.value > 0 }
        assertTrue(puck.fixes.answer.value, puck.fixes.answer.value.startsWith("Can't reach") || puck.fixes.answer.value.startsWith("No Wi-Fi"))
        assertEquals(Phase.Idle, puck.phase.value)
        assertEquals(1, puck.fixes.waiting.value.size)
    }

    @Test fun `a second tap before a word is said - the screen must not go on saying Listening`() {
        startTalking(); Thread.sleep(900)
        tap()                                  // "did it start?" The server is told to stop listening; with nothing heard it answers nothing.
        val before = server.frames; Thread.sleep(4000)
        World.say("4 s later: ${state()}; frames streamed to a server that stopped listening: ${server.frames - before}")
        assertNotEquals(Phase.Listening, puck.phase.value)
    }
    @Test fun `the server hangs up just as they tap for a follow-up - they are told`() {
        startTalking(); server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"stop"}""")
        waitFor("idle") { puck.phase.value == Phase.Idle }
        Thread.sleep(300)
        thread { Thread.sleep(15); server.ws!!.close(1000, "") }     // its 20 s were up: the close crosses the tap on the way
        tap(); waitFor("listening") { puck.phase.value == Phase.Listening }
        Thread.sleep(1500); World.say(state())
        assertTrue("silently back to '${puck.phase.value}': the question goes nowhere and nothing says so", puck.phase.value == Phase.Listening || puck.said.value.isNotEmpty())
    }
    @Test fun `a timer asked for, then the crown - the timer is set all the same`() {
        startTalking(); Thread.sleep(300)
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"stt","text":"set a timer for ten minutes"}""")
        waitFor("thinking") { puck.phase.value == Phase.Thinking }
        puck.hush("left", finish = true); puck.hush("out of sight", finish = true)     // onUserLeaveHint, onStop
        server.say("""{"type":"mcp","payload":{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"self.timer.set","arguments":{"seconds":600,"label":"10 minute"}}}}""")
        Thread.sleep(800); World.say("alarms: ${World.alarms}; ${state()}")
        assertFalse("no timer, and nothing said so", World.alarms.isEmpty())
        assertEquals("the screen", Phase.Idle, puck.phase.value); assertTrue(World.mics.isEmpty())
        server.say("""{"type":"tts","state":"sentence_start","text":"Ten minutes, starting now."}"""); server.voice(10)
        Thread.sleep(500)
        assertTrue("it spoke from behind the watch face", World.tracks.isEmpty()); assertEquals("", puck.said.value)
        assertTrue(server.got.last().contains("abort")); assertEquals("Wi-Fi let go", 0, World.wifiHeld)
    }
    @Test fun `left while it thinks, only timers are touched, and not for long`() {
        startTalking(); server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"stt","text":"flashlight"}""")
        waitFor("thinking") { puck.phase.value == Phase.Thinking }
        puck.hush("left", finish = true)
        server.say("""{"type":"mcp","payload":{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"self.light.set","arguments":{"on":true}}}}""")
        Thread.sleep(300); assertEquals("", puck.device.torch.value)
        puck.hush("three taps"); Thread.sleep(500); assertEquals(0, World.wifiHeld)
    }
    @Test fun `what is said from the tap on arrives, however long the connection takes`() {
        World.wifiDelayMs = 1500
        tap(); waitFor("the microphone") { World.mics.isNotEmpty() }
        assertEquals(Phase.Connecting, puck.phase.value)
        waitFor("listening") { puck.phase.value == Phase.Listening }
        waitFor("the first second and a half", 400) { server.frames >= 22 }
        val texts = server.got.map { JSONObject(it).getString("type") }
        assertEquals(listOf("hello", "listen"), texts.filter { it != "body_log" }.take(2))
    }
    @Test fun `one tap ends a long wait for the connection`() {
        World.wifi = false
        tap(); waitFor("the microphone") { World.mics.isNotEmpty() }; Thread.sleep(800)
        tap(); Thread.sleep(500)
        assertEquals(Phase.Idle, puck.phase.value); assertTrue(World.mics.isEmpty()); assertEquals(0, World.wifiHeld); assertEquals("", puck.said.value)
    }
    @Test fun `no server - the microphone goes off, and they are told`() {
        World.wifi = false
        tap(); waitFor("an end", 12_000) { puck.phase.value == Phase.Error }
        Thread.sleep(100); assertTrue(World.mics.isEmpty()); assertTrue(puck.said.value.isNotEmpty())
    }
    @Test fun `a watch with no Opus encoder - they are told so, not that something went wrong, and nothing stays on`() {
        World.noOpus = true   // as the Wear OS 3 emulator is
        tap(); waitFor("told") { puck.phase.value == Phase.Error }
        assertEquals(PuckClient.NO_OPUS, puck.said.value)
        Thread.sleep(1500); World.say(state())
        assertEquals("still saying so once the server has answered", PuckClient.NO_OPUS, puck.said.value)
        assertEquals(Phase.Error, puck.phase.value); assertTrue(World.mics.isEmpty())
    }
    @Test fun `nothing said and the server hangs up - that isn't a lost connection`() {
        startTalking(); Thread.sleep(2300); server.ws!!.close(1000, ""); Thread.sleep(700)
        assertEquals(Phase.Idle, puck.phase.value); assertEquals("", puck.said.value); assertTrue(World.mics.isEmpty())
    }
    @Test fun `a follow-up tapped as the server hangs up gets a connection of its own`() {
        startTalking(); server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"stop"}""")
        waitFor("idle") { puck.phase.value == Phase.Idle }; Thread.sleep(200)
        server.ws!!.close(1000, ""); tap()
        Thread.sleep(900); World.say(state())
        assertTrue(puck.phase.value == Phase.Listening && World.mics.size == 1 && World.wifiHeld == 1 || puck.said.value.isNotEmpty() && World.mics.isEmpty())
    }
    @Test fun `the microphone stops giving sound - they are told`() {
        startTalking(); Thread.sleep(300)
        (World.mics.first() as android.media.AudioRecord).stop()     // the audio system restarted, or a call took it
        Thread.sleep(1500); World.say(state())
        assertNotEquals("the screen still says Listening with no microphone", Phase.Listening, puck.phase.value)
    }
    @Test fun `quiet is quiet - three taps in every phase`() {
        for (phase in listOf(Phase.Listening, Phase.Thinking, Phase.Speaking)) {
            startTalking(); Thread.sleep(200)
            if (phase != Phase.Listening) { server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"stt","text":"x"}""") }
            if (phase == Phase.Speaking) { server.say("""{"type":"tts","state":"sentence_start","text":"a"}"""); server.voice(20) }
            waitFor("$phase") { puck.phase.value == phase }
            if (phase == Phase.Speaking) waitFor("the speaker") { World.tracks.isNotEmpty() }
            puck.hush("three taps"); Thread.sleep(700)
            World.say("after quiet in $phase: ${state()}")
            assertEquals(Phase.Idle, puck.phase.value); assertTrue(World.mics.isEmpty()); assertTrue(World.tracks.isEmpty()); assertEquals(0, World.wifiHeld)
        }
    }

    // ---- lab entries ----
    private fun felt() = World.log.toList().count { it.endsWith("nudge") }
    private fun listens() = server.got.map(::JSONObject).filter { it.getString("type") == "listen" && it.getString("state") == "start" }
    private fun startEntry() {
        startTalking()
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"stt","text":"start a lab entry"}"""); server.say("""{"type":"note","state":"open"}""")
        server.say("""{"type":"tts","state":"sentence_start","text":"Go ahead, I'm writing."}"""); server.voice(12)
        waitFor("the speaker") { World.tracks.isNotEmpty() && World.mics.isEmpty() }
        server.say("""{"type":"tts","state":"stop","listening":true}""")
    }
    @Test fun `go ahead, it says, and listens by itself, once it has finished talking`() {
        startEntry()
        waitFor("listening again") { puck.phase.value == Phase.Listening && World.mics.size == 1 && listens().size > 1 }
        assertEquals(PuckClient.Note.Open, puck.note.value); assertEquals(2, listens().size); assertEquals(1, server.sockets)
        val on = World.log.indexOfLast { it.contains("MIC ON") }; assertTrue("into its own voice", World.log.indexOfLast { it.contains("SPEAKER OFF") } < on)
        // (waited for, not slept: 400 ms held fewer than four frames on a slow machine -- the public CI, 2026-12-22)
        val before = server.frames; waitFor("what they say arrives") { server.frames > before + 3 }
        server.say("""{"type":"stt","text":"Plated the orchid explants."}"""); Thread.sleep(100)
        assertEquals("each piece written doesn't end it", Phase.Listening, puck.phase.value); assertEquals("Plated the orchid explants.", puck.heard.value)
        tap(); waitFor("done") { server.got.last().contains("\"stop\"") }; assertTrue(World.mics.isEmpty())
        server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"note","state":"saved"}""")
        server.say("""{"type":"tts","state":"sentence_start","text":"Saved to your notebook."}"""); server.voice(3); server.say("""{"type":"tts","state":"stop"}""")
        waitFor("idle") { puck.phase.value == Phase.Idle }; Thread.sleep(300)
        assertEquals(PuckClient.Note.None, puck.note.value); assertEquals("Saved to your notebook.", puck.said.value); assertTrue(World.mics.isEmpty())
    }
    @Test fun `after any other answer the microphone stays off`() {
        startTalking(); server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"tts","state":"sentence_start","text":"a"}"""); server.voice(3)
        server.say("""{"type":"tts","state":"stop"}"""); waitFor("idle") { puck.phase.value == Phase.Idle }; Thread.sleep(500)
        assertTrue(World.mics.isEmpty()); assertEquals(1, listens().size)
    }
    @Test fun `a call in the middle of an entry - it is waiting when they are back, silently, and one touch goes on`() {
        startEntry(); waitFor("listening") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }
        puck.hush("out of sight", finish = true)        // the call's screen covers Puck's: MainActivity.onStop
        Thread.sleep(500); World.say(state())
        assertEquals(Phase.Idle, puck.phase.value); assertTrue(World.mics.isEmpty()); assertEquals(0, World.wifiHeld)
        assertEquals("the server learns why", "out of sight", JSONObject(server.got.last()).getString("reason"))
        assertEquals(PuckClient.Note.Left, puck.note.value)
        val before = felt(); puck.seen(); puck.seen()      // onResume, and again
        assertEquals(before + 1, felt()); assertTrue(World.tracks.isEmpty())
        puck.goOn(); waitFor("listening") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }
        // (the screen says Listening a moment before the server has the words for it: asked for at once, the last
        // "listen" it had was still the first one, and this failed one run in a few, 2026-12-19)
        waitFor("the server hears it is a go-on") { listens().lastOrNull()?.optString("note") == "go on" }
        assertEquals(2, server.sockets)
        server.say("""{"type":"note","state":"open"}"""); waitFor("writing") { puck.note.value == PuckClient.Note.Open }
    }
    @Test fun `a call while puck says go ahead - the microphone stays off`() {
        startTalking(); server.say("""{"type":"tts","state":"start"}"""); server.say("""{"type":"note","state":"open"}""")
        server.say("""{"type":"tts","state":"sentence_start","text":"Go ahead"}"""); server.voice(8); waitFor("the speaker") { World.tracks.isNotEmpty() }
        server.say("""{"type":"tts","state":"stop","listening":true}"""); Thread.sleep(60)
        puck.hush("out of sight", finish = true); Thread.sleep(1200)
        assertEquals(Phase.Idle, puck.phase.value); assertTrue(World.mics.isEmpty()); assertEquals(0, World.wifiHeld)
    }
    @Test fun `left lying, it is saved, and the screen says so without a sound`() {
        startEntry(); waitFor("listening") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }; Thread.sleep(2100)
        server.say("""{"type":"note","state":"saved"}"""); server.ws!!.close(1000, "")
        waitFor("idle") { puck.phase.value == Phase.Idle }; Thread.sleep(500)
        assertEquals("Saved to your notebook.", puck.said.value); assertEquals(PuckClient.Note.None, puck.note.value); assertTrue(World.tracks.isEmpty())
    }
    @Test fun `the server goes down while they dictate - they feel it, and can go on`() {
        startEntry(); waitFor("listening") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }; Thread.sleep(2100)
        val before = felt(); server.ws!!.close(1001, "restarting")
        waitFor("an end") { puck.phase.value == Phase.Error }; Thread.sleep(100)
        assertEquals("Puck is restarting: tap again in a moment.", puck.said.value); assertEquals(PuckClient.Note.Left, puck.note.value); assertTrue(felt() > before); assertTrue(World.mics.isEmpty())
    }
    // 2026-12-26: a fix approved, a tap ten seconds later, and "Lost the connection.": had the fix gone wrong?
    @Test fun `while Puck restarts a tap is told so - and no longer once it is back, or has had its time`() {
        fun gone(code: Int) { startTalking(); answered(); server.ws!!.close(code, ""); Thread.sleep(500); server.http.shutdown() }
        fun told(): String { tap(); waitFor("told") { puck.phase.value == Phase.Error }; return puck.said.value }
        gone(1001)
        assertEquals("Puck is restarting: tap again in a moment.", told())
        server = Server(PORT)
        gone(1000)   // (it was back, and this is another matter)
        assertEquals("Can't reach Puck's server.", told())
        server = Server(PORT); puck.restartMs = 100
        gone(1001)
        assertEquals("Can't reach Puck's server.", told())
    }
    // Android 17 asks whether Puck may reach the home network. Declined, and with no way from away, all it said was that it couldn't.
    @Test fun `not allowed to reach anything at home - the screen says what is missing`() {
        World.denied.add("android.permission.ACCESS_LOCAL_NETWORK")
        try {
            tap(); waitFor("told") { puck.phase.value == Phase.Error }
            assertEquals(PuckClient.NOT_ALLOWED_HOME, puck.said.value)
        } finally { World.denied.remove("android.permission.ACCESS_LOCAL_NETWORK") }
        tap(); waitFor("there again") { server.ws != null }
    }
    @Test fun `the server knows of one that was cut off`() {
        startTalking(); server.say("""{"type":"note","state":"left"}"""); waitFor("known") { puck.note.value == PuckClient.Note.Left }
        server.say("""{"type":"note","state":"none"}"""); waitFor("not any more") { puck.note.value == PuckClient.Note.None }
    }
}
