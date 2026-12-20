package net.puck.watch

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.OkHttpClient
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

    private val lanReply = """{"websocket": {"url": "ws://192.168.1.10:8000/xiaozhi/v1/", "token": "t"}}"""
    private val awayReply = """{"websocket": {"url": "wss://h.ts.net/xiaozhi/v1/", "token": "a"}}"""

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
        assertEquals("t", check.home(http).token)
        assertFalse(watch.paired)
        assertNull(lan.takeRequest().getHeader("X-Puck-Key"))
    }

    @Test fun `a signed answer at home says it is paired`() = runBlocking {
        lanAnswers { sign(it, lanReply) }
        check.home(http)
        assertTrue(watch.paired)
    }

    @Test fun `once paired, only our server counts at home`() {
        watch.paired = true
        lanAnswers { null }
        refused { check.home(http) }
        lanAnswers { sign(it, lanReply, "ff".repeat(32)) }
        refused { check.home(http) }
        lanAnswers { sign("00".repeat(16), lanReply) }   // a real answer, overheard earlier
        refused { check.home(http) }
        lanAnswers(lanReply.replace("192.168.1.10", "192.168.1.30")) { sign(it, lanReply) }
        refused { check.home(http) }
        lanAnswers { sign(it, lanReply) }
        runBlocking { check.home(http) }
        assertTrue(watch.paired)
    }

    @Test fun `from away the code is shown until it is paired`() = runBlocking {
        funnel.enqueue(MockResponse().setResponseCode(403).setBody("""{"error": "not paired", "pair_code": "4F2A91"}"""))
        assertTrue(refused { check.away(http) } is ServerCheck.NotPaired)
        assertEquals("4F2A91", check.code.value)
        assertEquals(watch.key, funnel.takeRequest().getHeader("X-Puck-Key"))
        funnel.enqueue(MockResponse().setBody(awayReply))
        assertEquals("wss://h.ts.net/xiaozhi/v1/", check.away(http).url)
        assertTrue(watch.paired)
        assertEquals("", check.code.value)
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
            refused { check.home(http) }
        }
    }

    @Test fun `only over https`() {
        refused { ServerCheck("http://a", "http://b", watch, "test") }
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
}
