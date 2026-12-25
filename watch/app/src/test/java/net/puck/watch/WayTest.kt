package net.puck.watch

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.OkHttpClient
import okhttp3.ResponseBody.Companion.toResponseBody
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.IOException
import java.net.InetAddress
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

class WayTest {
    private class Watch(override var paired: Boolean = false) : ServerCheck.Who {
        override val deviceId = "02:00:00:00:00:0c"
        override val clientId = "test"
        override val key = "0123456789abcdef".repeat(4)
    }

    private val ca = HeldCertificate.Builder().certificateAuthority(0).build()
    private val cert = HeldCertificate.Builder().signedBy(ca).addSubjectAlternativeName("localhost").build()
    private val lan = MockWebServer()
    private val funnel = MockWebServer().apply {
        useHttps(HandshakeCertificates.Builder().heldCertificate(cert, ca.certificate).build().sslSocketFactory(), false)
    }
    private val trusting = HandshakeCertificates.Builder().addTrustedCertificate(ca.certificate).build()
    private val http = OkHttpClient.Builder().followRedirects(false)
        .sslSocketFactory(trusting.sslSocketFactory(), trusting.trustManager).build()
    private val watch = Watch()
    private val check by lazy {
        ServerCheck("http://localhost:${lan.port}", "https://localhost:${funnel.port}", watch, "test")
    }

    @After fun stop() { lan.shutdown(); funnel.shutdown() }

    // The voice where the question went: the host asked (ServerCheck.voice).
    private val lanReply by lazy { """{"websocket": {"url": "ws://localhost:${lan.port}/xiaozhi/v1/", "token": "t"}}""" }
    private val awayReply by lazy { """{"websocket": {"url": "wss://localhost:${funnel.port}/xiaozhi/v1/", "token": "a"}}""" }

    private fun sign(nonce: String, body: String, key: String = watch.key): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key.chunked(2).map { it.toInt(16).toByte() }.toByteArray(), "HmacSHA256"))
        return mac.doFinal("nonce:$nonce\n$body".toByteArray()).joinToString("") { "%02x".format(it) }
    }

    private fun lanAnswers(body: String = lanReply, signature: (String) -> String?) {
        lan.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest) = MockResponse().setBody(body).apply {
                signature(request.getHeader("X-Puck-Nonce")!!)?.let { setHeader("X-Puck-Sig", it) }
            }
        }
    }

    private fun refused(what: suspend () -> Unit): Exception = runBlocking {
        try { what() } catch (e: Exception) { return@runBlocking e }
        throw AssertionError("it was accepted")
    }

    @Test fun `at home before pairing it works as it always did, and the key stays here`() = runBlocking {
        lanAnswers { null }
        assertEquals("t", check.home(http) { true }.token)
        assertFalse(watch.paired)
        assertNull(lan.takeRequest().getHeader("X-Puck-Key"))
    }

    @Test fun `a signed answer at home says it is paired`() = runBlocking {
        lanAnswers { sign(it, lanReply) }
        check.home(http) { true }
        assertTrue(watch.paired)
    }

    @Test fun `once paired, only our server counts at home`() {
        watch.paired = true
        lanAnswers { null }
        refused { check.home(http) { true } }
        lanAnswers { sign(it, lanReply, "ff".repeat(32)) }
        refused { check.home(http) { true } }
        lanAnswers { sign("00".repeat(16), lanReply) }   // a real answer, overheard earlier
        refused { check.home(http) { true } }
        lanAnswers(lanReply.replace("\"t\"", "\"u\"")) { sign(it, lanReply) }   // not what was signed
        refused { check.home(http) { true } }
        lanAnswers { sign(it, lanReply) }
        runBlocking { check.home(http) { true } }
        assertTrue(watch.paired)
    }

    @Test fun `from away the code is shown until it is paired`() = runBlocking {
        funnel.enqueue(MockResponse().setResponseCode(403).setBody("""{"error": "not paired", "pair_code": "4F2A91"}"""))
        assertTrue(refused { check.away(http) } is ServerCheck.NotPaired)
        assertEquals("4F2A91", check.code.value)
        assertEquals(watch.key, funnel.takeRequest().getHeader("X-Puck-Key"))
        funnel.enqueue(MockResponse().setBody(awayReply))
        assertEquals("wss://localhost:${funnel.port}/xiaozhi/v1/", check.away(http).url)
        assertTrue(watch.paired)
        assertEquals("", check.code.value)
    }

    // Printer alerts (PrinterAlert): asked for by the background check only, read as given, and never more than five.
    @Test fun `the background check asks for alerts, a conversation's never does`() = runBlocking {
        funnel.enqueue(MockResponse().setBody(awayReply))
        val plain = check.away(http)
        assertTrue(plain.alerts.isEmpty())
        assertEquals(-1, plain.alertsEvery)
        assertNull(plain.alertsStill)
        assertTrue("alerts" !in funnel.takeRequest().body.readUtf8())
        val given = (1..7).joinToString(",") { """{"id": $it, "kind": "${if (it == 2) "reminder" else "attention"}", "text": "The Prusa needs you ($it)."}""" }
        funnel.enqueue(MockResponse().setBody(awayReply.dropLast(1) +
            """, "alerts": [$given, {"id": 0, "text": "no id"}, {"id": 9, "text": " "}], "alerts_every": 20}"""))
        val asked = check.away(http, alerts = true)
        assertTrue(org.json.JSONObject(funnel.takeRequest().body.readUtf8()).getBoolean("alerts"))
        assertEquals(listOf(1, 2, 3, 4, 5), asked.alerts.map { it.id })
        assertEquals("(one they asked for)", listOf(2), asked.alerts.filter { it.reminder }.map { it.id })
        assertEquals("The Prusa needs you (1).", asked.alerts[0].text)
        assertEquals(20, asked.alertsEvery)
    }

    // That the list is there tells the server that this app names what it has had: without it each alert is given once.
    @Test fun `the background check always names the alerts this watch has had, and hears which are still so`() = runBlocking {
        fun named() = org.json.JSONObject(funnel.takeRequest().body.readUtf8()).getJSONArray("alerts_had").toString()
        val alert = """"alerts": [{"id": 9, "text": "The Prusa needs you."}]"""
        funnel.enqueue(MockResponse().setBody(awayReply.dropLast(1) + """, $alert, "alerts_every": 20}"""))
        val old = check.away(http, alerts = true)
        assertEquals("[]", named())
        assertNull("a server that doesn't say", old.alertsStill)
        assertFalse(old.alerts.single().kept)
        funnel.enqueue(MockResponse().setBody(awayReply.dropLast(1) + """, $alert, "alerts_still": [2147400001], "alerts_every": 20}"""))
        val asked = check.away(http, alerts = true, had = listOf(7, 2147400001))
        assertEquals("[7,2147400001]", named())
        assertEquals(listOf(2147400001), asked.alertsStill)
        assertTrue(asked.alerts.single().kept)
        funnel.enqueue(MockResponse().setBody(awayReply.dropLast(1) + """, "alerts": [], "alerts_still": [], "alerts_every": 0}"""))
        assertEquals("none is, or they are switched off", emptyList<Int>(), check.away(http, alerts = true, had = listOf(7)).alertsStill)
    }

    // The server's alert ids are time-based since 2026-12-21: large (under 2^31), not 1, 2, 3 from its start.
    @Test fun `alert ids as large as the server's own are read as they are`() = runBlocking {
        funnel.enqueue(MockResponse().setBody(awayReply.dropLast(1) +
            """, "alerts": [{"id": 2147400001, "text": "The Prusa needs you.", "at": 1766300000}], "alerts_every": 20}"""))
        val asked = check.away(http, alerts = true)
        funnel.takeRequest()
        assertEquals(listOf(2147400001), asked.alerts.map { it.id })
        assertEquals(1766300000L, asked.alerts[0].atS)
    }

    /** Between the watch and a stand-in server: what the watch sends is counted. */
    private class Relay(host: String, to: Int) : AutoCloseable {
        private val listening = java.net.ServerSocket(0, 50, InetAddress.getByName(host))
        private val open = java.util.concurrent.CopyOnWriteArrayList<java.net.Socket>()
        val port get() = listening.localPort
        @Volatile var sent = 0L
        init {
            kotlin.concurrent.thread(isDaemon = true) {
                while (true) {
                    val watch = runCatching { listening.accept() }.getOrNull() ?: break
                    val server = java.net.Socket(host, to)
                    open += watch; open += server
                    pipe(watch, server, counted = true); pipe(server, watch, counted = false)
                }
            }
        }
        private fun pipe(from: java.net.Socket, to: java.net.Socket, counted: Boolean) = kotlin.concurrent.thread(isDaemon = true) {
            val buf = ByteArray(8192)
            runCatching {
                while (true) {
                    val n = from.getInputStream().read(buf)
                    if (n < 0) break
                    if (counted) sent += n
                    to.getOutputStream().write(buf, 0, n)
                }
            }
            runCatching { to.shutdownOutput() }
        }
        override fun close() { listening.close(); open.forEach { runCatching { it.close() } } }
    }

    // The app's one client pings every 8 s, for the voice channel's sake (PuckClient: a link that is gone is noticed). A
    // config check's HTTP/2 connection, made with it and kept for the next 5 minutes, was pinged all that time too: with
    // the printer alerts' background check every 20 s to 5 minutes, the watch's radio was never left alone.
    @Test fun `a check leaves nothing talking on the network behind it`() {
        val h2 = MockWebServer().apply {
            useHttps(HandshakeCertificates.Builder().heldCertificate(cert, ca.certificate).build().sslSocketFactory(), false)
            protocols = listOf(okhttp3.Protocol.HTTP_2, okhttp3.Protocol.HTTP_1_1)
        }
        var protocol: okhttp3.Protocol? = null
        val asTheApp = http.newBuilder().pingInterval(100, java.util.concurrent.TimeUnit.MILLISECONDS)   // (8 s in the app)
            .addNetworkInterceptor { chain -> protocol = chain.connection()?.protocol(); chain.proceed(chain.request()) }.build()
        try {
            Relay(h2.hostName, h2.port).use { relay ->
                h2.enqueue(MockResponse().setBody("""{"websocket": {"url": "wss://localhost:${relay.port}/xiaozhi/v1/", "token": "a"}}"""))
                val check = ServerCheck("http://localhost:${lan.port}", "https://localhost:${relay.port}", watch, "test")
                runBlocking { check.away(asTheApp, alerts = true) }
                assertEquals(okhttp3.Protocol.HTTP_2, protocol)
                Thread.sleep(150)   // (what belongs to the answer itself)
                val after = relay.sent
                Thread.sleep(1000)
                assertEquals("bytes sent to the server after the check was over", after, relay.sent)
            }
        } finally {
            h2.shutdown()
        }
    }

    @Test fun `unpaired on the server, it knows`() {
        watch.paired = true
        funnel.enqueue(MockResponse().setResponseCode(403).setBody("""{"error": "not paired", "pair_code": "<b>"}"""))
        assertTrue(refused { check.away(http) } is ServerCheck.NotPaired)
        assertFalse(watch.paired)
        assertEquals("", check.code.value)
        watch.paired = true   // and when too many are waiting for it to give out a code
        funnel.enqueue(MockResponse().setResponseCode(429).setBody("""{"error": "pairing busy"}"""))
        assertTrue(refused { check.away(http) } is ServerCheck.NotPaired)
        assertFalse(watch.paired)
    }

    @Test fun `trouble on the way is not being unpaired`() {
        watch.paired = true
        for (status in listOf(302, 401, 429, 502, 503)) {
            funnel.enqueue(MockResponse().setResponseCode(status).setHeader("Location", "https://elsewhere.example/"))
            refused { check.away(http) }
        }
        for (body in listOf("", "<script>", "[]", "{}", """{"error": "forbidden"}""")) {   // not the server's words
            funnel.enqueue(MockResponse().setResponseCode(403).setBody(body))
            assertFalse(refused { check.away(http) } is ServerCheck.NotPaired)
        }
        funnel.enqueue(MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST))
        refused { check.away(http) }
        assertTrue(watch.paired)
    }

    @Test fun `someone else's certificate never sees the key`() {
        refused { check.away(OkHttpClient()) }   // doesn't trust this CA, as a hotel's login page
        assertEquals(0, funnel.requestCount)
    }

    @Test fun `nonsense is refused`() {
        for (body in listOf("", "[]", "{}", """{"websocket": {"url": "wss://x/", "token": "t"}}""", "x".repeat(40_000))) {
            lanAnswers(body) { null }
            refused { check.home(http) { true } }
        }
    }

    @Test fun `only over https`() {
        refused { ServerCheck("http://a", "http://b", watch, "test") }
    }

    @Test fun `an app built with no way from away still works at home, and says so from away`() {
        val noAway = ServerCheck("http://localhost:${lan.port}", "", watch, "test")
        val e = refused { noAway.away(http) }
        assertTrue(e.toString(), e is ServerCheck.NoAway)
        assertEquals(0, funnel.requestCount)
    }

    @Test fun `with no address found yet, home is not tried`() {
        val nowhere = ServerCheck({ "http://" }, "https://localhost:${funnel.port}", watch, "test")
        refused { nowhere.home(http) { true } }
        assertEquals(0, lan.requestCount)
    }

    @Test fun `the address is the one found as it is now, not when it was made`() = runBlocking {
        var at = "http://localhost:1"
        val moving = ServerCheck({ at }, "https://localhost:${funnel.port}", watch, "test")
        at = "http://localhost:${lan.port}"
        lanAnswers { null }
        assertEquals("ws://localhost:${lan.port}/xiaozhi/v1/", moving.home(http) { true }.url)
    }

    @Test fun `which Puck is tried first, of those found - only an order, never a reason to believe one`() {
        val names = listOf("Puck 0123", "Puck c0ff", "Puck c0ff (2)")
        assertEquals("the one named after the id it answered for", 1, Finder.next(names, "c0ffee123456"))
        assertEquals("with none, the first found", 0, Finder.next(names, ""))
        assertEquals("with that one gone, the first found", 0, Finder.next(listOf("Puck 0123"), "c0ffee123456"))
        assertEquals("192.168.1.42:8000", Finder.Found("192.168.1.42", 8000, "c0ffee123456").address)
    }

    @Test fun `the voice goes where the question went, and nowhere else`() {
        lanAnswers("""{"websocket": {"url": "ws://192.168.1.66:8000/xiaozhi/v1/", "token": "t"}}""") { null }
        assertTrue(refused { check.home(http) { true } }.toString(), refused { check.home(http) { true } }.message!!.contains("somewhere else"))
        lanAnswers("""{"websocket": {"url": "ws://attacker.example:80/xiaozhi/v1/", "token": "t"}}""") { null }
        refused { check.home(http) { true } }
        funnel.enqueue(MockResponse().setBody("""{"websocket": {"url": "wss://elsewhere.example/xiaozhi/v1/", "token": "a"}}"""))
        assertTrue(refused { check.away(http) }.message!!.contains("somewhere else"))
        assertFalse("not paired by an answer it refused", watch.paired)
        // Asked by name, a server names itself by the address it was reached on (server: server_host): that is where it was.
        lanAnswers("""{"websocket": {"url": "ws://127.0.0.1:${lan.port}/xiaozhi/v1/", "token": "t"}}""") { null }
        assertEquals("ws://127.0.0.1:${lan.port}/xiaozhi/v1/", runBlocking { check.home(http) { true } }.url)
    }

    @Test fun `an address found on the network counts only with a signed answer, paired or not`() = runBlocking {
        lanAnswers { null }
        assertTrue(refused { check.home(http, "http://localhost:${lan.port}", signedOnly = true) { true } } is ServerCheck.NotOurs)
        lanAnswers { sign(it, lanReply) }
        assertEquals("t", check.home(http, "http://localhost:${lan.port}", signedOnly = true) { true }.token)
    }

    @Test fun `paired, every question at home proves the watch holds its key`() {
        watch.paired = true
        lanAnswers { sign(it, lanReply) }
        runBlocking { check.home(http) { true } }
        val asked = lan.takeRequest()
        val nonce = asked.getHeader("X-Puck-Nonce")!!
        // Worked out here, not by the watch's code: HMAC-SHA256 with the key's 32 bytes, of "proof:" + nonce + "\n" + Device-Id.
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(watch.key.chunked(2).map { it.toInt(16).toByte() }.toByteArray(), "HmacSHA256"))
        val expected = mac.doFinal(("proof:" + nonce + "\n" + asked.getHeader("Device-Id")).toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
        assertEquals(expected, asked.getHeader("X-Puck-Proof"))
        assertEquals(watch.deviceId, asked.getHeader("Device-Id"))
    }

    @Test fun `unpaired, it proves nothing - its key isn't on the server`() {
        lanAnswers { null }
        runBlocking { check.home(http) { true } }
        assertNull(lan.takeRequest().getHeader("X-Puck-Proof"))
        funnel.enqueue(MockResponse().setBody(awayReply))
        runBlocking { check.away(http) }
        assertNull("away carries the key itself, over https", funnel.takeRequest().getHeader("X-Puck-Proof"))
    }

    // ---- a paired watch's voice token at home: worked out by both sides, never sent (server/README.md) ----

    // The server's own test has the same bytes (test_audit_blind_network.py, AProofPassedOn).
    @Test fun `the example that the server is held to as well - nonce, proof, signature and token`() = runBlocking {
        val example = object : ServerCheck.Who {
            override val deviceId = "0a:bb:cc:dd:ee:01"
            override val clientId = "test"
            override val key = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
            override var paired = true
        }
        val body = """{"websocket": {"url": "ws://192.168.1.10:8000/xiaozhi/v1/", "salt": "ffeeddccbbaa99887766554433221100"}, """ +
            """"server_time": {"timestamp": 1798000000000, "timezone_offset": 0}, "firmware": {"version": "1.8.0", "url": ""}}"""
        assertEquals(216, body.length)
        var asked: okhttp3.Request? = null
        val puck = OkHttpClient.Builder().addInterceptor { chain ->   // (at an address that isn't here: answered on the way out)
            asked = chain.request()
            okhttp3.Response.Builder().request(chain.request()).protocol(okhttp3.Protocol.HTTP_1_1).code(200).message("OK")
                .header("X-Puck-Sig", "dbcfa005dd617eb4d8d9fe5f72a0e7189043be423c653efce052247f8e8c41e9").body(body.toResponseBody()).build()
        }.build()
        val itsCheck = ServerCheck("http://192.168.1.10:8000", "", example, "test").apply { random = { "00112233445566778899".take(2 * it) } }
        val voice = itsCheck.home(puck) { false }
        assertEquals("5ea1ed5ea1ed00112233445566778899", asked!!.header("X-Puck-Nonce"))
        assertEquals("3ec32c9162bf66e4fa2bf7b7f14f3be946daa38a4863be35b818034a3a0839da", asked!!.header("X-Puck-Proof"))
        assertEquals("ws://192.168.1.10:8000/xiaozhi/v1/", voice.url)
        assertEquals("5eb399c4ebce220fede7222dcac62a72f1c281e648b66839c0411cee51a71eab", voice.token)
    }

    private fun salted(salt: String, more: String = "") = """{"websocket": {"url": "ws://localhost:${lan.port}/xiaozhi/v1/", "salt": "$salt"$more}}"""
    private val salt = "00ff".repeat(8)

    @Test fun `paired, its nonce asks for that, with a new number every time - unpaired it never does`() {
        watch.paired = true
        lanAnswers { sign(it, lanReply) }
        val nonces = List(3) { runBlocking { check.home(http) { true } }; lan.takeRequest().getHeader("X-Puck-Nonce")!! }
        assertTrue("$nonces", nonces.all { it.matches(Regex("5ea1ed5ea1ed[0-9a-f]{20}")) } && nonces.toSet().size == 3)
        watch.paired = false
        lanAnswers { null }
        repeat(3) {
            runBlocking { check.home(http) { true } }
            val asked = lan.takeRequest()
            assertNull(asked.getHeader("X-Puck-Proof"))
            assertTrue(asked.getHeader("X-Puck-Nonce")!!.let { n -> n.matches(Regex("[0-9a-f]{32}")) && !n.startsWith("5ea1ed5ea1ed") })
        }
    }

    // The wish without its proof is refused by the server, as one that somebody on the way took out (403).
    @Test fun `paired or unpaired by another answer meanwhile - the wish and its proof go out together, or neither`() {
        lanAnswers { sign(it, lanReply) }
        for (first in listOf(true, false)) {
            var reads = 0
            val changing = object : ServerCheck.Who by watch { override var paired: Boolean
                get() = (reads++ % 2 == 0) == first
                set(_) {} }
            runCatching { runBlocking { ServerCheck("http://localhost:${lan.port}", "", changing, "test").home(http) { true } } }
            val asked = lan.takeRequest()
            assertEquals("${asked.headers}", asked.getHeader("X-Puck-Proof") != null, asked.getHeader("X-Puck-Nonce")!!.startsWith("5ea1ed5ea1ed"))
        }
    }

    @Test fun `a server from before that sends its token, and that is taken as ever`() = runBlocking {
        watch.paired = true
        lanAnswers { sign(it, lanReply) }
        assertEquals("t", check.home(http) { true }.token)
        assertEquals("t", check.home(http, "http://localhost:${lan.port}", signedOnly = true) { true }.token)
        lanAnswers(salted(salt, """, "token": "t"""")) { sign(it, salted(salt, """, "token": "t"""")) }   // (both: no server does)
        assertEquals("the one that wasn't sent", 64, check.home(http) { true }.token.length)
    }

    @Test fun `a salt counts only in a signed answer to a question that carried a proof, and only a whole one`() {
        lanAnswers(salted(salt)) { null }
        refused { check.home(http) { true } }   // unpaired, not signed
        assertFalse(watch.paired)
        lanAnswers(salted(salt)) { sign(it, salted(salt)) }
        refused { check.home(http) { true } }   // signed, but the watch didn't know yet that it is paired, and proved nothing
        assertTrue("(it does now)", watch.paired)
        assertEquals(64, runBlocking { check.home(http) { true } }.token.length)
        lanAnswers(salted(salt)) { null }
        assertTrue(refused { check.home(http) { true } } is ServerCheck.NotOurs)
        for (bad in listOf("", "00", salt.dropLast(1), salt + "0", salt.uppercase(), salt.dropLast(1) + "g", "$salt\\n")) {
            lanAnswers(salted(bad)) { sign(it, salted(bad)) }
            val e = refused { check.home(http) { true } }
            assertTrue("'$bad': $e", e is IOException && "isn't Puck's" in e.message!!)
        }
        funnel.enqueue(MockResponse().setBody(salted(salt).replace("ws://localhost:${lan.port}", "wss://localhost:${funnel.port}")))
        refused { check.away(http) }   // from away the token comes over https, as ever
    }

    @Test fun `unpaired, an unsigned answer counts only from an address on the watch's own Wi-Fi`() {
        lanAnswers { null }
        var from = ""
        val e = refused { check.home(http) { from = it; false } }
        assertTrue(e.toString(), e is ServerCheck.NotHere)
        assertEquals("the address it came from, not the name asked", "127.0.0.1", from)
        assertEquals("t", runBlocking { check.home(http) { it == "127.0.0.1" } }.token)
        watch.paired = true   // signed, it is ours wherever it came from
        lanAnswers { sign(it, lanReply) }
        assertEquals("t", runBlocking { check.home(http) { false } }.token)
    }

    @Test fun `asked by name, the voice is held to the address that answered for it`() {
        lanAnswers { null }   // "ws://localhost:...": the name asked
        val byName = runBlocking { check.home(http) { true } }
        assertEquals("127.0.0.1", byName.pin)
        lanAnswers("""{"websocket": {"url": "ws://127.0.0.1:${lan.port}/xiaozhi/v1/", "token": "t"}}""") { null }
        assertNull("an address already", runBlocking { check.home(http) { true } }.pin)
        funnel.enqueue(MockResponse().setBody(awayReply))
        assertNull("away, the certificate holds the name", runBlocking { check.away(http) }.pin)
    }

    @Test fun `an away address set up later is held to https as well`() {
        var at = "http://127.0.0.1:1"   // (nothing there: what matters is that it isn't even tried)
        val set = ServerCheck({ "http://localhost:${lan.port}" }, { at }, watch, "test")
        assertTrue(refused { set.away(http) }.message!!.contains("https only"))
        at = ""
        assertTrue(refused { set.away(http) } is ServerCheck.NoAway)
        assertEquals(0, funnel.requestCount)
    }

    @Test fun `is this the home network`() {
        fun on(address: String, prefix: Int) =
            ServerCheck.onSameNetwork("192.168.1.10:8000", listOf(InetAddress.getByName("fe80::1") to 64, InetAddress.getByName(address) to prefix))
        assertTrue(on("192.168.1.140", 24))
        assertTrue(on("192.168.0.9", 16))
        assertTrue(on("192.168.1.14", 29))
        assertFalse(on("192.168.1.140", 27))
        assertFalse(on("192.168.0.9", 24))
        assertFalse(on("10.0.0.2", 8))
        assertFalse(ServerCheck.onSameNetwork("192.168.1.10:8000", emptyList()))
        assertTrue(ServerCheck.onSameNetwork("puck-server.local:8000", emptyList()))
    }

    @Test fun `the first way that works wins and the others are called off`() = runBlocking {
        val calledOff = CompletableDeferred<Unit>()
        val got = withTimeout(5000) {
            firstOf<String>(50, { try { awaitCancellation() } finally { calledOff.complete(Unit) } }, { "second" })
        }
        assertEquals("second", got)
        assertTrue(calledOff.isCompleted)
    }

    @Test fun `the first is preferred while its head start lasts`() = runBlocking {
        assertEquals("first", firstOf(2000, { delay(30); "first" }, { fail("not needed"); "second" }))
    }

    @Test fun `a failure starts the next at once`() = runBlocking {
        assertEquals("second", withTimeout(2000) { firstOf(60_000, { throw IOException("no") }, { "second" }) })
    }

    @Test fun `a late first still wins when the second fails`() = runBlocking {
        assertEquals("first", withTimeout(5000) { firstOf(20, { delay(200); "first" }, { throw IOException("no") }) })
    }

    @Test fun `a way that times out is a failure, not the end`() = runBlocking {
        assertEquals("second", firstOf(60_000, { withTimeout(20) { awaitCancellation() } }, { "second" }))
        val e = refused { firstOf<Unit>(10, { withTimeout(20) { awaitCancellation() } }) }
        assertTrue(e is IOException)
    }

    @Test fun `when all fail, every reason is told`() {
        val e = refused { firstOf<Unit>(60_000,
            { firstOf(60_000, { throw IOException("home") }, { throw ServerCheck.NotPaired() }) },
            { throw IOException("phone") }) }
        assertEquals(listOf("home", "not paired with the server", "phone"), e.failures().map { it.message })
        assertTrue(e.failures()[1] is ServerCheck.NotPaired)
    }

    @Test fun `called off from outside, it stops`() {
        val e = refused { withTimeout(50) { firstOf<Unit>(10, { awaitCancellation() }, { awaitCancellation() }) } }
        assertTrue(e is TimeoutCancellationException)
    }

    @Test fun `wifi that is up goes first, and while it sleeps the phone does`() {
        assertEquals(Prefer.Order(wifiFirst = true, headStartMs = Prefer.FIRST_MS), Prefer.order(wifiUp = true, paired = true))
        assertEquals(Prefer.Order(wifiFirst = false, headStartMs = Prefer.FIRST_MS), Prefer.order(wifiUp = false, paired = true))
        assertTrue("the other way is tried soon", Prefer.FIRST_MS <= 1000)
    }

    /** From away an unpaired watch gets a code and no answer: sent there first, its question went the long way round. */
    @Test fun `an unpaired watch goes by wifi, asleep or not`() {
        for (up in listOf(true, false))
            assertEquals(Prefer.Order(wifiFirst = true, headStartMs = Prefer.UNPAIRED_MS), Prefer.order(wifiUp = up, paired = false))
    }

    /** A conversation's check from away and its voice channel: one connection for both (2026-12-24: two of the six round
     *  trips between a tap and being heard went on the second one's TCP and TLS). */
    @Test fun `from away the voice goes over the connection that the check was made on`() = runBlocking {
        watch.paired = true
        funnel.enqueue(MockResponse().setBody(awayReply))
        val open = CompletableDeferred<Boolean>()
        funnel.enqueue(MockResponse().withWebSocketUpgrade(object : okhttp3.WebSocketListener() {}))
        val voice = check.away(http)
        val socket = http.newWebSocket(okhttp3.Request.Builder().url(voice.url).header("Authorization", "Bearer ${voice.token}").build(),
            object : okhttp3.WebSocketListener() {
                override fun onOpen(webSocket: okhttp3.WebSocket, response: okhttp3.Response) { open.complete(true) }
                override fun onFailure(webSocket: okhttp3.WebSocket, t: Throwable, response: okhttp3.Response?) { open.completeExceptionally(t) }
            })
        try {
            assertTrue(withTimeout(5000) { open.await() })
            val asked = funnel.takeRequest(); val spoken = funnel.takeRequest()
            assertEquals("/xiaozhi/ota/", asked.path); assertEquals("/xiaozhi/v1/", spoken.path)
            assertEquals("the first on its connection", 0, asked.sequenceNumber)
            assertEquals("the second on the same one", 1, spoken.sequenceNumber)
        } finally { socket.cancel() }
    }

    @Test fun `what a start took is told in numbers, and only of an app the tap began`() {
        var at = 5_000L
        val start = Start { at }
        start.wifi(up = false); at += 740; start.found(wifi = false); at += 310
        val told = start.json()
        assertEquals(setOf("over", "wifi_up", "found_ms", "open_ms"), told.keys().asSequence().toSet())
        assertEquals("phone", told.getString("over")); assertEquals(false, told.getBoolean("wifi_up"))
        assertEquals(740, told.getInt("found_ms")); assertEquals(1050, told.getInt("open_ms"))
        val cold = Start(appMs = 620) { at }.apply { wifi(up = true); found(wifi = true) }.json()
        assertEquals(620, cold.getInt("app_ms")); assertEquals("wifi", cold.getString("over")); assertEquals(true, cold.getBoolean("wifi_up"))
    }
}
