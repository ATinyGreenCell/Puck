package net.puck.watch

import android.net.ConnectivityManager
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
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList

/** Nothing is up at the tap, neither Wi-Fi nor the phone, and then one of them comes. The phone's link was looked for once, at
 *  the tap: one that came up a moment later was no use to it, and after eight seconds it said "No Wi-Fi, and no phone nearby."
 *  (seen on a virtual watch, 2026-12-26). Now it is waited for, as long as the Wi-Fi is. */
class PhoneLinkTest {
    private val home = MockWebServer()
    private val away = MockWebServer()
    private val ca = HeldCertificate.Builder().certificateAuthority(0).build()
    private val cert = HeldCertificate.Builder().signedBy(ca).addSubjectAlternativeName("localhost").build()
    private val asked = CopyOnWriteArrayList<String>()
    private lateinit var c: FakeContext
    private lateinit var puck: PuckClient
    private val cm get() = c.getSystemService(ConnectivityManager::class.java)

    private inner class Answers(private val where: String, private val url: () -> String) : Dispatcher() {
        override fun dispatch(request: RecordedRequest): MockResponse = if (request.path!!.contains("ota")) {
            asked += where
            MockResponse().setBody("""{"websocket":{"url":"${url()}/xiaozhi/v1/","token":"t"}}""")
        } else MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) { if (JSONObject(text).getString("type") == "hello") webSocket.send("""{"type":"hello"}""") }
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { webSocket.close(1000, null) }
        })
    }

    @Before fun up() {
        World.reset(); World.watching = 0
        c = FakeContext(Files.createTempDirectory("puck").toFile())
        home.dispatcher = Answers("home") { "ws://127.0.0.1:${home.port}" }; home.start()
        away.useHttps(HandshakeCertificates.Builder().heldCertificate(cert, ca.certificate).build().sslSocketFactory(), false)
        away.dispatcher = Answers("away") { "wss://localhost:${away.port}" }; away.start()
        c.getSharedPreferences("puck", 0).edit().putString("key", "0123456789abcdef".repeat(4)).putBoolean("paired", true).commit()
        puck = PuckClient(c, home = "127.0.0.1:${home.port}", away = "https://localhost:${away.port}")
        val trusting = HandshakeCertificates.Builder().addTrustedCertificate(ca.certificate).build()
        PuckClient::class.java.getDeclaredField("http").apply { isAccessible = true }.let { f ->   // (the stand-in's certificate)
            f.set(puck, (f.get(puck) as okhttp3.OkHttpClient).newBuilder().sslSocketFactory(trusting.sslSocketFactory(), trusting.trustManager).build())
        }
        World.wifi = false
    }
    @After fun down() {
        puck.close(); Thread.sleep(50)
        runCatching { home.shutdown() }; runCatching { away.shutdown() }
        World.reset()
    }
    private fun waitFor(what: String, ms: Long = 3000, ok: () -> Boolean) {
        val end = System.nanoTime() + ms * 1_000_000
        while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what (phase ${puck.phase.value}, '${puck.said.value}', asked $asked, watching ${World.watching})"); Thread.sleep(3) }
    }
    private fun listening() = puck.phase.value == Phase.Listening && World.mics.isNotEmpty()

    @Test fun `it comes up two seconds after the tap - a conversation from away, at once`() {
        puck.tap(); Thread.sleep(2000)
        assertEquals("still connecting, and what they say is kept", Phase.Connecting, puck.phase.value); assertEquals(1, World.mics.size); assertEquals(1, World.watching)
        cm.phoneComes()
        waitFor("a conversation") { listening() }   // (long before the eight seconds are over)
        assertEquals(listOf("away"), asked.toList()); assertEquals("nothing goes on watching", 0, World.watching)
    }

    @Test fun `it comes up in the very first moment`() {
        puck.tap(); Thread.sleep(150); cm.phoneComes()
        waitFor("a conversation") { listening() }
        assertEquals(listOf("away"), asked.toList()); assertEquals(0, World.watching)
    }

    @Test fun `the Wi-Fi comes instead - that is taken, and the phone isn't waited for`() {
        World.wifi = true; World.wifiDelayMs = 2000
        puck.tap(); Thread.sleep(1500); assertEquals(1, World.watching)
        waitFor("a conversation") { listening() }
        waitFor("nothing goes on watching") { World.watching == 0 }
        assertEquals("home", asked.first())
    }

    @Test fun `the Wi-Fi comes and Puck isn't there - said once it has been looked for, not after eight seconds`() {
        World.wifi = true; World.wifiDelayMs = 1500; home.shutdown(); away.shutdown()
        val since = System.nanoTime()
        puck.tap(); waitFor("told", 9000) { puck.phase.value == Phase.Error }
        val ms = (System.nanoTime() - since) / 1_000_000
        assertEquals("Can't reach Puck's server.", puck.said.value); assertEquals(0, World.watching)
        assertTrue("$ms ms", ms < 6000)   // (1.5 s for the Wi-Fi, 3 for the look: Finder.DISCOVER_MS)
    }

    @Test fun `neither comes - they are told after eight seconds, as ever`() {
        val since = System.nanoTime()
        puck.tap(); waitFor("told", 12_000) { puck.phase.value == Phase.Error }
        val ms = (System.nanoTime() - since) / 1_000_000
        assertEquals("No Wi-Fi, and no phone nearby.", puck.said.value); assertTrue("$ms ms", ms in 7500..9900); assertEquals(0, World.watching)
        assertEquals(emptyList<String>(), asked.toList())
    }

    @Test fun `one tap ends the wait, and nothing is left behind`() {
        puck.tap(); Thread.sleep(1500); assertEquals(1, World.watching)
        puck.tap(); Thread.sleep(400)
        assertEquals(Phase.Idle, puck.phase.value); assertEquals(0, World.watching); assertEquals(0, World.wifiHeld)
        cm.phoneComes(); Thread.sleep(300)
        assertEquals("nobody asked any more", emptyList<String>(), asked.toList())
    }

    @Test fun `with the phone there from the start nothing is waited for`() {
        World.phone = true
        puck.tap(); waitFor("a conversation") { listening() }
        assertEquals(0, World.watching); assertEquals(listOf("away"), asked.toList())
    }
}
