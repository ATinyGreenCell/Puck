package net.puck.watch

import android.net.LinkAddress
import android.net.LinkProperties
import android.net.nsd.NsdManager
import fakes.FakeContext
import fakes.World
import kotlinx.coroutines.runBlocking
import net.puck.watch.PuckClient.Phase
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import okio.ByteString
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.net.InetAddress
import java.nio.file.Files
import java.util.concurrent.TimeUnit
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** Puck looked for on the Wi-Fi (Find.kt), and where that may lead (PuckClient): a paired watch's cache, never proof. */
class FindTest {
    /** A Puck server on this machine. [key]: signs its answers with that watch key, as ours does once paired; null: a
     *  stranger's, or a neighbour's Puck, which can't. [slowMs]: how long its answer takes. [wsHost]: how it names itself
     *  in its answer; [bind], [port]: where it listens; [onAsked]: what happens as it is asked. */
    class Home(private val key: String?, private val slowMs: Long = 0, private val wsHost: String = "127.0.0.1",
               bind: String = "127.0.0.1", port: Int = 0, private val onAsked: () -> Unit = {}) {
        val http = MockWebServer()
        @Volatile var asked = 0
        @Volatile var sockets = 0
        val address get() = "127.0.0.1:${http.port}"
        init {
            http.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse = if (request.path!!.contains("ota")) {
                    asked++
                    onAsked()
                    val body = """{"websocket":{"url":"ws://$wsHost:${http.port}/xiaozhi/v1/","token":"t"}}"""
                    MockResponse().setBody(body).apply {
                        if (key != null) setHeader("X-Puck-Sig", sign(key, request.getHeader("X-Puck-Nonce")!!, body))
                        if (slowMs > 0) setHeadersDelay(slowMs, TimeUnit.MILLISECONDS)
                    }
                } else MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) { sockets++ }
                    override fun onMessage(webSocket: WebSocket, text: String) {
                        if (JSONObject(text).getString("type") == "hello") webSocket.send("""{"type":"hello"}""")
                    }
                    override fun onMessage(webSocket: WebSocket, bytes: ByteString) {}
                    override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { webSocket.close(1000, null) }
                })
            }
            http.start(InetAddress.getByName(bind), port)
        }
    }

    private val key = "0123456789abcdef".repeat(4)
    private lateinit var c: FakeContext
    private val servers = mutableListOf<Home>()
    private var puck: PuckClient? = null

    @Before fun up() {
        World.reset()
        c = FakeContext(Files.createTempDirectory("puck").toFile())
        World.link = LinkProperties(listOf(LinkAddress(InetAddress.getByName("127.0.0.1"), 8)))   // the Wi-Fi, here
    }
    @After fun down() { puck?.close(); Thread.sleep(50); servers.forEach { runCatching { it.http.shutdown() } }; World.reset() }

    private fun home(key: String?, slowMs: Long = 0) = Home(key, slowMs).also { servers += it }
    private fun prefs() = c.getSharedPreferences("puck", 0)
    private fun watch(set: String, paired: Boolean): PuckClient {
        prefs().edit().putString("key", key).putBoolean("paired", paired).commit()
        return PuckClient(c, home = set, away = "https://127.0.0.1:${PORT - 1}").also { puck = it }   // away: nothing there
    }
    private fun waitFor(what: String, ms: Long = 10_000, ok: () -> Boolean) {
        val end = System.nanoTime() + ms * 1_000_000
        while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what (${puck?.phase?.value}, '${puck?.said?.value}'; ${NsdManager.log})"); Thread.sleep(5) }
    }
    private fun ad(name: String, h: Home, id: String, resolveMs: Long = 5) = NsdManager.Ad(name, "127.0.0.1", h.http.port, id, 0, resolveMs)
    private fun found() = prefs().getString(PuckClient.FOUND_HOME, null)
    private val nowhere = "127.0.0.1:1"   // an address that leads nowhere: the server moved, or is restarting

    // ---- a paired watch follows its Puck; an unpaired one goes nowhere it wasn't set up for ----

    @Test fun `unpaired, it never looks, and never goes where a look found Puck before`() {
        val neighbour = home(null)
        NsdManager.ads += ad("Puck 0123", neighbour, "0123456789ab")
        prefs().edit().putString(PuckClient.FOUND_HOME, neighbour.address).putString(PuckClient.FOUND_ID, "0123456789ab").commit()   // kept by 1.6.16
        val p = watch(nowhere, paired = false)
        p.tap(); Thread.sleep(200)
        waitFor("an end") { p.phase.value == Phase.Error }
        assertEquals("Can't reach Puck's server.", p.said.value)
        assertEquals("looked on the network", 0, NsdManager.discoveries.get())
        assertEquals("asked an address it wasn't set up with", 0, neighbour.asked)
    }

    @Test fun `paired, when the address set up leads nowhere, a look finds Puck by its signed answer, and goes there`() {
        val neighbour = home(null)
        val own = home(key)
        NsdManager.ads += ad("Puck 0123", neighbour, "0123456789ab")   // found first
        NsdManager.ads += NsdManager.Ad("Puck c0ff", "127.0.0.1", own.http.port, "c0ffee123456", 60, 5)
        val p = watch(nowhere, paired = true)
        p.tap()
        waitFor("talking to its own Puck") { own.sockets > 0 }
        assertEquals(own.address, found())
        assertEquals("c0ffee123456", prefs().getString(PuckClient.FOUND_ID, null))
        assertEquals("the neighbour's Puck got a question, and nothing more", 0, neighbour.sockets)
    }

    @Test fun `paired, a look that finds only other Pucks keeps nothing, and goes nowhere`() {
        val neighbour = home(null)
        NsdManager.ads += ad("Puck c0ff", neighbour, "c0ffee123456")   // even with the very id it remembers: copied
        prefs().edit().putString(PuckClient.FOUND_ID, "c0ffee123456").commit()
        val p = watch(nowhere, paired = true)
        p.tap(); Thread.sleep(200)
        waitFor("an end") { p.phase.value == Phase.Error }
        Thread.sleep(300)
        assertTrue("it looked", NsdManager.discoveries.get() > 0)
        assertNull("kept a stranger: ${found()}", found())
        assertEquals(0, neighbour.sockets)
    }

    @Test fun `paired, where a look found Puck is forgotten at its first failure, and the address set up is used again`() {
        val own = home(key, slowMs = 900)   // the address set up: there again, and slow to answer
        prefs().edit().putString(PuckClient.FOUND_HOME, nowhere).commit()   // where it was found, and isn't any more
        val p = watch(own.address, paired = true)
        p.tap()
        waitFor("talking at the address set up") { own.sockets > 0 }
        assertNull("still kept: ${found()}", found())
    }

    @Test fun `paired, the look goes on when the question is over, and the next question goes where it found Puck`() {
        val own = home(key)
        NsdManager.ads += NsdManager.Ad("Puck c0ff", "127.0.0.1", own.http.port, "c0ffee123456", 0, 1200)   // slow to resolve
        val p = watch(nowhere, paired = true)
        p.tap(); Thread.sleep(400)
        p.hush("three taps")   // (as away answering first ends the home attempt)
        waitFor("what the look found kept", 6000) { found() == own.address }
        Thread.sleep(3500)   // past the error's 3 s on the screen, if there was one
        p.tap()
        waitFor("the next question there") { own.sockets > 0 }
    }

    @Test fun `only an address on the watch's own Wi-Fi is ever asked`() {
        val wifi = listOf(InetAddress.getByName("192.168.1.20") to 24)
        assertTrue(Finder.onWifi("192.168.1.77:8000", wifi))
        assertFalse("another network", Finder.onWifi("10.0.0.5:8000", wifi))
        assertFalse("a VPN's", Finder.onWifi("100.101.102.103:8000", wifi))
        assertFalse("the watch itself, by its loopback", Finder.onWifi("127.0.0.1:8000", wifi))
        assertFalse("everyone", Finder.onWifi("224.0.0.251:8000", wifi))
        assertFalse("any", Finder.onWifi("0.0.0.0:8000", wifi))
        assertFalse("a name", Finder.onWifi("puck.local:8000", wifi))
        assertFalse("its addresses not known", Finder.onWifi("192.168.1.77:8000", emptyList()))
        assertTrue("loopback only where the Wi-Fi is (a test)", Finder.onWifi("127.0.0.1:8000", listOf(InetAddress.getByName("127.0.0.1") to 8)))
    }

    // ---- the look itself (Finder) ----

    private fun look(hint: String, sdk: Int, timeoutMs: Long = 4000) =
        runBlocking { Finder(c, sdk).look(hint, android.net.Network(), timeoutMs) { it } }

    @Test fun `a service reported after the look is over is dropped, and nothing is thrown on Android's thread`() {
        NsdManager.ads += NsdManager.Ad("Puck c0ff", "192.168.1.42", 8000, "c0ffee123456")
        NsdManager.lateAfterStop = NsdManager.Ad("Puck 0123", "192.168.1.77", 8000, "0123456789ab")
        assertEquals("192.168.1.42", look("c0ffee123456", 37)?.host)
        Thread.sleep(300)
        assertTrue("reported late: ${NsdManager.log}", NsdManager.log.any { it.contains("after the stop") })
        assertTrue("thrown on Android's thread: ${NsdManager.thrown}", NsdManager.thrown.isEmpty())
    }

    @Test fun `the instance named after the id last answered for is resolved first`() {
        NsdManager.oneResolveAtATime = true   // before Android 14
        NsdManager.ads += NsdManager.Ad("Puck dead", "192.168.1.50", 8000, "deaddeaddead", 0, -1)   // gone: never resolves
        NsdManager.ads += NsdManager.Ad("Puck c0ff", "192.168.1.42", 8000, "c0ffee123456", 50, 5)
        assertEquals("c0ffee123456", look("c0ffee123456", 33)?.id)
    }

    @Test fun `before Android 14 a resolve that never answers is left behind with its client, and the next goes to a fresh one`() {
        NsdManager.oneResolveAtATime = true   // one at a time for each client, and none can be stopped
        NsdManager.ads += NsdManager.Ad("Puck dead", "192.168.1.50", 8000, "deaddeaddead", 0, -1)
        NsdManager.ads += NsdManager.Ad("Puck c0ff", "192.168.1.42", 8000, "c0ffee123456", 50, 5)
        assertEquals("c0ffee123456", look("", 33, timeoutMs = 5000)?.id)
        assertFalse("${NsdManager.log}", NsdManager.log.any { it.contains("FAILURE_ALREADY_ACTIVE") })
        assertEquals("a fresh client", 1, World.contexts)
    }

    @Test fun `before Android 14 a later look still finds Puck when an earlier one left a resolve under way`() {
        NsdManager.oneResolveAtATime = true
        NsdManager.ads += NsdManager.Ad("Puck dead", "192.168.1.50", 8000, "deaddeaddead", 0, -1)
        assertNull(look("", 33, timeoutMs = 1500))   // over before its resolve was given up on: still under way
        NsdManager.ads.clear()
        NsdManager.ads += NsdManager.Ad("Puck c0ff", "192.168.1.42", 8000, "c0ffee123456", 0, 5)
        assertEquals("c0ffee123456", look("c0ffee123456", 33, timeoutMs = 4000)?.id)
    }

    @Test fun `from Android 14 a resolve still under way when the look ends is stopped`() {
        NsdManager.ads += NsdManager.Ad("Puck slow", "192.168.1.50", 8000, "deaddeaddead", 0, 60_000)
        assertNull(look("", 37, timeoutMs = 1000))
        Thread.sleep(200)
        assertEquals("stopped: ${NsdManager.log}", 1, NsdManager.stopped.get())
        assertEquals(0, NsdManager.resolving.get())
    }

    @Test fun `paired, a found Puck that takes the question and never answers holds up none of the others`() {
        val own = home(key)
        val tarpit = MockWebServer().apply {
            dispatcher = object : Dispatcher() { override fun dispatch(request: RecordedRequest) = MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE) }
            start(InetAddress.getByName("127.0.0.1"), 0)
        }
        try {
            NsdManager.ads += NsdManager.Ad("Puck c0ff", "127.0.0.1", tarpit.port, "c0ffee123456", 0, 5)       // our Puck's name, copied
            NsdManager.ads += NsdManager.Ad("Puck c0ff (2)", "127.0.0.1", own.http.port, "c0ffee123456", 60, 5)   // ours, renamed by it
            prefs().edit().putString(PuckClient.FOUND_ID, "c0ffee123456").commit()
            val p = watch(nowhere, paired = true)
            val t0 = System.nanoTime()
            p.tap()
            waitFor("talking to its own Puck", 6000) { own.sockets > 0 }
            assertEquals(own.address, found())
            assertTrue("${(System.nanoTime() - t0) / 1_000_000} ms", System.nanoTime() - t0 < 4_000_000_000L)
        } finally { tarpit.shutdown() }
    }

    @Test fun `unpaired, an answer from off the watch's Wi-Fi isn't believed, even at the name it was set up with`() {
        World.link = LinkProperties(listOf(LinkAddress(InetAddress.getByName("10.0.0.5"), 24)))   // a cafe's Wi-Fi
        val stranger = home(null)
        World.names["puck.lab"] = listOf("127.0.0.1")   // and the name leads off it
        val p = watch("puck.lab:${stranger.http.port}", paired = false)
        p.tap(); Thread.sleep(200)
        waitFor("an end") { p.phase.value == Phase.Error }
        assertEquals("asked", 1, stranger.asked)
        assertEquals("and believed", 0, stranger.sockets)
    }

    @Test fun `set up by name, the voice goes to the address that answered, not where the name leads next`() {
        World.names["puck.lab"] = listOf("127.0.0.1")
        val own = Home(null, wsHost = "puck.lab", onAsked = { World.names["puck.lab"] = listOf("127.0.0.2") }).also { servers += it }
        val other = Home(null, bind = "127.0.0.2", port = own.http.port).also { servers += it }
        val p = watch("puck.lab:${own.http.port}", paired = false)
        p.tap()
        waitFor("a voice channel") { own.sockets + other.sockets > 0 }
        Thread.sleep(300)
        assertEquals("the address that answered", 1, own.sockets)
        assertEquals("where the name led next", 0, other.sockets)
    }

    @Test fun `from Android 14 a resolve given up on is stopped, and the next one tried`() {
        NsdManager.ads += NsdManager.Ad("Puck dead", "192.168.1.50", 8000, "deaddeaddead", 0, -1)
        NsdManager.ads += NsdManager.Ad("Puck c0ff", "192.168.1.42", 8000, "c0ffee123456", 50, 5)
        assertEquals("c0ffee123456", look("", 37, timeoutMs = 5000)?.id)
        assertEquals("stopped: ${NsdManager.log}", 1, NsdManager.stopped.get())
    }

    companion object {
        fun sign(key: String, nonce: String, body: String): String {
            val mac = Mac.getInstance("HmacSHA256")
            mac.init(SecretKeySpec(key.chunked(2).map { it.toInt(16).toByte() }.toByteArray(), "HmacSHA256"))
            return mac.doFinal("nonce:$nonce\n$body".toByteArray()).joinToString("") { "%02x".format(it) }
        }
    }
}
