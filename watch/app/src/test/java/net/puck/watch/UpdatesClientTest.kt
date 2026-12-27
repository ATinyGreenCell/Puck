package net.puck.watch

import fakes.FakeContext
import fakes.World
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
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
import okio.Buffer
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.security.MessageDigest
import java.util.concurrent.CopyOnWriteArrayList
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** The app's own update through the app's own client, against a server that checks, signs and says as Puck does (app.ota,
 *  updating.py). When it goes in and when not is UpdatesTest's. */
class UpdatesClientTest {
    private val key = "0123456789abcdef".repeat(4)
    private val home = MockWebServer()
    private val away = MockWebServer()
    private val ca = HeldCertificate.Builder().certificateAuthority(0).build()
    private val cert = HeldCertificate.Builder().signedBy(ca).addSubjectAlternativeName("localhost").build()
    private val apk = ByteArray(400_000).also { java.util.Random(3).nextBytes(it) }
    private val sha = MessageDigest.getInstance("SHA-256").digest(apk).joinToString("") { "%02x".format(it) }
    private val checks = CopyOnWriteArrayList<Pair<String, JSONObject>>()   // where it was asked, and what the app said
    private val fetched = CopyOnWriteArrayList<String>()
    private val said = CopyOnWriteArrayList<JSONObject>()                   // in the conversation, but for sounds
    @Volatile private var signs = true
    @Volatile private var offers = true
    @Volatile private var hold = ""
    @Volatile private var ws: WebSocket? = null
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private lateinit var c: FakeContext
    private lateinit var updates: Updater
    private var app: PuckClient? = null
    private val put = CopyOnWriteArrayList<String>()
    private val over = CompletableDeferred<Unit>()
    @Volatile private var refuses: String? = null
    @Volatile private var meanwhile: () -> Unit = {}   // between the tap and the moment in which Android has it
    @Volatile private var alerts = ""

    private fun mac(text: String) = Mac.getInstance("HmacSHA256").run {
        init(SecretKeySpec(key.chunked(2).map { it.toInt(16).toByte() }.toByteArray(), "HmacSHA256"))
        doFinal(text.toByteArray()).joinToString("") { "%02x".format(it) }
    }

    private inner class Answers(private val where: String, private val base: () -> String) : Dispatcher() {
        override fun dispatch(request: RecordedRequest): MockResponse = when {
            request.path!!.startsWith("/puck/watch/") -> {
                fetched += "$where ${request.path} ${request.getHeader("Range") ?: "all"}"
                MockResponse().setBody(Buffer().write(apk))
            }
            request.path!!.contains("ota") -> {
                checks += where to JSONObject(request.body.readUtf8())
                val answer = JSONObject().put("websocket", JSONObject().put("url", base().replaceFirst("http", "ws") + "/xiaozhi/v1/").put("token", "t"))
                if (offers) answer.put("app", JSONObject().put("version", "1.13.0").put("code", 40).put("size", apk.size).put("sha256", sha)
                    .put("url", base() + "/puck/watch/$sha.apk").apply { if (hold.isNotEmpty()) put("hold", hold) })
                if (alerts.isNotEmpty()) answer.put("alerts", org.json.JSONArray(alerts)).put("alerts_every", 20)
                MockResponse().setBody(answer.toString()).apply {
                    request.getHeader("X-Puck-Nonce")?.let { if (signs && where == "home") setHeader("X-Puck-Sig", mac("nonce:$it\n$answer")) }
                }
            }
            else -> MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) { ws = webSocket }
                override fun onMessage(webSocket: WebSocket, text: String) {
                    val m = JSONObject(text)
                    said += m
                    if (m.getString("type") == "hello") webSocket.send("""{"type":"hello"}""")
                }
                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { said += JSONObject().put("type", "closed"); webSocket.close(1000, null) }
            })
        }
    }

    private inner class TheWatch : Ground {
        override val code = 39L
        override val version = "1.12.0"
        override val dir = File(c.filesDir, "update")
        override fun about(): JSONObject = JSONObject().put("can", true).put("android", 37).put("signer", "ab")
        override suspend fun check(): Found? = null
        override fun wrong(apk: File, o: Offer) = ""
        override fun busy(why: Updater.Why) = ""
        override fun idle() = false
        override fun written() {}
        override fun awake(mostMs: Long): () -> Unit = {}
        override fun now() = System.currentTimeMillis()
        override fun up() = System.nanoTime() / 1_000_000
        override suspend fun install(apk: File, o: Offer, quick: Boolean, waits: () -> String): String {
            assertEquals(sha, Updater.sha256(apk))
            meanwhile(); waits().let { if (it.isNotEmpty()) return it }
            put += o.version + " " + JSONObject(File(dir, "after.json").readText()).getString("back")
            refuses?.let { return it }
            over.await(); return "the test is over"
        }
    }

    @Before fun up() {
        World.reset()
        c = FakeContext(Files.createTempDirectory("puck").toFile())
        home.dispatcher = Answers("home") { "http://127.0.0.1:${home.port}" }; home.start()
        away.useHttps(HandshakeCertificates.Builder().heldCertificate(cert, ca.certificate).build().sslSocketFactory(), false)
        away.dispatcher = Answers("away") { "https://localhost:${away.port}" }; away.start()
        updates = Updater(TheWatch(), scope, Updater.Times(look = 50, face = 300))
    }
    @After fun down() {
        app?.close(); scope.cancel(); over.complete(Unit); Thread.sleep(50)
        runCatching { home.shutdown() }; runCatching { away.shutdown() }
        World.reset()
    }

    private fun watch(paired: Boolean = true, ready: Ready? = null): PuckClient {
        c.getSharedPreferences("puck", 0).edit().putString("key", key).putBoolean("paired", paired).commit()
        return PuckClient(c, home = "127.0.0.1:${home.port}", away = "https://localhost:${away.port}", updates = updates, ready = ready).also {
            app = it
            updates.front(it)
            val trusting = HandshakeCertificates.Builder().addTrustedCertificate(ca.certificate).build()
            PuckClient::class.java.getDeclaredField("http").apply { isAccessible = true }.let { f ->   // (the stand-in's certificate)
                f.set(it, (f.get(it) as okhttp3.OkHttpClient).newBuilder().sslSocketFactory(trusting.sslSocketFactory(), trusting.trustManager).build())
            }
        }
    }
    private fun waitFor(what: String, ms: Long = 5000, ok: () -> Boolean) {
        val end = System.nanoTime() + ms * 1_000_000
        while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what (phase ${app?.phase?.value}, face ${updates.face.value}, checks $checks, fetched $fetched, said $said, put $put)"); Thread.sleep(3) }
    }
    private fun states() = said.filter { it.getString("type") == "update" }.map { it.getString("state") }

    @Test fun `tapped to talk at home - fetched with the microphone on, and in once Puck says that nobody speaks`() {
        val p = watch()
        p.tap()
        waitFor("coming, or here already") { states().isNotEmpty() }
        waitFor("ready") { states().last() == "ready" }
        assertEquals("nothing they say is lost", Phase.Listening, p.phase.value)
        assertTrue(World.mics.isNotEmpty())
        assertEquals("one check for both", 1, checks.size)
        val listen = said.indexOfFirst { it.getString("type") == "listen" }
        assertTrue("first that somebody may speak, then this", listen in 0 until said.indexOfFirst { it.getString("type") == "update" })
        ws!!.send("""{"type":"update","say":"go"}""")
        waitFor("in") { put.toList() == listOf("1.13.0 Talk") }
        waitFor("the conversation is over") { said.last().getString("type") == "closed" && p.phase.value == Phase.Idle && World.mics.isEmpty() }
        assertEquals("going", states().last())
        assertEquals(listOf("home /puck/watch/$sha.apk all"), fetched.toList())
        val app = checks.single().second.getJSONObject("application")
        assertEquals("1.12.0", app.getString("version"))
        assertEquals(39, app.getInt("code"))
        assertTrue(app.getJSONObject("updates").getBoolean("can"))
        assertFalse("no word of the background's in it", checks.single().second.has("update") || checks.single().second.has("alerts"))
    }

    @Test fun `over the way that was got ready before the tap - the update comes along, and what this app says once isn't lost`() {
        File(c.filesDir, "update").mkdirs()
        File(c.filesDir, "update/kept.json").writeText("""{"in":{"from":"1.11.1","took_ms":3000,"told":false,"shown":true}}""")
        updates = Updater(TheWatch(), scope, Updater.Times(look = 50, face = 300))
        World.wifi = false; World.phone = true
        val ready = Ready(); val p = watch(ready = ready)
        fun once(check: Int) = checks[check].second.getJSONObject("application").getJSONObject("updates").optString("from")
        p.getReady(ready) { true }
        waitFor("got ready") { checks.size == 1 }; Thread.sleep(100)
        assertTrue("nothing of it before the tap", fetched.isEmpty() && states().isEmpty() && updates.face.value == null)
        p.tap()
        waitFor("ready") { states().lastOrNull() == "ready" }
        assertEquals("no other check for the tap", 1, checks.size); assertEquals(listOf("away /puck/watch/$sha.apk all"), fetched.toList())
        assertEquals("the one before the tap leaves it out", "", once(0))
        runBlocking { p.alerts() }
        assertEquals("so the next one says it", "1.11.1", once(1))
        assertFalse(updates.application().getJSONObject("updates").has("from"))
    }

    @Test fun `they speak - Puck says to wait, and the conversation goes on as ever`() {
        val p = watch()
        p.tap()
        waitFor("ready") { states().lastOrNull() == "ready" }
        ws!!.send("""{"type":"update","say":"wait","why":"they are talking"}""")
        waitFor("off the screen") { updates.face.value == null }
        ws!!.send("""{"type":"stt","text":"What is EDTA?"}""")
        ws!!.send("""{"type":"tts","state":"start"}""")
        waitFor("answered") { p.phase.value == Phase.Speaking }
        ws!!.send("""{"type":"tts","state":"stop"}""")
        waitFor("done") { p.phase.value == Phase.Idle }
        Thread.sleep(200)
        assertTrue(put.isEmpty() && updates.face.value == null)
        assertFalse(said.any { it.getString("type") == "closed" })
    }

    @Test fun `it doesn't go in after all - the microphone is on again`() {
        refuses = "Android says no (4)"
        val p = watch()
        updates.at(Updater.Place.Seen)
        p.tap()
        waitFor("ready") { states().lastOrNull() == "ready" }
        ws!!.send("""{"type":"update","say":"go"}""")
        waitFor("tried") { put.size == 1 }
        waitFor("listening again") { p.phase.value == Phase.Listening && checks.size == 2 }
        assertEquals("The update didn't go in. I'll try again.", updates.words.value)
        assertEquals("Android says no (4)", checks.last().second.getJSONObject("application").getJSONObject("updates").getString("trouble"))
    }

    @Test fun `at home an answer that isn't signed names no update, paired or not`() {
        signs = false
        val p = watch(paired = false)
        p.tap()
        waitFor("listening") { p.phase.value == Phase.Listening }
        Thread.sleep(300)
        assertTrue("$fetched ${states()}", fetched.isEmpty() && states().isEmpty() && updates.face.value == null)
    }

    @Test fun `the background check says what this app is, and what it finds is fetched and put in`() = runBlocking {
        val p = watch()
        p.alerts()
        waitFor("in") { put.toList() == listOf("1.13.0 Not") }
        assertEquals("away", checks.single().first)
        assertTrue(checks.single().second.getBoolean("alerts"))
        assertEquals("has the rest of what the app says of itself", 39, checks.single().second.getJSONObject("application").getInt("code"))
        assertEquals("over the way it was asked", listOf("away /puck/watch/$sha.apk all"), fetched.toList())
    }

    /** In the same moment, the update took the alert's screen away. */
    @Test fun `with an alert in the same answer that one comes first`() = runBlocking {
        val p = watch()
        alerts = """[{"id":7,"text":"The Prusa needs you: no filament.","at":${System.currentTimeMillis() / 1000}}]"""
        assertEquals(listOf(7), p.alerts().first.map { it.id })
        Thread.sleep(300)
        assertTrue("$fetched $put", fetched.isEmpty() && put.isEmpty())
        assertEquals("told already", emptyList<Int>(), p.alerts().first.map { it.id })
        waitFor("in, with the next one") { put.toList() == listOf("1.13.0 Not") }
    }

    @Test fun `the red button pressed in the last moment - the machines first, and it goes in another time`() {
        val p = watch()
        updates.at(Updater.Place.Seen)
        meanwhile = { p.freeze() }
        p.tap()
        waitFor("ready") { states().lastOrNull() == "ready" }
        ws!!.send("""{"type":"update","say":"go"}""")
        waitFor("off the screen") { states().last() == "going" && updates.face.value == null }
        assertTrue("$put", put.isEmpty() && p.red.state.value.open)
        assertEquals("nothing went wrong", "", updates.words.value)
        assertFalse(updates.application().getJSONObject("updates").has("trouble"))
    }

    @Test fun `asked for the update alone - and nothing of the alerts is touched`() = runBlocking {
        watch(); hold = "Jacques is running"
        val who = object : ServerCheck.Who { override val deviceId = "02:00:00:00:01:01"; override val clientId = "x"; override val key = this@UpdatesClientTest.key; override var paired = true }
        val http = app!!.let { PuckClient::class.java.getDeclaredField("http").apply { isAccessible = true }.get(it) as okhttp3.OkHttpClient }
        val v = ServerCheck({ "" }, { "https://localhost:${away.port}" }, who, "1.12.0", updates::application).away(http, update = true)
        assertTrue(v.ours)
        assertEquals("Jacques is running", v.app!!.hold)
        assertEquals(sha, v.app!!.sha256)
        assertTrue(checks.single().second.getBoolean("update"))
        assertFalse(checks.single().second.has("alerts"))
    }

    @Test fun `an app that lies somewhere else than the answer came from is none`() {
        val away = JSONObject().put("version", "1.13.0").put("code", 40).put("size", 10).put("sha256", sha)
        assertNull(Offer.read(away.put("url", "https://elsewhere.example/$sha.apk"), "https://") { it == "localhost" })
        assertEquals(40L, Offer.read(away.put("url", "https://localhost:8443/$sha.apk"), "https://") { it == "localhost" }!!.code)
    }

    @Test fun `what is on Puck's screen that it would be in the way of`() {
        val p = watch()
        fun busy(why: Updater.Why = Updater.Why.Rest, seen: Boolean = false) = p.busy(why, seen)
        assertEquals("", busy())
        p.device.torch.value = "red"
        assertEquals("the flashlight", busy()); assertEquals("asked for, it is what they want", "", busy(Updater.Why.Asked))
        p.device.torch.value = ""
        p.protocol.open.value = Protocol.Open("x", "Buffer", listOf(Protocol.Step("a", 0)), 1, System.currentTimeMillis())
        assertEquals("a protocol", busy())
        p.protocol.open.value = p.protocol.open.value!!.copy(moved = System.currentTimeMillis() - 3_600_000)
        assertEquals("left an hour ago, and nobody looks at it", "", busy()); assertEquals("a protocol", busy(seen = true))
        p.protocol.open.value = null
        p.red.bringBack()
        assertEquals("the red button", busy(Updater.Why.Asked))
    }
}
