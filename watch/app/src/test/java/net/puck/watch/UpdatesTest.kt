package net.puck.watch

import fakes.FakeContext
import fakes.World
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.runBlocking
import net.puck.watch.PuckClient.Phase
import net.puck.watch.Updater.Back
import net.puck.watch.Updater.Place
import net.puck.watch.Updater.Step
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import okio.Buffer
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/** The app's own update (Updates.kt): when it goes in, when it doesn't, and how it gets here. The long times pass by the
 *  stand-in watch's own clock (TheWatch.ahead), the short ones in this test's. */
class UpdatesTest {
    private val dir: File = Files.createTempDirectory("update").toFile()
    private val unexpected = CopyOnWriteArrayList<Throwable>()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO + CoroutineExceptionHandler { _, e -> unexpected += e })
    private val web = MockWebServer()
    private val asked = CopyOnWriteArrayList<RecordedRequest>()
    private val data = ByteArray(300_000).also { java.util.Random(5).nextBytes(it) }
    @Volatile private var file: (RecordedRequest) -> MockResponse = ::whole
    private val http = OkHttpClient()
    private val watch = TheWatch()
    private val screen = TheScreen()
    private val puck = updater()

    private fun updater(ground: Ground = watch) =
        Updater(ground, scope, Updater.Times(look = 40, face = 300, open = 2_000, answer = 2_000, slow = 500, stall = 1_500, install = 1_500))

    init {
        web.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse { asked += request; return file(request) }
        }
        web.start()
    }

    /** As the server gives it: all of it, or the rest of it (app.watch_app_download). */
    private fun whole(r: RecordedRequest, of: ByteArray = data): MockResponse {
        val from = r.getHeader("Range")?.removePrefix("bytes=")?.removeSuffix("-")?.toInt() ?: 0
        return MockResponse().setResponseCode(if (from > 0) 206 else 200).setBody(Buffer().write(of, from, of.size - from))
    }

    private fun offer(version: String = "1.13.0", code: Long = 40, of: ByteArray = data, hold: String = ""): Offer {
        val sha = java.security.MessageDigest.getInstance("SHA-256").digest(of).joinToString("") { "%02x".format(it) }
        return Offer(version, code, of.size.toLong(), sha, web.url("/puck/watch/$sha.apk").toString(), hold)
    }
    private fun found(o: Offer? = offer(), alone: Boolean = true) = Found(o, http, alone)

    private inner class TheWatch : Ground {
        override var code = 39L
        override var version = "1.12.0"
        override val dir get() = this@UpdatesTest.dir
        /** How much later it is on this watch. */
        @Volatile var ahead = 0L
        override fun up() = System.nanoTime() / 1_000_000 + ahead
        override fun now() = System.currentTimeMillis() + ahead + clock
        @Volatile var clock = 0L   // how wrong it goes
        val checks = AtomicInteger()
        @Volatile var says: () -> Found? = { null }
        override suspend fun check(): Found? { checks.incrementAndGet(); delay(20); return says() }
        @Volatile var isWrong = ""
        /** Android takes so long to look at a file, and nothing stops it. */
        @Volatile var looksFor = 0L
        @Volatile var looking = false
        override fun wrong(apk: File, o: Offer): String { looking = true; Thread.sleep(looksFor); looking = false; return isWrong }
        @Volatile var inTheWay = ""
        override fun busy(why: Updater.Why) = inTheWay
        @Volatile var isIdle = false
        override fun idle() = isIdle
        override fun about(): JSONObject = JSONObject().put("can", true).put("android", 37).put("signer", "ab")
        override fun written() { did += "written" }
        val locks = AtomicInteger()
        override fun awake(mostMs: Long): () -> Unit { locks.incrementAndGet(); return { locks.decrementAndGet() } }
        /** What Android says to an update; null: it goes in, and this app is stopped in the middle of it. */
        @Volatile var refuses: String? = null
        val put = CopyOnWriteArrayList<String>()
        /** How the app is to come back, as it stands written; and as it stood when Android got it. */
        fun after() = runCatching { JSONObject(File(dir, "after.json").readText()) }.getOrNull()
        @Volatile var back = ""
        val over = CompletableDeferred<Unit>()   // the test is
        /** What happens between the word that it goes in and the moment in which Android has it. */
        @Volatile var meanwhile: () -> Unit = {}
        /** Android was told that somebody waits. */
        @Volatile var quickly: Boolean? = null
        override suspend fun install(apk: File, o: Offer, quick: Boolean, waits: () -> String): String {
            quickly = quick
            assertEquals("the file that was offered", o.sha256, Updater.sha256(apk))
            meanwhile(); waits().let { if (it.isNotEmpty()) return it }
            back = after()!!.getString("back")
            put += o.version
            refuses?.let { delay(50); return it }
            over.await()
            return "the test is over"
        }
    }
    private val did = CopyOnWriteArrayList<String>()

    private inner class TheScreen : Front {
        override val phase = MutableStateFlow(Phase.Idle)
        @Volatile override var plain = true
        @Volatile var inTheWay = ""
        override fun busy(why: Updater.Why, seen: Boolean) = inTheWay
        override fun tell(state: String, o: Offer) { did += "$state ${o.version}" }
        override fun leave() { did += "left"; phase.value = Phase.Idle }
        override fun talk() { did += "talks"; phase.value = Phase.Connecting }
        /** The tile's tap: the microphone is on, and Puck answers after a moment. */
        fun tap() { phase.value = Phase.Connecting }
        fun connected(o: Offer? = offer(), checked: Boolean = true) {
            phase.value = Phase.Listening; puck.opened(if (checked) found(o, alone = false) else null)
        }
    }

    @After fun down() {
        scope.cancel(); watch.over.complete(Unit); runCatching { web.shutdown() }
        waitFor("everything ended") { watch.locks.get() == 0 }
        dir.deleteRecursively()
        assertEquals("nothing thrown that nobody expected", emptyList<Throwable>(), unexpected)
    }
    private fun waitFor(what: String, ms: Long = 5_000, ok: () -> Boolean) {
        val end = System.nanoTime() + ms * 1_000_000
        while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what (face ${puck.face.value}, words '${puck.words.value}', did $did, put in ${watch.put}, asked ${asked.size})"); Thread.sleep(2) }
    }
    private fun stays(what: String, ms: Long = 300, ok: () -> Boolean) {
        val end = System.nanoTime() + ms * 1_000_000
        while (System.nanoTime() < end) { assertTrue("$what (face ${puck.face.value}, did $did, put in ${watch.put})", ok()); Thread.sleep(5) }
    }
    private fun word(say: String, more: String = "") = puck.heard(JSONObject("""{"type":"update","say":"$say"$more}"""))
    private val step get() = puck.face.value?.step
    /** Fetched in the background, with Puck not in front, and still in use a moment ago. */
    private fun fetchedAhead(o: Offer = offer()) {
        watch.says = { found(o) }
        puck.used()
        watch.ahead += 6_000   // (nobody needs Puck just now, but it hasn't been left alone for a minute)
        puck.checked(found(o))
        waitFor("fetched ahead") { File(dir, "${o.sha256}.apk").exists() }
    }
    /** So much later, with nobody at Puck. (What was under way has come to its end first, if it has one.) */
    private fun quietFor(ms: Long) {
        val end = System.nanoTime() + 600_000_000
        do Thread.sleep(60) while (watch.locks.get() > 0 && System.nanoTime() < end)
        watch.ahead += ms
    }

    // ---- at a wake ----

    @Test fun `woken to talk, with the update here - it is on the screen from the tap on, and goes in when nobody speaks`() {
        fetchedAhead()
        watch.inTheWay = "a test"; quietFor(120_000)   // (or it had gone in by itself by now)
        puck.front(screen); puck.at(Place.Seen)
        watch.inTheWay = ""
        screen.tap()
        waitFor("on the screen before Puck has answered") { step == Step.Ready }
        assertEquals("1.13.0", puck.face.value?.version)
        screen.connected()
        waitFor("said so to Puck") { did.contains("ready 1.13.0") }
        stays("not before Puck's word") { watch.put.isEmpty() && step == Step.Ready }
        word("go")
        waitFor("goes in") { watch.put.size == 1 }
        assertEquals(listOf("ready 1.13.0", "going 1.13.0", "left", "written"), did)
        assertEquals(Step.GoingIn, step)
        assertEquals("Talk", watch.after()!!.getString("back"))
        assertEquals("somebody waits", true, watch.quickly)
        assertEquals("fetched once", 1, asked.size)
        assertEquals("and not asked about again: the conversation's own check said it", 0, watch.checks.get())
    }

    @Test fun `tapped while it comes in the background - that ends first, and the update is there for this wake`() {
        val o = offer()
        puck.front(screen); puck.at(Place.Away)
        watch.says = { found(o) }; watch.looksFor = 500
        watch.ahead += 6_000
        puck.checked(found(o))
        waitFor("Android looks at the file") { watch.looking }
        watch.ahead += 120_000
        puck.at(Place.Seen); screen.tap(); screen.connected()   // (the screen, and the microphone right after it)
        waitFor("ready, or given up on") { did.any { it.startsWith("ready") || it.startsWith("not yet") } }
        assertEquals("ready 1.13.0", did.last())
        assertEquals("fetched once", 1, asked.size)
        word("go")
        waitFor("goes in") { watch.put.size == 1 }
    }

    @Test fun `woken to talk, with the update still to fetch - it comes, and then goes in`() {
        puck.front(screen); puck.at(Place.Away)
        file = { whole(it).throttleBody(100_000, 100, TimeUnit.MILLISECONDS) }
        screen.tap(); screen.connected()
        waitFor("coming") { step == Step.Coming && did.contains("coming 1.13.0") }
        waitFor("more and more of it") { (puck.face.value?.share ?: 0f) > 0.3f }
        waitFor("ready") { did.contains("ready 1.13.0") && step == Step.Ready }
        word("go")
        waitFor("goes in") { watch.put.size == 1 }
        assertEquals("Talk", watch.after()!!.getString("back"))
    }

    @Test fun `whoever begins to talk is answered first - and it goes in later, once Puck is left alone`() {
        puck.front(screen); puck.at(Place.Seen)
        watch.says = { found() }
        screen.tap(); screen.connected()
        waitFor("ready") { did.contains("ready 1.13.0") }
        word("wait")
        waitFor("off the screen") { puck.face.value == null }
        screen.phase.value = Phase.Speaking; Thread.sleep(50); screen.phase.value = Phase.Idle
        quietFor(90_000)
        stays("not a minute and a half later: they needed Puck") { watch.put.isEmpty() && puck.face.value == null }
        screen.tap(); screen.connected()
        stays("nor at the next tap: not on the screen again") { puck.face.value == null }
        screen.phase.value = Phase.Idle; Thread.sleep(50)
        puck.at(Place.Dark)
        quietFor(5 * 60_000)
        waitFor("by itself, after five minutes") { watch.put.size == 1 }
        assertEquals("Screen", watch.after()!!.getString("back"))
    }

    @Test fun `they talk while it comes - it breaks off, and goes on from there afterwards`() {
        puck.front(screen); puck.at(Place.Seen)
        watch.says = { found() }
        file = { whole(it).throttleBody(30_000, 100, TimeUnit.MILLISECONDS) }
        screen.tap(); screen.connected()
        waitFor("a part of it") { (puck.face.value?.share ?: 0f) > 0.2f }
        word("wait")
        screen.phase.value = Phase.Thinking
        waitFor("off the screen") { puck.face.value == null }
        Thread.sleep(150)
        val part = dir.listFiles()!!.single { it.name.endsWith(".part") }
        val had = part.length()
        assertTrue("$had", had in 60_000 until 300_000)
        quietFor(20_000)
        stays("nothing is fetched while they talk") { asked.size == 1 && part.length() == had }
        file = ::whole
        screen.phase.value = Phase.Idle; Thread.sleep(50)
        quietFor(20_000)
        waitFor("the rest of it") { puckHas(offer()) }
        assertEquals("bytes=$had-", asked.last().getHeader("Range"))
        assertTrue("but it hasn't gone in", watch.put.isEmpty())
    }
    private fun puckHas(o: Offer) = File(dir, "${o.sha256}.apk").exists()

    @Test fun `opened without a question - asked for, fetched and put in, first thing`() {
        watch.says = { found() }
        puck.front(screen)
        val began = System.nanoTime()
        puck.at(Place.Seen)
        waitFor("ready") { step == Step.Ready }
        waitFor("goes in") { watch.put.size == 1 }
        assertTrue("on the screen for a moment first", System.nanoTime() - began > 300 * 1_000_000L)
        assertEquals("Screen", watch.after()!!.getString("back"))
        assertEquals("one check is enough", 1, watch.checks.get())
    }

    /** "Updating" came up at a raise of the wrist, and went away again with nothing done. */
    @Test fun `at a wake with the update here and a robot running - not a word of it`() {
        fetchedAhead()
        watch.says = { found(offer(hold = "Jacques is running")) }
        watch.inTheWay = "a test"; quietFor(120_000); watch.inTheWay = ""
        puck.front(screen); puck.at(Place.Seen)
        stays("never on the screen") { puck.face.value == null }
        waitFor("asked") { watch.checks.get() > 0 }
        puck.at(Place.Dark); quietFor(61_000); puck.at(Place.Seen); screen.tap()
        stays("nor from the tap on: it was so a minute ago") { puck.face.value == null }
        assertTrue(watch.put.isEmpty())
    }

    @Test fun `with no update, a wake right after the last check asks for none`() {
        watch.says = { found(null) }
        puck.front(screen); puck.at(Place.Away)
        watch.ahead += 61_000; puck.checked(found(null))
        puck.at(Place.Seen)
        stays("known a moment ago") { watch.checks.get() == 0 }
        puck.at(Place.Dark); watch.ahead += 61_000; puck.at(Place.Seen)
        waitFor("asked") { watch.checks.get() == 1 }
    }

    @Test fun `only a use after a while is a wake`() {
        puck.front(screen); puck.at(Place.Seen)
        waitFor("asked") { watch.checks.get() == 1 && watch.locks.get() == 0 }
        watch.says = { found() }
        puck.at(Place.Dark); quietFor(20_000); puck.at(Place.Seen)
        stays("the wrist raised again after 20 s") { watch.checks.get() == 1 && puck.face.value == null }
        puck.at(Place.Dark); quietFor(61_000); puck.at(Place.Seen)
        waitFor("a wake") { watch.put.size == 1 }
        assertEquals("Screen", watch.back)
    }

    @Test fun `not now - off the screen for an hour, and by itself once Puck is left alone`() {
        fetchedAhead()
        watch.inTheWay = "a test"; quietFor(120_000)
        puck.front(screen); puck.at(Place.Seen); watch.inTheWay = ""
        screen.tap(); screen.connected()
        waitFor("ready") { did.contains("ready 1.13.0") }
        puck.notNow()
        waitFor("off the screen") { puck.face.value == null }
        assertTrue("Puck knows", did.contains("later 1.13.0"))
        word("go")   // (on its way already)
        stays("not now") { watch.put.isEmpty() }
        screen.phase.value = Phase.Idle; puck.at(Place.Away)
        quietFor(4 * 60_000L)
        stays("they may still need Puck") { watch.put.isEmpty() }
        quietFor(70_000)
        waitFor("by itself") { watch.put.size == 1 }
        assertEquals("Puck wasn't on the screen", "Not", watch.after()!!.getString("back"))
        assertEquals("nobody waits: all of it at once", false, watch.quickly)
    }

    @Test fun `not now by voice, until a time - not before it, however long Puck is left alone`() {
        fetchedAhead()
        puck.front(screen)
        val at = (watch.now() / 1000) + 3 * 3600
        word("later", ""","at":$at""")
        quietFor(2 * 3_600_000L)
        puck.checked(found())
        stays("two hours later") { watch.put.isEmpty() }
        puck.at(Place.Seen)
        stays("nor at a wake") { watch.put.isEmpty() && puck.face.value == null }
        puck.at(Place.Dark)
        quietFor(3_600_000L + 60_000)
        waitFor("then") { watch.put.size == 1 }
    }

    @Test fun `the server hangs up on a silence while it comes - it goes in all the same`() {
        puck.front(screen); puck.at(Place.Away)
        watch.says = { found() }
        file = { whole(it).throttleBody(60_000, 100, TimeUnit.MILLISECONDS) }
        screen.tap(); screen.connected()
        puck.at(Place.Seen)
        waitFor("coming") { (puck.face.value?.share ?: 0f) > 0.1f }
        screen.phase.value = Phase.Idle
        waitFor("goes in") { watch.put.size == 1 }
        assertEquals("nobody listens any more", "Screen", watch.after()!!.getString("back"))
        assertEquals("asked whether it had better wait", 1, watch.checks.get())
        assertFalse(did.contains("ready 1.13.0"))
    }

    @Test fun `a thin link - nobody is kept waiting`() {
        puck.front(screen); puck.at(Place.Seen)
        file = { whole(it).throttleBody(500, 100, TimeUnit.MILLISECONDS) }   // (a minute for all of it)
        screen.tap(); screen.connected()
        waitFor("coming") { step == Step.Coming }
        waitFor("given up on for now") { did.contains("not yet 1.13.0") && puck.face.value == null }
        assertEquals("Puck listens on", Phase.Listening, screen.phase.value)
        val had = dir.listFiles()!!.single { it.name.endsWith(".part") }.length()
        assertTrue("$had", had > 0)
        file = ::whole
        watch.says = { found() }
        screen.phase.value = Phase.Idle; Thread.sleep(50)
        quietFor(10_000)
        waitFor("fetched when nobody waits") { puckHas(offer()) }
        assertTrue(asked.last().getHeader("Range")!!.startsWith("bytes="))
    }

    @Test fun `a link that hangs is given up on too`() {
        puck.front(screen); puck.at(Place.Seen)
        file = { MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE) }
        screen.tap(); screen.connected()
        waitFor("given up on for now") { did.contains("not yet 1.13.0") && puck.face.value == null }
    }

    @Test fun `left in the middle of it - it doesn't take the screen from what they left it for`() {
        fetchedAhead()
        watch.inTheWay = "a test"; quietFor(120_000)
        puck.front(screen); puck.at(Place.Seen); watch.inTheWay = ""
        screen.tap(); screen.connected()
        waitFor("ready") { step == Step.Ready }
        screen.phase.value = Phase.Idle; puck.at(Place.Away)
        word("go")
        waitFor("off the screen") { puck.face.value == null }
        stays("not in") { watch.put.isEmpty() }
        quietFor(61_000)
        waitFor("a minute later, in the background") { watch.put.size == 1 }
        assertEquals("Not", watch.after()!!.getString("back"))
    }

    @Test fun `an alert or a lab note that goes on isn't a wake`() {
        fetchedAhead()
        watch.inTheWay = "a test"; quietFor(120_000)
        puck.front(screen); puck.at(Place.Away); watch.inTheWay = ""
        screen.plain = false
        screen.tap(); screen.connected()
        stays("nothing over it") { puck.face.value == null && watch.put.isEmpty() && did.isEmpty() }
    }

    @Test fun `woken to talk while something is in the way - not a word of it`() {
        fetchedAhead()
        watch.inTheWay = "a timer that is about to go off"; quietFor(120_000)
        puck.front(screen); puck.at(Place.Seen)
        screen.tap(); screen.connected()
        stays("neither on the screen nor told to Puck", 600) { puck.face.value == null && did.isEmpty() && watch.put.isEmpty() }
        watch.inTheWay = ""; screen.phase.value = Phase.Idle; puck.at(Place.Away); quietFor(61_000)
        waitFor("afterwards") { watch.put.size == 1 }
    }

    @Test fun `an answer that can't be trusted names no update`() {
        puck.front(screen); puck.at(Place.Seen)
        screen.tap(); screen.connected(checked = false)
        stays("nothing") { puck.face.value == null && asked.isEmpty() && did.isEmpty() }
    }

    @Test fun `the conversation never comes - it isn't on the screen for long`() {
        fetchedAhead()
        watch.inTheWay = "a test"; quietFor(120_000)
        puck.front(screen); puck.at(Place.Seen); watch.inTheWay = ""
        screen.tap()
        waitFor("on the screen") { step == Step.Ready }
        waitFor("not for good") { puck.face.value == null }
        screen.connected()
        waitFor("there after all") { step == Step.Ready && did.contains("ready 1.13.0") }
        screen.phase.value = Phase.Error
        waitFor("lost") { puck.face.value == null }
        stays("nothing goes in") { watch.put.isEmpty() }
    }

    @Test fun `Puck answers with something else than its word`() {
        fetchedAhead()
        watch.inTheWay = "a test"; quietFor(120_000)
        puck.front(screen); puck.at(Place.Seen); watch.inTheWay = ""
        screen.tap(); screen.connected()
        waitFor("ready") { did.contains("ready 1.13.0") }
        waitFor("not on the screen for good") { puck.face.value == null }
        assertTrue(watch.put.isEmpty())
        puck.heard(JSONObject("""{"type":"update"}""")); puck.heard(JSONObject("""{"type":"update","say":["go"]}"""))
        assertTrue(watch.put.isEmpty())
    }

    // ---- by itself ----

    @Test fun `found in the background - fetched, and in, with nobody there`() {
        watch.says = { found() }
        puck.checked(found())
        waitFor("goes in") { watch.put.size == 1 }
        assertNull("nothing on the screen", puck.face.value)
        assertEquals("Not", watch.after()!!.getString("back"))
        assertEquals(1, watch.locks.get())   // (kept awake until it is in)
    }

    @Test fun `with Puck in front and the wrist down it is back in front afterwards`() {
        puck.front(screen); puck.at(Place.Dark)
        puck.checked(found())
        waitFor("goes in") { watch.put.size == 1 }
        assertEquals("Screen", watch.after()!!.getString("back"))
        assertNull(puck.face.value)
    }

    @Test fun `lit and in front, though nobody touches it - on the screen first`() {
        puck.front(screen); puck.at(Place.Seen)
        waitFor("asked at the wake") { watch.checks.get() == 1 && watch.locks.get() == 0 }
        quietFor(30_000)
        watch.says = { found() }
        puck.checked(found())
        waitFor("fetched") { puckHas(offer()) }
        stays("they looked half a minute ago") { watch.put.isEmpty() }
        quietFor(31_000)
        waitFor("on the screen") { step == Step.Ready }
        assertTrue(watch.put.isEmpty())
        waitFor("goes in") { watch.put.size == 1 }
    }

    @Test fun `never while it would be in the way of something`() {
        fetchedAhead()
        puck.front(screen); puck.at(Place.Dark)
        screen.inTheWay = "a protocol"
        quietFor(3_600_000)
        puck.checked(found())
        stays("a protocol") { watch.put.isEmpty() }
        screen.inTheWay = ""; watch.inTheWay = "a timer that is about to go off"
        stays("a timer") { watch.put.isEmpty() }
        watch.inTheWay = ""; screen.phase.value = Phase.Listening; puck.used()
        quietFor(3_600_000)
        stays("a conversation") { watch.put.isEmpty() }
        screen.phase.value = Phase.Idle; quietFor(61_000)
        waitFor("nothing any more") { watch.put.size == 1 }
    }

    @Test fun `a robot is running - asked again after a while, not all the time`() {
        watch.says = { found(offer(hold = "Jacques is running")) }
        puck.checked(found(offer(hold = "Jacques is running")))
        waitFor("fetched ahead all the same") { puckHas(offer()) }
        quietFor(4 * 60_000L)
        stays("not every minute") { watch.checks.get() == 0 && watch.put.isEmpty() }
        quietFor(61_000)
        waitFor("asked again") { watch.checks.get() == 1 }
        quietFor(61_000)
        puck.front(screen); puck.at(Place.Seen)
        waitFor("asked at a wake") { watch.checks.get() == 2 }
        stays("nor then") { watch.put.isEmpty() }
        puck.at(Place.Away)
        watch.says = { found() }
        quietFor(5 * 60_000)
        waitFor("done, and so it goes in") { watch.put.size == 1 }
    }

    @Test fun `Puck can't be asked - nothing goes in unasked`() {
        fetchedAhead()
        watch.says = { null }
        quietFor(10 * 60_000)
        waitFor("asked") { watch.checks.get() == 1 }
        stays("no answer, no update") { watch.put.isEmpty() && watch.checks.get() == 1 }
        watch.says = { found() }
        quietFor(5 * 60_000 + 1000)
        waitFor("later") { watch.put.size == 1 }
    }

    @Test fun `taken back, or another one by now`() {
        fetchedAhead()
        puck.checked(found(null))
        quietFor(3_600_000)
        stays("none any more") { watch.put.isEmpty() }
        val next = ByteArray(200_000) { (it * 7).toByte() }
        file = { whole(it, next) }
        watch.says = { found(offer("1.14.0", 41, next)) }
        puck.checked(found(offer("1.14.0", 41, next)))
        waitFor("the other one goes in") { watch.put.toList() == listOf("1.14.0") }
        assertEquals("and only that is kept", 1, dir.listFiles()!!.count { it.name.length > 64 })
    }

    // ---- fetching ----

    @Test fun `it breaks off - tried again further and further apart, and goes on from where it was`() {
        file = { whole(it).setSocketPolicy(SocketPolicy.DISCONNECT_DURING_RESPONSE_BODY) }
        watch.says = { found() }
        puck.checked(found())
        waitFor("broke off") { asked.size == 1 && watch.locks.get() == 0 }
        quietFor(59_000); stays("not at once") { asked.size == 1 }
        quietFor(2_000); waitFor("again") { asked.size == 2 && watch.locks.get() == 0 }
        quietFor(61_000); stays("two minutes now") { asked.size == 2 }
        file = ::whole
        quietFor(60_000)
        waitFor("goes in") { watch.put.size == 1 }
        val ranges = asked.map { it.getHeader("Range") }
        assertNull(ranges.first())
        assertTrue("$ranges", ranges.drop(1).all { it!!.removePrefix("bytes=").removeSuffix("-").toInt() > 0 })
    }

    @Test fun `what came isn't what was offered - thrown away, and not tried again at once`() {
        file = { whole(it, ByteArray(300_000)) }
        watch.says = { found() }
        puck.checked(found())
        waitFor("seen") { puck.application().getJSONObject("updates").optString("trouble") == "what came isn't what was offered" }
        assertTrue(dir.listFiles()!!.none { it.name.length > 64 })
        file = ::whole
        quietFor(9 * 60_000); stays("not for ten minutes") { asked.size == 1 }
        quietFor(61_000)
        waitFor("goes in") { watch.put.size == 1 }
    }

    @Test fun `more than was offered, a refusal, and a file that isn't an update for this app`() {
        file = { MockResponse().setChunkedBody(Buffer().write(ByteArray(2_000_000)), 50_000) }   // (that doesn't say how much it is)
        watch.says = { found() }
        puck.checked(found())
        waitFor("too much") { asked.size == 1 && watch.locks.get() == 0 }
        assertTrue("nothing of that is kept", dir.listFiles()!!.none { it.name.length > 64 })
        file = { MockResponse().setBody("<html>Sign in to this Wi-Fi</html>") }
        quietFor(61_000); waitFor("a page") { asked.size == 2 && watch.locks.get() == 0 }
        assertTrue("nor of that", dir.listFiles()!!.none { it.name.length > 64 && it.length() > 0 })
        file = { MockResponse().setResponseCode(404) }
        quietFor(121_000); waitFor("refused") { asked.size == 3 && watch.locks.get() == 0 }
        file = ::whole; watch.isWrong = "it is signed with another key than this app"
        quietFor(250_000)
        waitFor("looked over") { puck.application().getJSONObject("updates").optString("trouble").contains("another key") }
        assertTrue(watch.put.isEmpty() && !puckHas(offer()))
    }

    // ---- it doesn't go in ----

    @Test fun `Android says no - they are told, Puck listens again, and it is tried later and later`() {
        watch.refuses = "Android says no (4): no"
        watch.says = { found() }
        puck.front(screen); puck.at(Place.Seen)
        screen.tap(); screen.connected()
        waitFor("ready") { did.contains("ready 1.13.0") }
        word("go")
        waitFor("told") { puck.words.value == "The update didn't go in. I'll try again." }
        waitFor("listening again") { did.last() == "talks" }
        assertNull(puck.face.value)
        assertNull("nothing to come back for", watch.after())
        assertEquals("Android says no (4): no", puck.application().getJSONObject("updates").getString("trouble"))
        assertTrue("this app is well all the same", runBlocking { updater().rescue() })
        screen.connected()
        stays("not on the screen again") { puck.face.value == null }
        screen.phase.value = Phase.Idle; Thread.sleep(50); puck.at(Place.Dark)
        for ((n, wait) in listOf(10 * 60_000L, 3_600_000L, 24 * 3_600_000L, 24 * 3_600_000L).withIndex()) {
            quietFor(wait - 60_000)
            puck.checked(found())
            stays("not yet (${n + 1})", 200) { watch.put.size == n + 1 }
            quietFor(61_000)
            waitFor("again (${n + 2})") { watch.put.size == n + 2 && watch.locks.get() == 0 }
        }
    }

    @Test fun `Android says nothing at all`() {
        val mute = object : Ground by watch { override suspend fun install(apk: File, o: Offer, quick: Boolean, waits: () -> String): String { watch.put += o.version; awaitCancellation() } }
        val puck = updater(mute)
        watch.says = { found() }
        puck.checked(found())
        waitFor("handed over") { watch.put.size == 1 }
        waitFor("given up on") { puck.application().getJSONObject("updates").optString("trouble") == "no word from Android" }
        waitFor("and the watch may sleep") { watch.locks.get() == 0 }
    }

    // ---- asked for ----

    @Test fun `asked for by voice - when Puck has said so to the end, whatever was put off`() {
        fetchedAhead()
        puck.front(screen); puck.at(Place.Seen)
        word("later", ""","at":${watch.now() / 1000 + 7200}""")
        screen.phase.value = Phase.Speaking
        word("now")
        waitFor("off the screen") { puck.face.value == null }
        stays("not over its own words", 200) { puck.face.value == null && watch.put.isEmpty() }
        screen.phase.value = Phase.Idle
        waitFor("goes in") { watch.put.size == 1 }
        assertEquals("on the screen, and not listening", "Screen", watch.after()!!.getString("back"))
        assertEquals("somebody waits", true, watch.quickly)
    }

    @Test fun `asked for by voice, first thing at a wake`() {
        puck.front(screen); puck.at(Place.Seen)
        watch.says = { found() }
        screen.tap(); screen.connected()
        waitFor("ready") { did.contains("ready 1.13.0") }
        word("wait"); screen.phase.value = Phase.Thinking   // ("update yourself")
        waitFor("off the screen") { puck.face.value == null }
        word("now"); Thread.sleep(60)
        screen.phase.value = Phase.Speaking; Thread.sleep(60)
        screen.phase.value = Phase.Idle
        waitFor("goes in") { watch.put.size == 1 }
    }

    @Test fun `a tap, and another at once that ends it - nothing hangs on that`() {
        puck.front(screen); puck.at(Place.Away)
        watch.says = { found() }
        screen.tap(); Thread.sleep(60)
        screen.phase.value = Phase.Idle   // (before Puck had answered)
        waitFor("over") { watch.locks.get() == 0 }
        puck.checked(found())
        quietFor(61_000)
        waitFor("by itself") { watch.put.size == 1 }
    }

    @Test fun `Puck is told until when it is put off, for as long as it is`() {
        fun told() = updater().application().getJSONObject("updates").opt("not_before")
        fetchedAhead()
        word("later")
        assertNull("no time was named", told())
        val at = watch.now() / 1000 + 7200
        word("later", ""","at":$at""")
        assertEquals(at, told())
        quietFor(7201_000)
        assertNull(told())
        assertNull("put in", replaced().also { word("later", ""","at":${watch.now() / 1000 + 7200}"""); it.cameBack() }.application().getJSONObject("updates").opt("not_before"))
    }

    @Test fun `the clock was years ahead when it was put off`() {
        fetchedAhead()
        val years = 3 * 365 * 24 * 3_600_000L
        watch.clock = years
        word("later", ""","at":${watch.now() / 1000 + 7200}""")
        watch.clock = 0
        quietFor(5 * 60_000)
        waitFor("goes in") { watch.put.size == 1 }
    }

    @Test fun `asked for, and there is none, or it can't be`() {
        puck.front(screen); puck.at(Place.Seen); waitFor("the wake is over") { watch.checks.get() == 1 && watch.locks.get() == 0 }
        word("now"); waitFor("no answer") { puck.words.value == "Can't reach Puck for the update." }; puck.said()
        watch.says = { found(null) }
        word("now"); waitFor("none") { puck.words.value == "Puck is up to date." }; puck.said()
        watch.says = { found(offer(hold = "Jacques is running")) }
        word("now"); waitFor("held") { puck.words.value == "Not while Jacques is running." }; puck.said()
        watch.ahead += 61_000; watch.says = { found() }; watch.inTheWay = "a timer"
        word("now"); waitFor("a timer") { puck.words.value == "The update waits for a timer." }; puck.said()
        watch.inTheWay = ""
        word("now"); waitFor("goes in") { watch.put.size == 1 }
    }

    @Test fun `a check made before the tap can be older than what was heard since - it takes no offer away`() {
        val u = updater()
        fun known() = (Updater::class.java.getDeclaredField("found").apply { isAccessible = true }.get(u) as Found?)?.offer?.version
        fun ahead(o: Offer?) = u.opened(Found(o, http, alone = false, ahead = true))
        u.checked(found(offer("1.13.1", 41))); assertEquals("1.13.1", known())
        ahead(null); assertEquals("1.13.1", known())
        ahead(offer("1.13.0", 40)); assertEquals("1.13.1", known())
        ahead(offer("1.13.2", 42)); assertEquals("a newer one counts", "1.13.2", known())
        u.opened(found(null, alone = false)); assertNull("and what a tap itself has asked, whatever it is", known())
        ahead(null); assertNull(known())
    }

    // ---- over the restart ----

    /** The new app, where the old one was. */
    private fun replaced(code: Long = 40, version: String = "1.13.0"): Updater { watch.code = code; watch.version = version; return updater() }
    private fun kept() = JSONObject(File(dir, "kept.json").readText())

    @Test fun `the new app comes back as it was, and says so once`() {
        `woken to talk, with the update still to fetch - it comes, and then goes in`()
        watch.ahead += 2_500
        val new = replaced()
        assertEquals(Back.Talk, new.cameBack())
        assertEquals("once", Back.Not, updater().cameBack())
        val says = new.application()
        assertEquals("1.13.0", says.getString("version"))
        assertEquals("1.12.0", says.getJSONObject("updates").getString("from"))
        assertTrue(says.getJSONObject("updates").getLong("took_ms") in 2_500..20_000)
        assertFalse("done with", says.getJSONObject("updates").has("has"))
        assertTrue(dir.listFiles()!!.none { it.name.length > 64 })
        new.opened(Found(null, http, alone = false, ahead = true))
        assertTrue("a check made before the tap didn't say it", new.application().getJSONObject("updates").has("from"))
        new.checked(found(null))
        assertFalse("told once", new.application().getJSONObject("updates").has("from"))
        new.front(screen); new.at(Place.Seen)
        assertEquals("Updated to 1.13.0", new.words.value); new.said()
        new.at(Place.Dark); new.at(Place.Seen)
        assertEquals("", new.words.value)
    }

    @Test fun `put in from a computer, or long ago, or not at all - it doesn't come up by itself`() {
        assertEquals("nothing written", Back.Not, updater().cameBack())
        File(dir, "after.json").writeText("""{"from":"1.12.0","to":40,"back":"Talk","at":${watch.now()}}""")
        assertEquals("another version than it was to be", Back.Not, replaced(41, "1.14.0").cameBack())
        File(dir, "after.json").writeText("""{"from":"1.12.0","to":40,"back":"Talk","at":${watch.now() - 90_000}}""")
        assertEquals("nobody waits any more", Back.Not, replaced().cameBack())
        for (odd in listOf("", "{", "[]", """{"to":40,"back":"Everything","at":${watch.now()}}""")) {
            File(dir, "after.json").writeText(odd)
            assertEquals(odd, Back.Not, replaced().cameBack())
        }
        File(dir, "kept.json").writeText("not json at all")
        assertEquals("1.13.0", updater().application().getString("version"))
    }

    @Test fun `opened in the last moment - it comes back for that`() {
        watch.says = { found() }
        puck.checked(found())
        waitFor("goes in") { watch.put.size == 1 }
        assertEquals("Not", watch.after()!!.getString("back"))
        puck.front(screen); puck.at(Place.Seen)
        assertEquals("Screen", watch.after()!!.getString("back"))
        assertEquals("and it says what is going on", Step.GoingIn, step)
        screen.tap()
        waitFor("to talk") { watch.after()!!.getString("back") == "Talk" }
        puck.at(Place.Dark); word("wait"); word("now")
        stays("nothing stops it any more") { watch.after()!!.getString("back") == "Talk" && step == Step.GoingIn }
    }

    /** It had come back over whatever they had gone to by then, with the microphone on. */
    @Test fun `left, quieted or stopped while it goes in - then it comes back no further than that`() {
        fun back() = watch.after()!!.getString("back")
        `woken to talk, with the update still to fetch - it comes, and then goes in`()
        assertEquals("Talk", back())
        puck.notNow()   // (three taps: quiet)
        assertEquals("not with the microphone on", "Screen", back())
        puck.at(Place.Away)   // (the watch face has taken its place, by itself)
        assertEquals("Screen", back())
        puck.left()
        assertEquals("Not", back())
        assertEquals("a restart after that", Back.Not, replaced().also { watch.ahead += 2_000 }.cameBack())
        watch.code = 39
        puck.at(Place.Seen)
        assertEquals("they are back themselves", "Screen", back())
        puck.off()
        assertEquals("Not", back())
        assertEquals("it goes in all the same", 1, watch.put.size)
    }

    @Test fun `a printer alert in the last moment - it comes back for that, and to say it`() {
        watch.says = { found() }
        puck.front(screen); puck.at(Place.Dark)
        puck.checked(found())
        waitFor("goes in") { watch.put.size == 1 }
        screen.plain = false; screen.tap()
        waitFor("for the alert") { watch.after()!!.getString("back") == "Alert" }
        assertEquals(Back.Alert, replaced().cameBack())
    }

    @Test fun `a slow one comes back without the microphone`() {
        for ((took, how) in listOf(15_000L to Back.Talk, 25_000L to Back.Screen, 59_000L to Back.Screen, 61_000L to Back.Not)) {
            File(dir, "after.json").writeText("""{"from":"1.12.0","to":40,"back":"Talk","at":${watch.now() - took}}""")
            assertEquals("$took ms", how, replaced().cameBack())
        }
    }

    @Test fun `stopped by the user - so is this, until they open Puck again`() {
        fetchedAhead()
        puck.off()
        quietFor(3_600_000)
        puck.checked(found())
        stays("off") { watch.put.isEmpty() }
        puck.front(screen); puck.at(Place.Seen)
        waitFor("first thing") { watch.put.size == 1 }
    }

    // ---- in the last moment ----

    @Test fun `something comes in the way as Android is about to have it - it waits, and nothing went wrong`() {
        fetchedAhead()
        puck.front(screen)
        watch.meanwhile = { screen.inTheWay = "the red button" }
        quietFor(61_000)
        waitFor("nearly in, and not") { did.contains("going 1.13.0") && watch.locks.get() == 0 }
        assertTrue(watch.put.isEmpty() && puck.words.value.isEmpty() && puck.face.value == null)
        assertNull("nothing to come back for", watch.after())
        assertFalse("not a failure", puck.application().getJSONObject("updates").has("trouble"))
        assertTrue("and this app is well: its rescue has nothing to do", runBlocking { updater().rescue() })
        watch.meanwhile = {}; screen.inTheWay = ""
        waitFor("as soon as that is over") { watch.put.size == 1 }
    }

    @Test fun `what had gone wrong before that is still so`() {
        watch.refuses = "Android says no (4): no"
        watch.says = { found() }
        puck.checked(found())
        waitFor("refused") { puck.words.value.isNotEmpty() && watch.locks.get() == 0 }
        fun trouble() = puck.application().getJSONObject("updates").optString("trouble")
        assertEquals("Android says no (4): no", trouble())
        val times = kept().getJSONObject("failed").toString()
        watch.meanwhile = { screen.inTheWay = "the red button" }
        puck.front(screen)
        quietFor(11 * 60_000L)
        waitFor("nearly in, and not") { did.contains("going 1.13.0") && watch.locks.get() == 0 }
        assertEquals("Android says no (4): no", trouble())
        assertEquals(times, kept().getJSONObject("failed").toString())
    }

    @Test fun `it took long to go wrong - and is tried again so long after that`() {
        watch.refuses = "Android says no (4): no"
        watch.meanwhile = { watch.ahead += 9 * 60_000L }
        watch.says = { found() }
        puck.checked(found())
        waitFor("refused") { watch.put.size == 1 && puck.words.value.isNotEmpty() }
        watch.meanwhile = {}
        quietFor(5 * 60_000L)
        stays("not yet") { watch.put.size == 1 }
        quietFor(6 * 60_000L)
        waitFor("now") { watch.put.size == 2 }
    }

    /** Android takes its time with it, and leaves the app running for most of that. */
    @Test fun `this one asks once more while Android is at it - nothing has gone wrong, and it isn't well for the new one`() = runBlocking {
        for (talks in listOf(false, true)) {
            watch.says = { found() }
            val it = updater()
            it.checked(found())
            waitFor("Android has it") { watch.put.size == 1 }
            quietFor(5_000)
            assertFalse("no trouble", it.application().getJSONObject("updates").has("trouble"))
            if (talks) { it.front(screen); it.at(Place.Seen); screen.tap(); it.opened(found(alone = false)) } else it.checked(found())
            watch.says = { null }
            quietFor(10 * 60_000L)
            assertFalse("the new one hasn't asked", replaced().rescue())
            replaced().checked(found(null))
            assertTrue(updater().rescue())
            watch.code = 39; watch.version = "1.12.0"; watch.put.clear(); it.off(); dir.listFiles()?.forEach(File::delete); screen.phase.value = Phase.Idle
        }
    }

    /** Android stops the app first, and may find only then that it can't put the new one in: tried again without end, and Puck
     *  stopped for it every time. */
    @Test fun `stopped for it, and the new one isn't in - that counts, and it isn't tried again at once`() {
        watch.says = { found() }
        puck.checked(found())
        waitFor("handed over") { watch.put.size == 1 }
        val again = updater()   // (the old app again, in the place of the one that was stopped)
        assertEquals("the app was stopped for it, and it didn't go in", again.application().getJSONObject("updates").getString("trouble"))
        puck.off(); watch.over.complete(Unit); waitFor("the first one is gone") { watch.locks.get() == 0 }
        again.checked(found())
        stays("not at once") { watch.put.size == 1 }
        quietFor(11 * 60_000L)
        waitFor("later") { watch.put.size == 2 }
    }

    @Test fun `something breaks as it goes in - Puck works on, and it is tried again`() {
        watch.says = { found() }
        puck.front(screen); puck.at(Place.Seen)
        watch.meanwhile = { throw IllegalStateException("no such session") }
        screen.tap(); screen.connected()
        waitFor("ready") { did.contains("ready 1.13.0") }
        word("go")
        waitFor("told") { puck.words.value == "The update didn't go in. I'll try again." }
        assertEquals("java.lang.IllegalStateException: no such session", puck.application().getJSONObject("updates").getString("trouble"))
        waitFor("listening again") { did.last() == "talks" }
        assertNull(watch.after())
        watch.meanwhile = {}; screen.phase.value = Phase.Idle; Thread.sleep(50); puck.at(Place.Dark)
        quietFor(11 * 60_000L)
        waitFor("later") { watch.put.size == 1 }
    }

    @Test fun `it took Android long to say no - the microphone doesn't come on by itself so late`() {
        watch.refuses = "Android says no (4): no"
        watch.says = { found() }
        puck.front(screen); puck.at(Place.Seen)
        watch.meanwhile = { watch.ahead += 21_000 }
        screen.tap(); screen.connected()
        waitFor("ready") { did.contains("ready 1.13.0") }
        word("go")
        waitFor("told") { puck.words.value == "The update didn't go in. I'll try again." }
        stays("quiet") { "talks" !in did }
    }

    @Test fun `its rescue is at it already - the conversation goes on, and nothing went wrong`() {
        java.io.RandomAccessFile(File(dir.also { it.mkdirs() }, "lock"), "rw").use { f ->
            fetchedAhead(); quietFor(0)
            val held = f.channel.lock()
            quietFor(61_000)
            puck.front(screen); puck.at(Place.Seen); screen.tap(); screen.connected()
            waitFor("ready") { did.contains("ready 1.13.0") }
            word("go")
            waitFor("off the screen") { puck.face.value == null }
            assertEquals("ready 1.13.0", did.last())
            assertFalse(puck.application().getJSONObject("updates").has("trouble"))
            screen.phase.value = Phase.Idle; word("now")
            waitFor("told, when they ask for it") { puck.words.value == "The update waits for its turn." }
            assertTrue(watch.put.isEmpty())
            held.release()
        }
    }

    // ---- the way out of a version that can't start ----

    @Test fun `an app that asks is well - one that doesn't is replaced`() = runBlocking {
        puck.checked(found(null))
        watch.isIdle = true
        watch.says = { found() }
        assertTrue(updater().rescue())
        quietFor(3 * 3_600_000L)
        assertFalse("not for three hours", runCatching { kotlinx.coroutines.withTimeout(2_000) { updater().rescue() } }.getOrDefault(false))
        assertEquals("put in from there", listOf("1.13.0"), watch.put.toList())
        assertEquals("Not", watch.back)
        // (After an update the app is well only once it has asked.)
        assertFalse(runCatching { kotlinx.coroutines.withTimeout(2_000) { updater().rescue() } }.getOrDefault(false))
        replaced().checked(found(null))
        assertTrue(updater().rescue())
    }

    @Test fun `not in front of somebody, nor without an answer`() = runBlocking {
        watch.says = { null }
        assertFalse(updater().rescue())
        watch.says = { found() }
        watch.isIdle = false   // (or dictating, in the dark)
        assertFalse(updater().rescue())
        assertTrue("fetched, for the next time", puckHas(offer()) && watch.put.isEmpty())
        assertEquals("the watch may sleep", 0, watch.locks.get())
    }

    @Test fun `it asks after all, while its rescue is at it - then it is well`() = runBlocking {
        watch.isIdle = true
        watch.says = { found() }
        var awake = 0
        file = { awake = watch.locks.get(); puck.checked(found(null)); whole(it) }   // (they had both waited for the network)
        assertTrue(updater().rescue())
        assertTrue(watch.put.isEmpty())
        assertEquals("the watch doesn't fall asleep over it", 1, awake)
        // (The same with nothing to fetch: then nothing has it look into the file for anything else.)
        watch.ahead += 3 * 3_600_000L
        watch.says = { puck.checked(found(null)); found() }
        assertTrue(updater().rescue())
        assertTrue(watch.put.isEmpty())
    }

    @Test fun `just updated, the app is well only once it has asked itself`() = runBlocking {
        watch.says = { found() }
        puck.checked(found())
        waitFor("goes in") { watch.put.size == 1 }
        val new = replaced()
        new.cameBack()
        watch.says = { null }
        assertFalse("the old one had asked a moment ago", new.rescue())
        new.checked(found(null))
        assertTrue(new.rescue())
        // (The next from a computer, which leaves no word of itself, and there is nothing else to find.)
        watch.code = 41
        assertFalse(updater().rescue())
        updater().checked(found(null))
        assertTrue(updater().rescue())
    }

    /** One that asks, and in which something is wrong that keeps the next one from going in. */
    @Test fun `it asks and asks, and the same one has waited for days`() = runBlocking {
        fun asks(o: Offer?) { puck.off(); puck.checked(found(o)) }   // (it goes in nowhere by itself: that is what is wrong)
        suspend fun rescued() = runCatching { kotlinx.coroutines.withTimeout(2_000) { updater().rescue() } }.getOrDefault(false)
        watch.isIdle = true
        watch.says = { found() }
        for (hours in 0..45 step 3) { asks(offer()); assertTrue("$hours", rescued()); watch.ahead += 3 * 3_600_000L }
        asks(offer(hold = "Jacques is running")); watch.ahead += 3_600_000L; asks(offer())
        assertTrue("it had to wait: from then on it counts again", rescued())
        watch.ahead += 46 * 3_600_000L; asks(offer()); word("later")
        watch.ahead += 3 * 3_600_000L; asks(offer())
        assertTrue("they had put it off", rescued())
        word("later", ""","at":${(watch.now() + 5 * 24 * 3_600_000L) / 1000}""")
        repeat(41) { watch.ahead += 3 * 3_600_000L; asks(offer()); assertTrue("until that is over, and from then on as long again: $it", rescued()) }
        watch.ahead += 46 * 3_600_000L; asks(offer("1.13.1", 41))
        assertTrue("another one", rescued())
        assertTrue(watch.put.isEmpty())
        watch.says = { found(offer("1.13.1", 41)) }
        repeat(17) { watch.ahead += 3 * 3_600_000L; asks(offer("1.13.1", 41)) }
        assertFalse(rescued())
        assertEquals(listOf("1.13.1"), watch.put.toList())
    }

    // ---- what an answer names ----

    @Test fun `an offer counts only if all of it is as it should be`() {
        val sha = "ab".repeat(32)
        fun read(vararg other: Pair<String, Any?>) = Offer.read(JSONObject().put("version", "1.13.0").put("code", 40).put("size", 3_000_000).put("sha256", sha)
            .put("url", "https://puck.example/puck/watch/$sha.apk?sig=1").apply { other.forEach { (k, v) -> put(k, v) } }, "https://") { it == "puck.example" }
        assertEquals(Offer("1.13.0", 40, 3_000_000, sha, "https://puck.example/puck/watch/$sha.apk?sig=1"), read())
        assertEquals("Jacques is running", read("hold" to "Jacques is running")!!.hold)
        for (bad in listOf("url" to "https://elsewhere.example/puck/watch/$sha.apk", "url" to "http://puck.example/puck/watch/$sha.apk", "url" to "", "url" to null,
            "sha256" to "ab", "sha256" to sha.uppercase(), "size" to 0, "size" to 1e12.toLong(), "code" to 0, "code" to -3, "code" to (1L shl 40), "version" to "1 or 2", "version" to ""))
            assertNull("$bad", read(bad))
        assertNull(Offer.read(null, "https://") { true })
    }
}
