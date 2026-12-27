package net.puck.watch

import android.net.ConnectivityManager
import android.net.LinkAddress
import android.net.LinkProperties
import android.net.Network
import fakes.FakeContext
import fakes.World
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import net.puck.watch.PuckClient.Phase
import okhttp3.ConnectionPool
import okhttp3.OkHttpClient
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.net.InetAddress
import java.nio.file.Files
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** The way to Puck, got ready before the tap that takes it: for how long it is good, and how often one is made. */
class ReadyTest {
    @Volatile private var at = 5_000_000L
    private val ready = Ready { at }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val way = PuckClient.Way(OkHttpClient(), Network(), wifi = false, away = true, ahead = true) to ServerCheck.Voice("wss://puck/", "t")
    private val made = AtomicInteger()
    private fun look(find: suspend () -> Pair<PuckClient.Way, ServerCheck.Voice>? = { way }) = ready.look(scope) { made.incrementAndGet(); find() }
    private fun taken() = ready.take().coming?.let { runBlocking { it.await() } }
    private fun coming() = Ready::class.java.getDeclaredField("coming").apply { isAccessible = true }.get(ready) as Deferred<*>?
    /** What was begun is done. (Only that: nothing here waits for a while and hopes.) */
    private fun settle() = runBlocking { withTimeout(5000) { coming()?.join() } }
    /** One that hangs until it is ended, once it has begun. */
    private fun hanging(): CompletableDeferred<Unit> {
        val begun = CompletableDeferred<Unit>(); val ended = CompletableDeferred<Unit>()
        look { begun.complete(Unit); try { awaitCancellation() } finally { ended.complete(Unit) } }
        runBlocking { withTimeout(5000) { begun.await() } }
        return ended
    }
    private fun ended(it: CompletableDeferred<Unit>) = runBlocking { withTimeoutOrNull(2000) { it.await() } } != null
    /** One with a connection of its own, which is there: how many of them are still open. */
    private fun connected(): () -> Int {
        val pool = ConnectionPool(1, 1, TimeUnit.HOURS)
        val http = OkHttpClient.Builder().connectionPool(pool).socketFactory(Network().socketFactory).build()
        http.newCall(okhttp3.Request.Builder().url(puck.url("/")).build()).execute().use { it.body!!.string() }
        look { PuckClient.Way(http, Network(), wifi = false, away = true, ahead = true) to way.second }; settle()
        assertEquals(1, pool.connectionCount())
        return pool::connectionCount
    }
    private fun closes(open: () -> Int): Boolean { val end = System.nanoTime() + 2_000_000_000; while (open() > 0) { if (System.nanoTime() > end) return false; Thread.sleep(2) }; return true }
    private val puck by lazy { MockWebServer().apply { dispatcher = object : Dispatcher() { override fun dispatch(request: RecordedRequest) = MockResponse().setBody("ok") }; start(InetAddress.getByName("127.0.0.1"), 0) } }
    @Before fun up() = World.reset()
    @After fun down() { scope.cancel(); puck.shutdown() }

    @Test fun `one is made, and one tap takes it`() {
        assertNull("nothing was got ready", ready.take().coming)
        look()
        assertSame(way.first, taken()!!.way); assertNull("it is that tap's alone", ready.take().coming)
        look(); assertNotNull("the next is made at once after a tap", taken()); assertEquals(2, made.get())
    }

    @Test fun `it is good for a minute from when it was begun, whenever it came`() {
        val gate = CompletableDeferred<Unit>()
        look { gate.await(); way }; at += Ready.KEEP_MS - 1; gate.complete(Unit)
        assertEquals(at - (Ready.KEEP_MS - 1), taken()!!.since)
        // The watch slept in the middle of it, and the answer was there as it woke.
        val late = CompletableDeferred<Unit>()
        look { late.await(); way }; at += Ready.KEEP_MS; late.complete(Unit); settle()
        assertNull("too old, however late it came", ready.take().coming)
    }

    @Test fun `a second is only made when the first has been there for a while`() {
        look(); settle(); look(); at += Ready.AGAIN_MS - 1; look(); settle(); assertEquals(1, made.get())
        at += 1; look(); settle(); assertEquals(2, made.get())
        assertEquals("the newer one", at, taken()!!.since)
        assertTrue("the tile asks again within a minute, and finds it due", Ready.AGAIN_MS < Ready.KEEP_MS)
    }

    @Test fun `one that failed is tried again sooner, but not at once`() {
        look { null }; settle(); at += Ready.LIMIT_MS - 1; look(); settle(); assertEquals(1, made.get())
        at += 1; look { throw java.io.IOException("no route") }; settle(); look(); settle(); assertEquals(2, made.get())
        val it = ready.take().coming!!
        assertNull("a tap hears at once that there is none", runBlocking { it.await() })
        assertTrue(Ready.LIMIT_MS < Ready.AGAIN_MS)
    }

    @Test fun `one that hangs is given up for the next, and not before its time`() {
        val ended = hanging()
        at += Ready.LIMIT_MS - 1; look(); assertEquals(1, made.get()); assertFalse(ended.isCompleted)
        at += 1; look(); settle(); assertEquals(2, made.get()); assertTrue("the one that hung is over", ended(ended))
        assertNotNull(taken())
    }

    @Test fun `one that hangs, and is too old for the tap that comes, is over with it`() {
        val ended = hanging(); at += Ready.KEEP_MS
        assertNull(ready.take().coming); assertTrue(ended(ended))
    }

    @Test fun `a connection that no tap takes any more is closed`() {
        connected().let { at += Ready.AGAIN_MS; look(); settle(); assertTrue("for the next one", closes(it)); ready.take() }
        connected().let { at += Ready.KEEP_MS; assertNull(ready.take().coming); assertTrue("too old for the tap", closes(it)) }
        connected().let { ready.drop(); assertTrue("Puck is off", closes(it)) }
        connected().let { val its = ready.take().coming!!; Thread.sleep(50); assertEquals("a tap has it", 1, it()); Ready.letGo(its); assertTrue("...and it was no good", closes(it)) }
        // (Puck is switched off on the screen's own thread, and Android stops an app that says goodbye to somebody from there.)
        assertTrue("never by whoever says so", World.closers.size == 4 && Thread.currentThread() !in World.closers)
    }

    @Test fun `a tap hears how many were made since the one before, whether it takes one or not`() {
        repeat(4) { look(); settle(); at += Ready.KEEP_MS }
        ready.take().let { assertNull("too late for the fourth", it.coming); assertEquals(4, it.times) }
        look(); ready.take().let { assertNotNull(it.coming); assertEquals(1, it.times) }
        assertEquals(0, ready.take().times)
    }

    @Test fun `made for nobody again and again, it stops until there is a tap`() {
        repeat(Ready.MOST - 1) { look(); at += Ready.KEEP_MS }
        val last = connected(); at += Ready.KEEP_MS; val were = made.get()
        repeat(30) { look(); at += Ready.KEEP_MS }
        assertEquals("no more of them", were, made.get()); assertTrue("and nothing of the last one is left", closes(last))
        assertEquals(Ready.MOST, ready.take().times)
        look(); assertNotNull("they use Puck again: at once", taken())
    }

    @Test fun `Puck is off - what was got ready is gone, and what was on its way ends`() {
        val ended = hanging()
        ready.drop(); assertTrue(ended(ended)); assertNull(ready.take().coming)
        look(); assertNotNull("on again: at once", taken())
    }
}

/** The app's own client with it: the service's, which gets the way ready, and Puck's screen's, which takes it at the tap. Against
 *  stand-ins for Puck at home and from away that can hang, refuse, close, and come back as another that has forgotten all. */
class ReadyClientTest {
    private val ca = HeldCertificate.Builder().certificateAuthority(0).build()
    private val cert = HeldCertificate.Builder().signedBy(ca).addSubjectAlternativeName("localhost").build()
    private val key = "0123456789abcdef".repeat(4)
    private class Check(val where: String, val body: JSONObject) { val ahead get() = body.optBoolean("ahead"); override fun toString() = where + if (ahead) " ahead" else "" }
    private val checks = CopyOnWriteArrayList<Check>()
    /** Voice channels asked for: where, and which request that was on its connection (1: the one after the check). */
    private val channels = CopyOnWriteArrayList<String>()
    /** ...and the number each came with (X-Puck-Try). */
    private val numbers = CopyOnWriteArrayList<String>()
    @Volatile private var checked = 200   // (how a check is answered: 200, or not at all well)
    @Volatile private var signs = true    // ...at home: with this watch's key
    private val hellos = CopyOnWriteArrayList<JSONObject>()
    private val open = CopyOnWriteArrayList<WebSocket>()
    /** What the next channels do, and how long the next checks take (then: as they should, at once). */
    private val next = ConcurrentLinkedQueue<String>()
    private val slow = ConcurrentLinkedQueue<Long>()

    private inner class Stand(private val where: String, port: Int = 0) : Dispatcher() {
        val http = MockWebServer()
        val address get() = (if (where == "home") "127.0.0.1:" else "https://localhost:") + http.port
        private val tokens = ConcurrentHashMap.newKeySet<String>().apply { if (where == "away") add("a") }   // (from away: for as long as the pairing lasts)
        init {
            if (where == "away") http.useHttps(HandshakeCertificates.Builder().heldCertificate(cert, ca.certificate).build().sslSocketFactory(), false)
            http.dispatcher = this
            // (On a port of its own by number, from the first one on: only then can another take its place there at once.)
            http.start(InetAddress.getByName("127.0.0.1"), if (port > 0) port else java.net.ServerSocket(0).use { it.localPort })
        }
        override fun dispatch(request: RecordedRequest): MockResponse {
            if (request.path!!.contains("ota")) {
                checks += Check(where, JSONObject(request.body.readUtf8()))
                if (checked != 200) return MockResponse().setResponseCode(checked)
                val token = if (where == "away") "a" else "h${checks.size}".also { tokens += it }
                val said = """{"websocket":{"url":"${if (where == "home") "ws://127.0.0.1" else "wss://localhost"}:${http.port}/xiaozhi/v1/","token":"$token"}}"""
                return MockResponse().setBody(said).setHeadersDelay(slow.poll() ?: 0, TimeUnit.MILLISECONDS).apply {
                    if (signs) request.getHeader("X-Puck-Nonce")?.let { setHeader("X-Puck-Sig", mac("nonce:$it\n$said")) }
                }
            }
            channels += "$where ${request.sequenceNumber}"; numbers += request.getHeader("X-Puck-Try")!!
            if (request.getHeader("Authorization")!!.removePrefix("Bearer ") !in tokens) return MockResponse().setResponseCode(401)
            val how = next.poll() ?: "answers"
            if (how == "hangs") return MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE)
            return MockResponse().setHeadersDelay(how.removePrefix("late ").toLongOrNull() ?: 0, TimeUnit.MILLISECONDS).withWebSocketUpgrade(object : WebSocketListener() {
                override fun onMessage(webSocket: WebSocket, text: String) {
                    val m = JSONObject(text)
                    if (m.getString("type") != "hello") return
                    hellos += m
                    if (how == "restarts") webSocket.close(1001, "restarting")
                    if (how == "answers" || how.startsWith("late")) { open += webSocket; webSocket.send("""{"type":"hello"}""") }   // ("mute": not a word)
                }
                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { open -= webSocket; webSocket.close(1000, null) }
                override fun onFailure(webSocket: WebSocket, t: Throwable, response: okhttp3.Response?) { open -= webSocket }
            })
        }
    }
    private fun mac(what: String): String = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(key.chunked(2).map { it.toInt(16).toByte() }.toByteArray(), "HmacSHA256")) }
        .doFinal(what.toByteArray()).joinToString("") { "%02x".format(it) }

    private lateinit var c: FakeContext
    private lateinit var home: Stand
    private lateinit var away: Stand
    private lateinit var service: PuckClient
    private lateinit var puck: PuckClient
    private val ready = Ready()
    private val cm get() = c.getSystemService(ConnectivityManager::class.java)
    private val prefs get() = c.getSharedPreferences("puck", 0)

    private fun client(ready: Ready? = null) = PuckClient(c, home = home.address, away = away.address, ready = ready).also { made ->
        val trusting = HandshakeCertificates.Builder().addTrustedCertificate(ca.certificate).build()
        PuckClient::class.java.getDeclaredField("http").apply { isAccessible = true }.let { f ->   // (the stand-in's certificate)
            f.set(made, (f.get(made) as OkHttpClient).newBuilder().sslSocketFactory(trusting.sslSocketFactory(), trusting.trustManager).build())
        }
    }

    @Before fun up() {
        World.reset(); World.watching = 0; World.wifi = false; World.phone = true
        c = FakeContext(Files.createTempDirectory("puck").toFile())
        home = Stand("home"); away = Stand("away")
        prefs.edit().putString("key", key).putBoolean("paired", true).putString(PuckClient.HOME_AS, "127.0.0.1").commit()   // (at home on this Wi-Fi before)
        service = client(); puck = client(ready)
        while (PuckService.soon.tryReceive().isSuccess) Unit   // (what other tests left asked)
    }
    @After fun down() {
        asks(null); shown(null)
        puck.close(); service.close(); Thread.sleep(50)
        runCatching { home.http.shutdown() }; runCatching { away.http.shutdown() }
        World.reset()
    }
    private fun waitFor(what: String, ms: Long = 3000, ok: () -> Boolean) {
        val end = System.nanoTime() + ms * 1_000_000
        while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what (phase ${puck.phase.value}, '${puck.said.value}', checks $checks, channels $channels, Wi-Fi held ${World.wifiHeld})"); Thread.sleep(2) }
    }
    private fun coming(of: Ready = ready) = Ready::class.java.getDeclaredField("coming").apply { isAccessible = true }.get(of) as Deferred<*>?
    private fun getReady() { getReadyKeeping(); checks.clear() }
    private fun getReadyKeeping() { val had = checks.size; service.getReady(ready) { true }; waitFor("the way got ready") { checks.size > had && coming()?.isCompleted == true } }
    /** How many requests are under way, a conversation's channel among them. (The clients on each network share this.) */
    private fun calls() = listOf(service, puck).sumOf { (PuckClient::class.java.getDeclaredField("http").apply { isAccessible = true }.get(it) as OkHttpClient).dispatcher.runningCallsCount() }
    /** Taps, and says after how many ms the conversation was there. Never an error on the screen on the way to it. */
    private fun talk(within: Long = 3000): Long {
        val since = System.nanoTime()
        puck.tap()
        waitFor("a conversation", within) { assertFalse("the screen says ${puck.said.value}", puck.phase.value == Phase.Error); puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }
        return (System.nanoTime() - since) / 1_000_000
    }
    private fun start() = hellos.last().getJSONObject("body").getJSONObject("start")
    /** Why the one that was got ready wasn't taken, as the hello has it for the server's log. */
    private fun why() = start().let { assertFalse("$it", it.has("ready_ms")); assertEquals(1, it.getInt("ready_times")); it.getString("ready_not") }
    private fun socket() = PuckClient::class.java.getDeclaredField("socket").apply { isAccessible = true }.get(puck) as WebSocket?
    private fun asks(by: PuckClient?) = PuckService::class.java.getDeclaredField("asks").apply { isAccessible = true }.set(null, by)
    private fun shown(by: PuckClient?) = MainActivity::class.java.getDeclaredField("made").apply { isAccessible = true }.set(null, by)
    /** Whether the printer alerts' check was asked for: only a conversation that was there and ended does that. */
    private fun askedSoon() = PuckService.soon.tryReceive().isSuccess
    private fun oneConversation() {
        Thread.sleep(250)
        assertEquals(Phase.Listening, puck.phase.value); assertEquals(1, World.mics.size); assertEquals("one channel is open, on Puck's side too", 1, open.size); assertFalse("nothing ended on the way", askedSoon())
    }

    @Test fun `the tap talks over the connection that was got ready - nothing is asked a second time, no Wi-Fi is woken`() {
        service.getReady(ready) { true }; waitFor("the way got ready") { coming()?.isCompleted == true }
        assertEquals("[away ahead]", checks.toString()); assertFalse("it uses no alert up", checks[0].body.has("alerts"))
        assertTrue("nobody has asked Puck anything yet", channels.isEmpty()); assertEquals(Phase.Idle, puck.phase.value); assertTrue(World.mics.isEmpty())
        checks.clear(); talk(); oneConversation()
        assertEquals("nothing more is asked", emptyList<Check>(), checks.toList()); assertEquals("on the very same connection", listOf("away 1"), channels.toList())
        assertEquals("phone", start().getString("over")); assertTrue("${start()}", start().getLong("ready_ms") in 0..3000); assertEquals(1, start().getInt("ready_times")); assertFalse(start().has("ready_not"))
        assertEquals("nobody asked for the Wi-Fi", 0, World.log.count { "Wi-Fi asked for" in it })
    }

    @Test fun `the tap comes while it is still on its way - it is waited for, not begun again`() {
        slow += 300L; service.getReady(ready) { true }; waitFor("asked") { checks.size == 1 }; Thread.sleep(50)
        talk(); oneConversation()
        assertEquals("[away ahead]", checks.toString()); assertEquals(listOf("away 1"), channels.toList())
    }

    @Test fun `nothing was got ready - as ever, and the hello says that none was begun`() {
        talk(); oneConversation()
        assertEquals("[away]", checks.toString()); assertEquals("${start()}", setOf("ready_times"), start().keys().asSequence().filter { "ready" in it }.toSet()); assertEquals(0, start().getInt("ready_times"))
    }

    @Test fun `it led nowhere, or it is too old - the way is found at once, and the hello says which it was`() {
        checked = 502; getReady(); checked = 200
        assertTrue(talk() < Ready.FIRST_MS); oneConversation(); assertEquals("none", why()); assertEquals("[away]", checks.toString())
        puck.hush("next"); waitFor("over") { open.isEmpty() }; Thread.sleep(350)
        getReady(); Ready::class.java.getDeclaredField("since").apply { isAccessible = true }.let { it.setLong(ready, it.getLong(ready) - Ready.KEEP_MS) }
        assertTrue(talk() < Ready.FIRST_MS); assertEquals("old", why()); assertEquals("[away]", checks.toString())
    }

    @Test fun `the check for it hangs - the way is found beside it`() {
        slow += 20_000L; service.getReady(ready) { true }; waitFor("asked") { checks.size == 1 }
        val ms = talk(); oneConversation()
        assertTrue("$ms ms", ms in Ready.FIRST_MS - 20..Ready.FIRST_MS + 900); assertEquals("[away ahead, away]", checks.toString()); assertEquals("slow", why())
    }

    @Test fun `its connection is dead - the way is found beside it, and nothing of the dead one is left`() {
        for (how in listOf("hangs", "mute")) {
            getReady(); channels.clear(); next += how
            val ms = talk(); oneConversation()
            assertTrue("$how: $ms ms", ms in Ready.FIRST_MS - 20..Ready.FIRST_MS + 900); assertEquals("[away]", checks.toString()); assertEquals("slow", why())
            assertEquals(listOf("away 1", "away 1"), channels.toList())   // (each on its own connection, after its own check)
            val (first, second) = numbers.takeLast(2).map { Regex("([0-9a-f]{8})\\.([0-9]+)").matchEntire(it)!!.destructured }
            assertEquals("asked for by one and the same app", first.component1(), second.component1())
            assertTrue("$numbers: the one it gave up on has the smaller number, should it come in late", first.component2().toInt() < second.component2().toInt())
            puck.hush("next"); waitFor("over") { open.isEmpty() }; Thread.sleep(350); while (askedSoon()) Unit
        }
    }

    @Test fun `its channel ends while the other way takes its time - it isn't kept for the one that is open`() {
        getReady(); next += "restarts"; slow += 900L
        puck.tap(); waitFor("no good") { World.log.any { "got ready is no good" in it } }; assertNull(socket()); assertEquals(Phase.Connecting, puck.phase.value)
        waitFor("a conversation") { puck.phase.value == Phase.Listening }; oneConversation(); assertEquals("failed", why())
    }

    @Test fun `Puck restarts right then - no trace of it, and the way is found at once`() {
        getReady(); next += "restarts"
        val ms = talk(); oneConversation()
        assertTrue("$ms ms", ms < Ready.FIRST_MS); assertEquals("[away]", checks.toString()); assertEquals("failed", why())
    }

    @Test fun `Puck restarts in the middle of a tap that found nothing ready - it says so, and not after ten seconds`() {
        next += "restarts"; val since = System.nanoTime()
        puck.tap(); waitFor("told") { puck.phase.value == Phase.Error }
        assertEquals("Puck is restarting: tap again in a moment.", puck.said.value); assertTrue((System.nanoTime() - since) / 1_000_000 < 2000)
        talk(); assertEquals(1, open.size)
    }

    @Test fun `Puck has restarted since, from away - the same tap goes through`() {
        getReady(); val port = away.http.port; away.http.shutdown(); away = Stand("away", port)
        talk(); oneConversation()
        assertEquals(listOf("away 0"), channels.toList())   // (OkHttp's own second try, on a connection of its own; from away the token is still good)
    }

    @Test fun `Puck has restarted since, at home, and knows nothing of it any more`() {
        World.phone = false; World.wifi = true; World.wifiUp = true
        getReady(); val port = home.http.port; home.http.shutdown(); home = Stand("home", port)
        val ms = talk(); oneConversation()
        assertTrue("refused at once, and asked anew: $ms ms", ms < Ready.FIRST_MS + 200); assertEquals("[home]", checks.toString()); assertEquals("failed", why())
    }

    @Test fun `on the Wi-Fi that is up by itself - nobody holds it until the tap, and then they do`() {
        World.phone = false; World.wifi = true; World.wifiUp = true
        service.getReady(ready) { true }; waitFor("the way got ready") { coming()?.isCompleted == true }
        assertEquals("[home ahead]", checks.toString()); assertEquals(0, World.log.count { "Wi-Fi asked for" in it })
        checks.clear(); talk(); oneConversation()
        assertEquals(emptyList<Check>(), checks.toList()); assertEquals("home", channels.single().substringBefore(' ')); assertEquals("held for the conversation", 1, World.wifiHeld)
        assertEquals("wifi", start().getString("over")); assertTrue(start().getBoolean("wifi_up")); assertTrue(start().has("ready_ms"))
        puck.hush("left"); waitFor("the Wi-Fi let go") { World.wifiHeld == 0 }
    }

    @Test fun `on another Wi-Fi by then - the way is found on that one`() {
        World.phone = false; World.wifi = true; World.wifiUp = true
        getReady(); cm.anotherWifi()
        val ms = talk(); oneConversation()
        assertTrue("$ms ms", ms < Ready.FIRST_MS); assertEquals("[home]", checks.toString()); assertEquals(1, World.wifiHeld); assertEquals("gone", why())
    }

    @Test fun `the Wi-Fi it was on is gone, and only the phone is there`() {
        World.phone = false; World.wifi = true; World.wifiUp = true
        getReady(); World.wifiUp = false; World.wifi = false; World.phone = true
        val ms = talk(); oneConversation()
        assertTrue("$ms ms", ms < Ready.FIRST_MS); assertEquals("[away]", checks.toString()); assertEquals("nothing held for nothing", 0, World.wifiHeld)
    }

    @Test fun `the phone has gone since, and the Wi-Fi comes`() {
        getReady(); World.phone = false; World.wifi = true
        talk(); oneConversation(); assertEquals("[home]", checks.toString()); assertEquals(1, World.wifiHeld); assertEquals("gone", why())
    }

    @Test fun `it comes through late, on the Wi-Fi that the tap is waiting for too - neither lets go of the other's`() {
        World.phone = false; World.wifi = true; World.wifiUp = true; World.wifiDelayMs = 250
        slow += 520L; service.getReady(ready) { true }; waitFor("asked") { checks.size == 1 }
        next += "hangs"   // (and then it leads nowhere: the tap's own request has to have been left alone)
        val ms = talk(6000); oneConversation()
        assertTrue("$ms ms", ms < 2500); assertEquals(1, World.wifiHeld); assertFalse(start().has("ready_ms"))
    }

    @Test fun `neither works - they are told why, as ever`() {
        getReady(); away.http.shutdown(); home.http.shutdown()
        puck.tap(); waitFor("told", 9000) { puck.phase.value == Phase.Error }
        assertEquals("Can't reach Puck's server.", puck.said.value); assertNull(socket()); assertFalse(askedSoon())
    }

    @Test fun `nothing else works, and it only hangs - they are told after three seconds, not ten`() {
        World.wifi = true; World.wifiUp = true; World.link = LinkProperties(listOf(LinkAddress(InetAddress.getByName("10.9.9.9"), 24)))   // (one that isn't home)
        getReady(); next += "hangs"; checked = 502
        val since = System.nanoTime(); puck.tap(); waitFor("told", 9000) { puck.phase.value == Phase.Error }; val ms = (System.nanoTime() - since) / 1_000_000
        assertTrue("$ms ms", ms in Ready.LAST_MS - 50..Ready.LAST_MS + 900)
        assertEquals("Can't reach Puck's server.", puck.said.value); assertNull(socket()); assertFalse(askedSoon()); assertEquals("nothing of it is still under way", 0, calls())
    }

    @Test fun `a link that is only slow - it has the time that a channel has, for as long as the other way is still trying`() {
        getReady(); next += "late 3700"; slow += 9000L
        val ms = talk(6000); assertTrue("$ms ms", ms in 3650..4500); assertTrue(start().has("ready_ms")); oneConversation()
    }

    @Test fun `what the watch has open besides stays as it is, and of the one for the tap nothing is left`() {
        World.online = true; runBlocking { service.alerts() }; assertEquals("the alerts' check", 1, World.sockets.size)
        getReady(); assertEquals(2, World.sockets.size)
        ready.drop(); waitFor("closed") { World.sockets.size == 1 }; Thread.sleep(100); assertEquals(1, World.sockets.size)
        checked = 502; getReady(); checked = 200; waitFor("a Puck that refuses: nothing of it either") { World.sockets.size == 1 }
    }

    @Test fun `it answers after it was given up on - that is no second conversation`() {
        getReady(); next += "late 1500"
        talk(); oneConversation(); Thread.sleep(1500); oneConversation()
        assertEquals(listOf("away 1", "away 1"), channels.toList())
    }

    @Test fun `the Wi-Fi goes in the middle of a conversation over it - it ends, and says so`() {
        World.phone = false; World.wifi = true; World.wifiUp = true
        getReady(); talk(); assertTrue(start().has("ready_ms"))
        World.wifiUp = false; cm.lose()
        waitFor("told") { puck.phase.value == Phase.Idle || puck.phase.value == Phase.Error }; assertNull(socket()); assertTrue(World.mics.isEmpty())
    }

    @Test fun `it comes through late, over the phone, with the Wi-Fi already asked for - that is let go of`() {
        World.wifi = true; World.wifiDelayMs = 100
        slow += listOf(1900L, 5000L, 5000L); service.getReady(ready) { true }; waitFor("asked") { checks.size == 1 }
        // (After 0.6 s the tap looks for a way itself: over the phone, which takes long too, and a second later over the Wi-Fi, which comes.)
        val ms = talk(5000); assertTrue("$ms ms", ms in 1700..2600); assertTrue(start().has("ready_ms")); assertEquals("phone", start().getString("over"))
        assertTrue("it was asked for", World.log.any { "Wi-Fi asked for" in it }); assertEquals(0, World.wifiHeld); oneConversation()
    }

    @Test fun `on a Wi-Fi where Puck may be at home and hasn't answered yet, nobody hears of this watch before a tap`() {
        fun none(what: String) { ready.drop(); checks.clear(); service.getReady(ready) { true }; waitFor("decided") { coming()?.isCompleted == true }; assertEquals(what, emptyList<Check>(), checks.toList()) }
        fun tapped() { checks.clear(); talk(); puck.hush("next"); waitFor("over") { open.isEmpty() } }
        World.wifi = true; World.wifiUp = true; prefs.edit().remove(PuckClient.HOME_AS).commit()
        none("not there, and over the phone neither: a tap has to go and see")
        signs = false; tapped(); assertTrue("$checks", checks.any { it.where == "home" } && channels.last().startsWith("away")); assertEquals("new", why())
        none("somebody else has answered there")
        signs = true; checked = 404; puck.tap(); waitFor("told", 12_000) { puck.phase.value == Phase.Error }; checked = 200; none("nor is a refusal an answer of Puck's")
        tapped(); assertEquals("[home]", checks.toString())
        ready.drop(); checks.clear(); getReadyKeeping(); assertEquals("Puck has answered", "[home ahead]", checks.toString())
        cm.anotherWifi(); ready.drop(); checks.clear(); getReadyKeeping(); assertEquals("joined anew: the watch is who it was there", "[home ahead]", checks.toString())
        fun on(own: String, prefix: Int = 8) { cm.anotherWifi(); World.link = LinkProperties(listOf(LinkAddress(InetAddress.getByName("fe80::1"), 64), LinkAddress(InetAddress.getByName(own), prefix))) }
        on("127.0.0.9"); none("another Wi-Fi with the same addresses, and the watch is another there")
        on("10.9.9.9", 24); ready.drop(); checks.clear(); getReadyKeeping(); assertEquals("one that can't be home's: from away, over https", "[away ahead]", checks.toString())
        // (192.0.2.x is nobody's. If that were asked, away would be too, a second later.)
        on("192.0.2.50", 24); prefs.edit().putString(PuckClient.HOME_AS, "192.0.2.50").commit()
        Setup.fromExtras(prefs, mapOf("home" to "192.0.2.60:8000")).let { assertTrue(it, it.startsWith("set up:")) }; none("Puck is set up elsewhere since")
    }

    @Test fun `a watch that isn't paired has to believe whoever answers at home - that makes it nobody's home`() {
        World.phone = false; World.wifi = true; World.wifiUp = true; signs = false
        prefs.edit().putBoolean("paired", false).remove(PuckClient.HOME_AS).commit()
        talk(); assertEquals("[home]", checks.toString()); assertNull(prefs.getString(PuckClient.HOME_AS, null))
    }

    @Test fun `where a look has found Puck counts as well as where it was set up`() {
        World.phone = false; World.wifi = true; World.wifiUp = true
        prefs.edit().putString("set_home", "10.9.9.9:8000").putString(PuckClient.FOUND_HOME, home.address).commit()
        getReadyKeeping(); assertEquals("[home ahead]", checks.toString())
        prefs.edit().remove(PuckClient.HOME_AS).commit(); ready.drop(); checks.clear(); service.getReady(ready) { true }; waitFor("decided") { coming()?.isCompleted == true }
        assertEquals(emptyList<Check>(), checks.toList())
    }

    @Test fun `Puck has another address, and a tap finds it there - the next one is got ready there`() {
        World.phone = false; World.wifi = true; World.wifiUp = true
        val gone = java.net.ServerSocket(0).use { it.localPort }
        prefs.edit().putString("set_home", "127.0.0.1:$gone").putString("set_away", "").remove(PuckClient.HOME_AS).commit()
        android.net.nsd.NsdManager.ads += android.net.nsd.NsdManager.Ad("Puck c0ff", "127.0.0.1", home.http.port, "c0ffee123456")
        talk(5000); assertEquals("[home]", checks.toString()); puck.hush("next"); waitFor("over") { open.isEmpty() }
        android.net.nsd.NsdManager.ads.clear(); checks.clear(); getReadyKeeping(); assertEquals("[home ahead]", checks.toString())
    }

    @Test fun `Puck at home was only restarting, or unwell for once - it is asked there again the next time`() {
        World.phone = false; World.wifi = true; World.wifiUp = true
        fun again(): String { ready.drop(); checks.clear(); getReadyKeeping(); return checks.toString() }
        val port = home.http.port; home.http.shutdown(); assertEquals("[away ahead]", again())
        home = Stand("home", port); assertEquals("[home ahead]", again())
        signs = false; assertEquals("[home ahead, away ahead]", again()); signs = true; assertEquals("[home ahead]", again())
    }

    @Test fun `a Wi-Fi is there before the watch has an address on it - that is waited for as well`() {
        World.phone = false; World.wifi = true
        service.getReady(ready) { true }; Thread.sleep(400)
        World.link = LinkProperties(listOf(LinkAddress(InetAddress.getByName("fe80::1"), 64))); World.wifiUp = true; Thread.sleep(700); assertNull("too early", coming())
        World.link = World.here(); waitFor("got ready") { coming()?.isCompleted == true }; assertEquals("[home ahead]", checks.toString())
    }

    @Test fun `Puck is switched off while a network is waited for - nothing is got ready any more`() {
        PuckService.ready.drop(); asks(service); World.phone = false
        assertTrue(PuckService.tapMayCome(c)); Thread.sleep(100); PuckService.stopEverything(c)
        World.phone = true; Thread.sleep(500); assertEquals(emptyList<Check>(), checks.toList()); assertNull(coming(PuckService.ready))
        assertFalse("nor at the next raise of the wrist", PuckService.tapMayCome(c))
    }

    @Test fun `the wrist comes up again while a network is waited for - that raise has its own ten seconds`() {
        World.phone = false; service.upMs = 900
        service.getReady(ready) { true }; Thread.sleep(700); service.getReady(ready) { true }; Thread.sleep(600)   // (the first one's time is up)
        World.phone = true; waitFor("got ready") { coming()?.isCompleted == true }
    }

    @Test fun `everything has gone - no Wi-Fi and no phone is what is said, not that something wasn't ready`() {
        getReady(); World.phone = false
        puck.tap(); waitFor("told", 12_000) { puck.phase.value == Phase.Error }
        assertEquals("No Wi-Fi, and no phone nearby.", puck.said.value)
    }

    @Test fun `quiet in the middle of it leaves nothing behind`() {
        World.wifi = true; World.wifiUp = true
        getReady(); next += "hangs"; puck.tap(); waitFor("on its way") { channels.size == 1 }
        assertTrue("a conversation is on its way", puck.engaged)
        puck.hush("left"); Thread.sleep(700)
        assertEquals(Phase.Idle, puck.phase.value); assertNull(socket()); assertEquals(0, World.wifiHeld); assertTrue(World.mics.isEmpty()); assertFalse(puck.engaged)
        assertEquals("and nothing is asked any more", emptyList<Check>(), checks.toList())
        assertEquals("nor still under way", 0, calls()); assertFalse("nothing had begun that could have ended", askedSoon())
    }

    @Test fun `the screen goes in the middle of it - nothing stays under way`() {
        getReady(); next += "hangs"; puck.tap(); waitFor("on its way") { channels.size == 1 }
        puck.close(); waitFor("over") { calls() == 0 }
    }

    @Test fun `what a tap didn't wait for is over with it`() {
        slow += 20_000L; service.getReady(ready) { true }; waitFor("asked") { checks.size == 1 }; val it = coming()!!
        talk(); assertTrue(it.isCancelled); waitFor("only the conversation is left") { calls() == 1 }; oneConversation()
    }

    @Test fun `the second tap in the same conversation takes nothing, and the way stays for the next`() {
        getReady(); talk(); getReady(); val it = coming()
        puck.tap(); waitFor("they said all") { puck.phase.value != Phase.Listening }
        assertSame(it, coming()); assertEquals(1, channels.size)
    }

    @Test fun `only for a watch that is paired, and over what is there`() {
        prefs.edit().putBoolean("paired", false).commit()
        service.getReady(ready) { true }; waitFor("done") { coming()?.isCompleted == true }; assertEquals(emptyList<Check>(), checks.toList())
        prefs.edit().putBoolean("paired", true).commit(); ready.drop(); World.phone = false; World.wifi = true
        service.upMs = 300; service.getReady(ready) { true }; Thread.sleep(700); assertNull("nothing is up", coming()); assertEquals(emptyList<Check>(), checks.toList())
        assertEquals("...and nothing is woken", 0, World.log.count { "asked for" in it })
        World.phone = true; Thread.sleep(500); assertNull("nor is it waited for any longer", coming())
    }

    @Test fun `nothing is up as the wrist comes up - it is got ready as soon as something is, if that is still worth it`() {
        World.phone = false; var worth = true
        service.upMs = 200; service.getReady(ready) { worth }; Thread.sleep(500); service.upMs = 9000   // (one that was waited for in vain before)
        World.asked.set(0); repeat(5) { service.getReady(ready) { worth } }; Thread.sleep(1000); assertNull(coming())
        assertTrue("${World.asked.get()} times: only one of them waits", World.asked.get() in 12..24)
        World.phone = true; waitFor("got ready") { coming()?.isCompleted == true }; assertEquals("[away ahead]", checks.toString())
        talk(); oneConversation(); assertEquals("[away ahead]", checks.toString()); assertEquals("not counted before there was anything to try", 1, start().getInt("ready_times"))
        puck.hush("next"); waitFor("over") { open.isEmpty() }
        World.phone = false; service.getReady(ready) { worth }; Thread.sleep(400); worth = false; World.phone = true; Thread.sleep(800)
        assertNull("the watch is dark again by then", coming())
    }

    @Test fun `where a look last found Puck isn't forgotten because the Wi-Fi was only waking up`() {
        World.phone = false; World.wifi = true; World.wifiUp = true
        prefs.edit().putString("set_home", "").putString("set_away", "").putString(PuckClient.FOUND_HOME, home.address).commit()
        val port = home.http.port; home.http.shutdown()
        service.getReady(ready) { true }; waitFor("tried") { coming()?.isCompleted == true }
        assertEquals("127.0.0.1:$port", prefs.getString(PuckClient.FOUND_HOME, "")); assertEquals("nobody is looked for before a tap", emptyList<String>(), android.net.nsd.NsdManager.log.toList())
    }

    @Test fun `the service gets it ready when a tap may come - not in the dark, locked, saving the battery, or while they talk`() {
        PuckService.ready.drop()
        assertFalse("the service isn't there yet", PuckService.tapMayCome(c)); asks(service)
        fun none(why: String) { assertTrue(PuckService.tapMayCome(c)); Thread.sleep(120); assertEquals(why, emptyList<Check>(), checks.toList()); assertNull(why, coming(PuckService.ready)) }
        World.dark = true; none("dark"); World.dark = false
        World.locked = true; none("locked"); World.locked = false
        World.saving = true; none("saving its battery"); World.saving = false
        World.settings["battery_saver_mode"] = 1; none("saving its battery, in the way of Wear OS 7, which Android's word for it leaves out"); World.settings.clear()
        shown(puck); slow += 700L; puck.tap(); waitFor("asked") { checks.size == 1 }; checks.clear(); none("a tap is finding its way")
        waitFor("a conversation") { puck.phase.value == Phase.Listening }; none("they talk"); puck.hush("left"); waitFor("over") { !puck.engaged }
        World.settings["battery_saver_mode"] = null   // (a watch on which it may not be read: it isn't taken for one that saves)
        assertTrue(PuckService.tapMayCome(c)); waitFor("one is made") { checks.size == 1 }; assertTrue(checks[0].ahead)
        waitFor("made") { coming(PuckService.ready)?.isCompleted == true }
        PuckService.stopEverything(c); assertNull("Puck is off", PuckService.ready.take().coming)
    }

    /** Random taps and quiets, with the way got ready over and over, while the networks come and go and Puck hangs, refuses,
     *  restarts: once it is over, what the screen says is so, and nothing is held for nothing. (ROUNDS and SEED for more of it.) */
    @Test fun storm() {
        val rounds = System.getenv("ROUNDS")?.toInt() ?: 8; val r = java.util.Random(System.getenv("SEED")?.toLong() ?: 1L)
        val bad = ArrayList<String>(); var readyOnes = 0
        fun restart() { val port = away.http.port; away.http.shutdown(); away = Stand("away", port) }
        for (round in 1..rounds) {
            World.log.clear(); World.t0 = System.nanoTime(); World.wifiDelayMs = r.nextInt(250).toLong()
            World.phone = true; World.wifi = r.nextBoolean(); World.wifiUp = World.wifi && r.nextBoolean(); next.clear(); slow.clear()
            val did = ArrayList<String>()
            repeat(4 + r.nextInt(7)) {
                did += when (r.nextInt(14)) {
                    0, 1, 2 -> { ready.drop(); service.getReady(ready) { true }; "ready" }
                    3, 4, 5, 6 -> { puck.tap(); "tap" }
                    7 -> { puck.hush("fuzz", finish = r.nextBoolean()); "quiet" }
                    8 -> { next += listOf("hangs", "mute", "restarts")[r.nextInt(3)]; "Puck ${next.last()}" }
                    9 -> { slow += listOf(150L, 500L, 900L)[r.nextInt(3)]; "slow" }
                    10 -> { restart(); "restart" }
                    11 -> { World.phone = !World.phone; "phone ${World.phone}" }
                    12 -> { if (World.wifiUp) cm.anotherWifi() else World.wifiUp = World.wifi; "Wi-Fi" }
                    else -> { open.forEach { it.close(1000, "") }; "Puck ends it" }
                }
                Thread.sleep(if (r.nextInt(3) == 0) r.nextInt(8).toLong() else r.nextInt(400).toLong())
            }
            World.phone = true; next.clear(); slow.clear()
            Thread.sleep(300); val end = System.nanoTime() + 12_000_000_000; while (puck.phase.value == Phase.Connecting && System.nanoTime() < end) Thread.sleep(20)
            Thread.sleep(500)
            val phase = puck.phase.value; val problems = ArrayList<String>()
            if (phase == Phase.Connecting) problems += "still connecting"
            if ((phase == Phase.Idle || phase == Phase.Error) && World.mics.isNotEmpty()) problems += "microphone ON while the screen says $phase"
            if (phase == Phase.Listening && (World.mics.isEmpty() || socket() == null)) problems += "says Listening, to nobody"
            if (socket() == null && World.wifiHeld > 0) problems += "Wi-Fi held with no connection"
            if (World.wifiHeld > 1 || World.mics.size > 1 || open.size > 1) problems += "twice: Wi-Fi ${World.wifiHeld}, microphones ${World.mics.size}, channels ${open.size}"
            puck.hush("end of round"); Thread.sleep(400)
            if (puck.phase.value != Phase.Idle || World.mics.isNotEmpty() || World.wifiHeld > 0 || open.isNotEmpty()) problems += "not quiet after a quiet: ${puck.phase.value}, microphones ${World.mics.size}, Wi-Fi ${World.wifiHeld}, channels ${open.size}"
            // And the next tap goes through, whatever has been got ready by then.
            if (r.nextBoolean()) { ready.drop(); service.getReady(ready) { true } }
            val had = hellos.size
            runCatching { talk(5000) }.onFailure { problems += "the next tap: ${it.message}" }
            if (hellos.size > had && start().has("ready_ms")) readyOnes++
            puck.hush("next"); Thread.sleep(400)
            if (problems.isNotEmpty()) { bad += "round $round ($did): $problems"; println("PROBLEM round $round ($did): $problems\n" + World.log.takeLast(40).joinToString("\n")) }
        }
        println("READY: $rounds rounds, ${bad.size} problems, $readyOnes of the last taps took one"); assertEquals(emptyList<String>(), bad)
        assertTrue("it was there for some of them", readyOnes > 0)
    }

    @Test fun `the service has gone in the middle of it - the tap goes its own way`() {
        slow += 20_000L; service.getReady(ready) { true }; waitFor("asked") { checks.size == 1 }
        service.close()
        val ms = talk(); oneConversation(); assertTrue("$ms ms", ms < Ready.FIRST_MS)
        service.getReady(ready) { true }; Thread.sleep(100); assertEquals("and gets nothing ready any more", 2, checks.size)
    }
}
