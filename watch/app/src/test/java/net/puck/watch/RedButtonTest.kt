package net.puck.watch

import fakes.FakeContext
import fakes.Prefs
import fakes.World
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeout
import net.puck.watch.PuckClient.Phase
import net.puck.watch.RedButton.Felt
import net.puck.watch.RedButton.Press
import net.puck.watch.RedButton.Watch
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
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
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.IOException
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** Puck's side of the red button, as red_button.py answers: enough of it for the watch's. */
internal class Held {
    @Volatile var n = 1
    @Volatile var on = false
    @Volatile var shown = false
    @Volatile var none = false
    @Volatile var going = false
    @Volatile var trouble = false
    @Volatile var own = true
    /** Whether a machine stands as soon as it is asked to. */
    @Volatile var atOnce = false
    @Volatile var refuses = ""
    /** The machines, and what stands above them, where it isn't about that one print ([machine]). */
    @Volatile var its = emptyList<JSONObject>()
    @Volatile var title = ""
    private val presses = LinkedHashSet<String>()
    private val tickets = AtomicInteger()
    val done = CopyOnWriteArrayList<String>()
    val looks = AtomicInteger()
    @Volatile var id = ""

    @Synchronized fun change(what: Held.() -> Unit) { what(); n++ }
    fun freeze(press: String) = synchronized(this) {
        if (!presses.add(press)) return@synchronized
        done += "freeze"
        id = "f${presses.size}"
        if (!none) change { on = true; shown = true; going = !atOnce; trouble = false }
    }

    /** What a look with "seen" waits for. */
    suspend fun answer(asked: JSONObject): JSONObject {
        when (val what = asked.getString("do")) {
            "freeze" -> freeze(asked.getString("press"))
            "look" -> {
                looks.incrementAndGet()
                if (asked.has("seen")) for (i in 1..100) { if (n != asked.getInt("seen")) break; delay(10) }
            }
            else -> {
                if (refuses.isNotEmpty()) throw ServerCheck.Refused(409, refuses, JSONObject())
                done += "$what ${asked.getJSONArray("machines")} ${asked.getString("ticket")}"
                change { on = false; going = what != "release"; shown = what != "release" }
            }
        }
        return told()
    }

    @Synchronized fun told(): JSONObject = JSONObject().put("n", n).put("id", id).put("on", on).put("shown", shown).put("none", none)
        .put("title", title.ifEmpty { if (on) "Frozen" else "Going on" }).put("by", "the watch").put("trouble", trouble).put("going", going).put("own", own)
        .put("ticket", "t${tickets.incrementAndGet()}").put("before_kill", "After a kill Jacques homes itself: keep your hands out.")
        .put("can", JSONObject().put("resume", on).put("kill", on).put("release", on))
        .put("machines", if (none || id.isEmpty()) JSONArray() else if (its.isNotEmpty()) JSONArray(its) else JSONArray().put(JSONObject().put("id", "prusa").put("called", "the Prusa").put("how", if (trouble) "away" else if (going) "pausing" else "paused")
            .put("words", if (trouble) "no answer: stop it by hand" else "paused").put("name", "vial_rack").put("still", on && !going && !trouble).put("trouble", trouble)
            .put("can", JSONObject().put("resume", on).put("with_all", on).put("kill", on))))

    companion object {
        /** A machine as Puck tells of it: [how] by its own word for that (machines/freeze.py). */
        fun machine(id: String, how: String, words: String = how, withAll: Boolean = how == "paused"): JSONObject = JSONObject().put("id", id)
            .put("called", if (id == "prusa") "the Prusa" else id.replaceFirstChar { it.uppercase() }).put("how", how).put("words", words)
            .put("still", how in setOf("paused", "paused before", "nothing")).put("trouble", how in setOf("away", "refusing", "theirs", "unsure"))
            .put("can", JSONObject().put("resume", how == "paused").put("with_all", withAll).put("kill", how !in setOf("nothing", "ended")))
    }
}

/** The red button by itself (RedButton): what goes out over which way, how often, and what they are told. */
class RedButtonTest {
    private val prefs = Prefs()
    private val puck = Held()
    private val felt = CopyOnWriteArrayList<Pair<Felt, String>>()
    private val asked = CopyOnWriteArrayList<Triple<String, JSONObject, Boolean>>()   // the way, what, and whether beside another
    private val talk = CopyOnWriteArrayList<JSONObject>()
    @Volatile private var wifi = false
    private val awake = AtomicInteger()
    private val changes = AtomicInteger()
    @Volatile private var ways = listOf("home")
    @Volatile private var locked = false
    /** What each way does with what is asked over it. */
    @Volatile private var goes: suspend (way: String, asked: JSONObject, again: Boolean) -> JSONObject = { _, a, _ -> delay(5); puck.answer(a) }
    private val red = RedButton(prefs, roads = { ways.map { w -> RedButton.Road(w) { a, again -> asked += Triple(w, a, again); goes(w, a, again) } } },
        overTalk = { talk += it }, locked = { locked }, wifi = { wifi = it }, felt = { f, w -> felt += f to w },
        awake = { awake.incrementAndGet(); { awake.decrementAndGet() } }, changed = { changes.incrementAndGet() }, now = { System.nanoTime() / 1_000_000 })
    private val state get() = red.state.value

    @After fun down() { puck.change { going = false; on = false; shown = false }; red.watch(Watch.Off) }

    private fun waitFor(what: String, ms: Long = 4000, ok: () -> Boolean) {
        val end = System.nanoTime() + ms * 1_000_000
        while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what ($state; felt $felt; asked ${asked.map { it.first to it.second }})"); Thread.sleep(3) }
    }
    private fun freezes() = asked.filter { it.second.getString("do") == "freeze" }
    private fun buzzes(what: Felt) = felt.count { it.first == what }

    @Test fun `a press is felt at once, goes over every way at the same time, and counts once`() {
        ways = listOf("home", "away over Wi-Fi", "the phone's link")
        val since = System.nanoTime()
        red.press()
        assertEquals("felt before anything has come back", listOf(Felt.Pressed to ""), felt.toList())
        assertTrue(state.open && state.press == Press.Telling)
        waitFor("Puck has it") { state.press == Press.None }
        assertTrue("within a moment", (System.nanoTime() - since) / 1_000_000 < 500)
        assertEquals(ways.toSet(), freezes().map { it.first }.toSet())
        assertEquals("one press, whichever way it came", 1, (freezes().map { it.second.getString("press") } + talk.map { it.getString("press") }).toSet().size)
        assertEquals("freeze", talk.single().getString("type"))
        assertEquals(listOf("freeze"), puck.done.toList())
        assertTrue(state.told!!.on && state.told!!.machines.single().called == "The Prusa")
    }

    /** The app's own update may go in at any moment, and stops the app for it: pressed just then, nothing had gone out. */
    @Test fun `the app is stopped in the middle of a press - the next one knows of it`() {
        fun left(before: Long = System.currentTimeMillis(), now: Long = System.currentTimeMillis()) = RedButton.cutOff(prefs, before, now)
        assertEquals("", left())
        goes = { _, _, _ -> awaitCancellation() }
        red.press()
        waitFor("written down, and then sent") { left().isNotEmpty() && freezes().isNotEmpty() }   // (in that order)
        val number = freezes().first().second.getString("press")
        assertEquals(number, left())
        assertEquals("made in this very app: it is under way", "", left(before = System.currentTimeMillis() - 5_000))
        assertEquals("a minute ago, and nobody waits for that any more", "", left(now = System.currentTimeMillis() + 61_000))
        val next = RedButton(prefs, roads = { listOf(RedButton.Road("home") { a, again -> asked += Triple("next", a, again); puck.answer(a) }) },
            overTalk = {}, locked = { false }, wifi = {}, felt = { f, w -> felt += f to w }, now = { System.nanoTime() / 1_000_000 })
        felt.clear()
        assertEquals(number, next.ahead(number))
        waitFor("Puck has it") { puck.done.toList() == listOf("freeze") }
        assertEquals("the same press", number, asked.last { it.first == "next" }.second.getString("press"))
        assertTrue("felt when it was pressed", felt.isEmpty())
        waitFor("done with") { left().isEmpty() }
        goes = { _, a, _ -> puck.answer(a) }   // (the first one, which was never stopped here, comes to its end)
        waitFor("over") { state.press == Press.None }
        red.press(); waitFor("answered") { state.press == Press.None }
        waitFor("nothing left of it") { left().isEmpty() }
    }

    @Test fun `one that hangs costs no time, another goes beside it over a connection of its own`() {
        goes = { _, a, again -> if (!again) awaitCancellation() else puck.answer(a) }
        val since = System.nanoTime()
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        assertTrue("${(System.nanoTime() - since) / 1_000_000} ms", (System.nanoTime() - since) / 1_000_000 < RedButton.AGAIN_MS + 400)
        assertEquals(listOf(false, true), freezes().map { it.third })
        assertEquals("not a word of trouble", 0, buzzes(Felt.Trouble))
    }

    @Test fun `Puck out of reach, that is said and felt within two seconds, and it goes on trying`() {
        goes = { _, _, _ -> awaitCancellation() }
        red.press()
        waitFor("the alarm", RedButton.ALARM_MS + 500) { state.press == Press.Unreached }
        assertEquals(RedButton.CANT_REACH, state.words)
        assertEquals(1, buzzes(Felt.Trouble))
        assertEquals(RedButton.CANT_REACH, felt.last().second)
        Thread.sleep(1500)
        assertTrue("no more than so many at once on a way: ${freezes().size}", freezes().size in 3..RedButton.MOST_GOES)
        assertTrue("the watch stays awake for it, and Wi-Fi is wanted", awake.get() == 1 && wifi && state.busy)
        goes = { _, a, _ -> puck.answer(a) }
        ways = listOf("home", "another")   // (a way that has just come up)
        waitFor("Puck has it after all") { state.press == Press.None && state.told?.on == true }
        assertEquals("", state.words)
        assertEquals("still that one press", 1, freezes().map { it.second.getString("press") }.toSet().size)
    }

    @Test fun `put away with Puck out of reach, a line says so, and pressing again says it again at once`() {
        goes = { _, _, _ -> awaitCancellation() }
        red.press()
        waitFor("the alarm") { state.press == Press.Unreached }
        red.putAway()
        assertTrue(!state.open && state.away && state.bad)
        assertEquals(RedButton.NOT_YET, state.line("14:05"))
        red.press()
        assertTrue("the face is back", state.open)
        assertEquals("with what they have to know", RedButton.CANT_REACH, state.words)
        assertEquals("and that is felt, not a touch that worked", Felt.Trouble to RedButton.CANT_REACH, felt.last())
        assertEquals(2, buzzes(Felt.Trouble))
        red.putAway()
        goes = { _, a, _ -> puck.answer(a) }
        ways = listOf("home", "another")
        red.press()
        waitFor("Puck has it after all, and the face is up") { state.press == Press.None && state.told?.on == true && state.open }
        assertEquals("", state.words)
    }

    @Test fun `a word from Puck while a press can't get through is a reason to try again now`() {
        val tries = AtomicInteger()
        goes = { _, a, _ -> if (tries.incrementAndGet() < 100) throw IOException("no way") else puck.answer(a) }
        red.press()
        waitFor("the alarm") { state.press == Press.Unreached }
        red.putAway()
        val before = asked.size
        val since = System.nanoTime()
        red.heard(JSONObject().put("type", "freeze").put("on", true).put("shown", true).put("id", "by voice").put("none", false))
        waitFor("one more go", 500) { asked.size > before }
        assertTrue((System.nanoTime() - since) / 1_000_000 < 300)
        assertEquals("nobody has answered this press yet, and that isn't hidden", Press.Unreached, state.press)
        tries.set(1000)
        waitFor("Puck has it") { state.press == Press.None && state.told?.on == true }
    }

    @Test fun `never reached, it says so and stops trying, and the next press is a new one`() {
        red.triesMs = 2500
        ways = emptyList()
        red.press()
        waitFor("given up", 4000) { state.press == Press.Never }
        assertEquals(RedButton.NEVER, state.words)
        waitFor("the watch may sleep, Wi-Fi too") { awake.get() == 0 && !wifi }
        val first = talk.single().getString("press")
        ways = listOf("home")
        red.press()
        waitFor("Puck has it") { state.press == Press.None && state.told?.on == true }
        assertNotEquals(first, freezes().first().second.getString("press"))
    }

    @Test fun `a refusal is said in Puck's words, and no other way is given up for it`() {
        ways = listOf("away", "home")
        goes = { w, a, _ -> if (w == "away") throw ServerCheck.Refused(403, "This watch isn't paired.", JSONObject()) else { delay(2600); puck.answer(a) } }
        red.press()
        waitFor("the alarm") { state.press == Press.Unreached }
        assertEquals("This watch isn't paired. ${RedButton.BY_HAND}", state.words)
        waitFor("the slow way made it") { state.press == Press.None }
    }

    @Test fun `hammered on, it is one press while nobody has answered, and a new one after that`() {
        goes = { _, a, _ -> delay(300); puck.answer(a) }
        repeat(5) { red.press(); Thread.sleep(20) }
        waitFor("Puck has it") { state.press == Press.None }
        assertEquals(listOf("freeze"), puck.done.toList())
        assertEquals("each touch was felt", 5, buzzes(Felt.Pressed))
        waitFor("nothing under way") { asked.none { it.second.getString("do") == "look" } || true }
        Thread.sleep(400)
        red.press()
        waitFor("the second") { puck.done.size == 2 }
        assertEquals(2, talk.map { it.getString("press") }.toSet().size)
    }

    @Test fun `it looks on until everything stands still, with no screen up for it`() {
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        assertEquals("it doesn't stand yet", 0, buzzes(Felt.Stands))
        waitFor("a look that waits for news") { asked.any { it.second.has("seen") } }
        assertTrue("awake and on Wi-Fi meanwhile", awake.get() > 0 && wifi)
        puck.change { going = false }
        waitFor("felt that it stands") { buzzes(Felt.Stands) == 1 }
        waitFor("let go of") { awake.get() == 0 && !wifi }
        val so_far = asked.size
        Thread.sleep(1300)
        assertEquals("and nobody asks any more", so_far, asked.size)
        assertEquals(0, buzzes(Felt.Trouble))
    }

    @Test fun `a machine that won't stop is felt, once, with what to do`() {
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        puck.change { trouble = true }
        waitFor("felt") { buzzes(Felt.Trouble) == 1 }
        assertEquals("The Prusa: no answer: stop it by hand", felt.last().second)
        assertTrue("the face was up", state.open)
        red.watch(Watch.Face)
        puck.change { }
        Thread.sleep(300)
        assertEquals(1, buzzes(Felt.Trouble))
        puck.change { trouble = false; going = false }
        waitFor("it stands after all") { buzzes(Felt.Stands) == 1 }
    }

    @Test fun `each one that won't stop is felt, with the wrist down, and all of them are named`() {
        val theirs = Held.machine("prusa", "theirs", "its menu is open: stop it there")
        puck.its = listOf(Held.machine("prusa", "asking"), Held.machine("jacques", "asking"))
        red.press()   // (and nobody looks: Watch.Off)
        waitFor("Puck has it") { state.press == Press.None }
        puck.change { its = listOf(theirs, Held.machine("jacques", "asking")); trouble = true }
        waitFor("the first") { buzzes(Felt.Trouble) == 1 }
        Thread.sleep(300)
        // (this takes the place of the notification for the first: so that one is in it too)
        puck.change { its = listOf(Held.machine("jacques", "away", "no answer: stop it by hand"), theirs); going = false }
        waitFor("the second") { buzzes(Felt.Trouble) == 2 }
        assertEquals("Jacques: no answer: stop it by hand. The Prusa: its menu is open: stop it there", felt.last().second)
        waitFor("nothing more to come: let go of") { awake.get() == 0 && !wifi }
        assertEquals(0, buzzes(Felt.Stands))
    }

    @Test fun `still asking, and then by hand, that is felt again, and not the other way round`() {
        val refuses = Held.machine("prusa", "refusing", "won't pause yet: still asking")
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        puck.change { its = listOf(refuses); trouble = true }
        waitFor("felt") { buzzes(Felt.Trouble) == 1 }
        puck.change { its = listOf(Held.machine("prusa", "refusing", "won't pause yet: still asking, 2")) }
        Thread.sleep(300)
        assertEquals("nothing new in that", 1, buzzes(Felt.Trouble))
        puck.change { its = listOf(Held.machine("prusa", "away", "no answer: stop it by hand")) }
        waitFor("now it is theirs to stop") { buzzes(Felt.Trouble) == 2 }
        puck.change { its = listOf(refuses) }
        Thread.sleep(300)
        assertEquals(2, buzzes(Felt.Trouble))
    }

    @Test fun `everything stands isn't felt while one of them has gone on`() {
        puck.atOnce = true
        puck.its = listOf(Held.machine("jacques", "paused"), Held.machine("prusa", "paused"))
        red.press()
        waitFor("they stand") { buzzes(Felt.Stands) == 1 }
        red.watch(Watch.Face)
        goes = { _, a, _ ->
            delay(5)
            if (a.getString("do") == "resume") { puck.change { its = listOf(Held.machine("jacques", "resuming"), its[1]); going = true; title = "Partly frozen" }; puck.told() }
            else puck.answer(a)
        }
        red.order("resume", listOf("jacques"), "t")
        waitFor("he is on his way") { state.told!!.going }
        puck.change { its = listOf(Held.machine("jacques", "running"), its[1]); going = false }
        waitFor("he runs") { state.told!!.let { !it.going && it.machines[0].words == "running" } }
        Thread.sleep(200)
        assertEquals(1, buzzes(Felt.Stands))
        red.putAway()
        assertEquals("The Prusa is frozen", state.line("14:05"))
    }

    @Test fun `each machine keeps its row as long as it is that freeze`() {
        val jacques = Held.machine("jacques", "paused"); val prusa = Held.machine("prusa", "paused"); val resin = Held.machine("branzino", "nothing")
        puck.atOnce = true
        puck.its = listOf(jacques, prusa)
        red.press(); red.watch(Watch.Face)
        waitFor("Puck has it") { state.press == Press.None }
        fun rows() = state.told!!.machines.map { it.id }
        // (Puck has what is in trouble first)
        puck.change { its = listOf(resin, Held.machine("prusa", "away", "no answer: stop it by hand"), jacques); trouble = true }
        waitFor("seen") { state.told!!.trouble }
        assertEquals("a finger on its way to one of them mustn't choose the other", listOf("jacques", "prusa", "branzino"), rows())
        puck.change { its = listOf(prusa, jacques, resin); trouble = false }
        red.press()
        waitFor("the next freeze") { puck.done.size == 2 && state.press == Press.None && !state.told!!.trouble }
        assertEquals(listOf("prusa", "jacques", "branzino"), rows())
    }

    @Test fun `pressed on a timer's alert it is only sent, and Puck's own screen takes it on`() {
        val made = red.ahead()
        assertEquals(listOf(Felt.Pressed to ""), felt.toList())
        waitFor("Puck has it") { puck.done.size == 1 }
        waitFor("let go of") { awake.get() == 0 && !wifi }
        assertFalse(state.open); assertNull(state.told)
        assertEquals(made, freezes().single().second.getString("press"))
        red.press(made)
        waitFor("the face") { state.open && state.press == Press.None }
        assertEquals("felt once: as it was touched", 1, buzzes(Felt.Pressed))
        assertEquals("one press", 1, puck.done.size)
        assertEquals(setOf(made), freezes().map { it.second.getString("press") }.toSet())
        red.press()
        waitFor("the next one is a new one") { puck.done.size == 2 }
    }

    @Test fun `sent from there and not reached, it leaves the words to Puck's own screen`() {
        goes = { _, _, _ -> throw IOException("no route") }
        red.triesMs = 2600
        red.ahead()
        waitFor("it tried again and again") { freezes().size >= 4 }
        waitFor("let go of") { awake.get() == 0 && !wifi }
        assertEquals(0, buzzes(Felt.Trouble))
        assertFalse(state.open)
    }

    @Test fun `with a few that hang, the next press goes out at once all the same`() {
        ways = listOf("away")
        val back = System.nanoTime() / 1_000_000 + 2600
        goes = { _, a, _ -> if (System.nanoTime() / 1_000_000 < back) withTimeout(RedButton.AWAY_MS) { awaitCancellation() } else puck.answer(a) }
        red.press()
        Thread.sleep(2650)
        val before = freezes().size
        red.press()
        waitFor("another go", 250) { freezes().size > before }
        waitFor("Puck has it", 1000) { state.press == Press.None }
    }

    @Test fun `a freeze that was heard of, and no look gets through, is said`() {
        goes = { _, _, _ -> throw IOException("no route") }
        red.heard(JSONObject().put("type", "freeze").put("on", true).put("shown", true).put("id", "by voice").put("none", false))
        assertTrue(state.open)
        red.watch(Watch.Face)
        waitFor("said, where there was only 'One moment'") { state.words == RedButton.STALE }
        goes = { _, a, _ -> puck.freeze("by voice"); puck.answer(a) }
        waitFor("and how it stands, as soon as it is known") { state.words.isEmpty() && state.told?.on == true }
    }

    @Test fun `Wi-Fi is held while the face is up, whoever has frozen them`() {
        red.watch(Watch.Line); red.glance()
        waitFor("nothing is frozen") { state.told != null }
        assertFalse(wifi)
        puck.freeze("on the dashboard")
        red.heard(JSONObject().put("type", "freeze").put("on", true).put("shown", true).put("id", puck.id).put("none", false))
        red.watch(Watch.Face)
        waitFor("held") { state.told!!.shown && wifi }
        puck.change { on = false; shown = false; going = false }
        waitFor("and let go, with nothing left to see") { !state.told!!.shown && !wifi }
    }

    @Test fun `a machine that won't stop brings a face back that was put away, once`() {
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        red.putAway()
        puck.change { trouble = true }
        waitFor("back, for that") { state.open && state.told!!.trouble }
        assertEquals(1, buzzes(Felt.Trouble))
        red.putAway(); red.watch(Watch.Line)
        val looks = puck.looks.get()
        waitFor("looked at again", 7000) { puck.looks.get() > looks + 1 }
        assertFalse("they know", state.open)
        assertTrue(state.away && state.bad)
        assertEquals(1, buzzes(Felt.Trouble))
    }

    @Test fun `Puck silent, a look that hangs doesn't keep what is shown fresh`() {
        puck.atOnce = true
        red.press(); red.watch(Watch.Face)
        waitFor("frozen") { state.press == Press.None && state.told?.on == true }
        goes = { _, _, _ -> awaitCancellation() }
        val since = System.nanoTime()
        fun passed() = (System.nanoTime() - since) / 1_000_000
        waitFor("marked with when it was so", RedButton.OLD_MS + 1000) { state.old }
        assertTrue("${passed()} ms", passed() in RedButton.OLD_MS - 1500..RedButton.OLD_MS + 500)
        assertEquals("not said yet", "", state.words)
        waitFor("and then that Puck isn't answering", 4000) { state.words == RedButton.STALE }
        assertTrue("${passed()} ms", passed() in RedButton.STALE_MS - 1500..RedButton.STALE_MS + 500)
        assertEquals("everything stood: nothing to be felt", 0, buzzes(Felt.Trouble))
        red.putAway()
        assertEquals("the line says it too", RedButton.SILENT, state.line("14:05"))
        red.bringBack()
        assertEquals(RedButton.STALE, state.words)
    }

    @Test fun `Puck gone in the middle of it, that is said and felt`() {
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        goes = { _, _, _ -> throw IOException("gone") }
        red.putAway()
        waitFor("said, and the face is back for it") { state.words == RedButton.STALE && state.open }
        waitFor("felt") { buzzes(Felt.Trouble) == 1 }
        assertEquals(RedButton.STALE, felt.last { it.first == Felt.Trouble }.second)
        Thread.sleep(1600)
        assertEquals("once", 1, buzzes(Felt.Trouble))
        goes = { _, a, _ -> puck.answer(a) }
        waitFor("back, and no longer said") { state.words.isEmpty() && !state.old }
    }

    @Test fun `with everything still at the first answer, it is felt all the same`() {
        puck.atOnce = true
        red.press()
        waitFor("felt") { buzzes(Felt.Stands) == 1 }
    }

    @Test fun `nothing that can be stopped from here, it says to use their switches, and has no button after that`() {
        prefs.edit().putBoolean("red_button", true).apply()
        puck.none = true
        val fresh = RedButton(prefs, { listOf(RedButton.Road("home") { a, _ -> asked += Triple("home", a, false); puck.answer(a) }) }, {}, { false }, {}, { f, w -> felt += f to w },
            changed = { changes.incrementAndGet() }, now = { System.nanoTime() / 1_000_000 })
        assertTrue("kept from before", fresh.has.value)
        fresh.press()
        waitFor("said") { fresh.state.value.words == RedButton.NONE_HERE }
        assertEquals(Felt.Trouble to RedButton.NONE_HERE, felt.last())
        assertTrue(!fresh.has.value && !RedButton.has(prefs) && changes.get() == 1)
        fresh.watch(Watch.Face)
        Thread.sleep(700)
        assertTrue("it doesn't ask on and on: ${asked.size}", asked.size <= 3)
        assertEquals("and it stays said", RedButton.NONE_HERE, fresh.state.value.words)
        fresh.putAway(); fresh.watch(Watch.Off)
        assertFalse(fresh.state.value.open)
    }

    @Test fun `the button is there once Puck has a machine to stop`() {
        assertFalse(red.has.value)
        red.glance()
        waitFor("there") { red.has.value }
        assertTrue(RedButton.has(prefs) && changes.get() == 1)
        assertFalse("and nothing has come up for it", state.open)
        red.glance()
        Thread.sleep(100)
        assertEquals("not at every turn of the wrist", 1, asked.size)
        red.heard(JSONObject().put("type", "freeze").put("on", false).put("shown", false).put("id", "").put("none", true))
        assertFalse("the last one was taken off Puck's list", red.has.value)
    }

    @Test fun `what was frozen elsewhere comes up, and put away it stays away until the next`() {
        puck.freeze("the dashboard's")
        red.heard(JSONObject().put("type", "freeze").put("on", true).put("shown", true).put("id", puck.id).put("none", false))
        assertTrue(state.open)
        red.watch(Watch.Face)
        waitFor("how it stands") { state.told?.on == true }
        assertEquals("nobody pressed here", 0, buzzes(Felt.Pressed))
        red.putAway(); red.watch(Watch.Line)
        assertTrue(state.away && !state.open)
        red.heard(JSONObject().put("type", "freeze").put("on", true).put("shown", true).put("id", puck.id))
        puck.change { going = false }
        Thread.sleep(300)
        assertFalse(state.open)
        puck.freeze("another")
        red.heard(JSONObject().put("type", "freeze").put("on", true).put("shown", true).put("id", puck.id))
        assertTrue("that is news", state.open)
        red.putAway(); red.bringBack()
        assertTrue(state.open)
    }

    private fun told(on: Boolean, own: Boolean, resume: Boolean, vararg its: Triple<String, String, Boolean>, title: String = if (on) "Frozen" else "Paused") = RedButton.parse(JSONObject().put("n", 3)
        .put("id", "f1").put("on", on).put("shown", true).put("title", title).put("trouble", its.any { it.second == "away" }).put("own", own).put("can", JSONObject().put("resume", resume).put("kill", on))
        .put("machines", JSONArray().apply { its.forEach { (id, how, goesOn) -> put(JSONObject().put("id", id).put("called", id).put("how", how).put("trouble", how == "away")
            .put("still", how.startsWith("paused")).put("can", JSONObject().put("resume", goesOn).put("with_all", goesOn && how != "paused before").put("kill", on))) } }))

    @Test fun `behind a machine's name there is how it is, and what it is at where there is room for it`() {
        fun machine(words: String, job: String = "Plaque assay", idle: Boolean = false, trouble: Boolean = false) =
            RedButton.Machine("prusa", "The Prusa", words, job, idle, false, trouble, true, false, false, false).says
        assertEquals("paused at 41% \u00b7 Plaque assay", machine("paused at 41%"))
        assertEquals("pausing: ends its move \u00b7 Plaque assay", machine("pausing: ends its move"))   // (cut off behind some letters of it)
        assertEquals("pausing at 41%: ends its move", machine("pausing at 41%: ends its move"))
        assertEquals("paused", machine("paused", job = ""))
        assertEquals("nothing running", machine("nothing running", idle = true))
        assertEquals("no answer: stop it by hand", machine("no answer: stop it by hand", trouble = true))
    }

    @Test fun `put away, the line says what still stands`() {
        val nothing = Triple("branzino", "nothing", false)
        val frozen = told(true, true, true, Triple("jacques", "paused", true), nothing)
        assertEquals("Jacques is frozen", frozen.line)
        assertEquals("Machines are frozen", told(true, true, true, Triple("jacques", "paused", true), Triple("the Prusa", "paused", true)).line)
        assertEquals("Machines are frozen", told(true, true, false, nothing).line)
        // One of them has been let go on, and runs
        val running = Triple("jacques", "running", false)
        assertEquals("The Prusa is frozen", told(true, true, true, running, Triple("the Prusa", "paused", true), title = "Partly frozen").line)
        assertEquals("Partly frozen", told(true, true, true, running, Triple("the Prusa", "paused", true), Triple("branzino", "paused", true), title = "Partly frozen").line)
        // One print that was paused because somebody asked for that: nothing is frozen, and it can be let go on here
        val paused = told(false, true, true, Triple("the Prusa", "paused", true), nothing)
        assertEquals("The Prusa is paused", paused.line)
        assertEquals("and not one that runs again", "The Prusa is paused", told(false, true, true, Triple("the Prusa", "paused", true), Triple("jacques", "running", false)).line)
        assertFalse("nor one that heats up to go on", RedButton.State(told = told(false, true, false, Triple("the Prusa", "resuming", false))).away)
        assertTrue(RedButton.State(told = paused).away)
        assertFalse("open, it is on the face", RedButton.State(open = true, told = paused).away)
        assertFalse("not this watch's to let go on: no line for it", RedButton.State(told = told(false, false, true, Triple("the Prusa", "paused", true))).away)
        assertFalse("all of it went on", RedButton.State(told = told(false, true, false, Triple("the Prusa", "running", false))).away)
    }

    @Test fun `put away, it is not said to be frozen when it isn't, or when nobody knows`() {
        fun State(told: RedButton.Told?, press: Press = Press.None, words: String = "", old: Boolean = false) = RedButton.State(told = told, press = press, words = words, old = old)
        val at = "14:05"
        val worse = State(told(true, true, true, Triple("jacques", "away", false), Triple("the Prusa", "paused", true), title = "Not all stopped"))
        assertEquals("Not all stopped", worse.line(at)); assertTrue(worse.away && worse.bad)
        assertEquals("still on their way", "Freezing", State(told(true, true, false, Triple("jacques", "pausing", false), title = "Freezing")).line(at))
        assertEquals("ended is not frozen", "Stopped", State(told(true, true, false, Triple("jacques", "ended", false), title = "Stopped")).line(at))
        val stuck = State(told(false, true, false, Triple("the Prusa", "away", false), title = "Not all went on"))
        assertEquals("Not all went on", stuck.line(at)); assertTrue("one that didn't go on", stuck.away && stuck.bad)
        val frozen = told(true, true, true, Triple("jacques", "paused", true))
        assertEquals("Jacques is frozen", State(frozen).line(at)); assertFalse(State(frozen).bad)
        assertEquals("nobody has looked since", "Frozen at 14:05", State(frozen, old = true).line(at))
        val silent = State(frozen, words = RedButton.STALE, old = true)
        assertEquals("Puck isn't answering", silent.line(at)); assertTrue(silent.bad)
        for (told in listOf(null, frozen)) State(told, Press.Unreached, RedButton.CANT_REACH).let {
            assertTrue("the stop never got there: that is said, whatever was so before", it.away && it.bad)
            assertEquals("Nothing stopped yet", it.line(at))
        }
        assertFalse(State(null).away)
        // On the round screen's top there is room for some 22 letters.
        for (words in listOf(RedButton.NOT_YET, RedButton.SILENT, "Machines are frozen", "Not all went on")) assertTrue(words, words.length <= 22)
    }

    @Test fun `the buttons say whom they are for, and one that was chosen stays the one`() {
        val jacques = Triple("jacques", "paused", true); val prusa = Triple("the Prusa", "paused", true); val resin = Triple("branzino", "nothing", false)
        fun can(vararg its: Triple<String, String, Boolean>) = RedButton.parse(JSONObject().put("n", 3).put("id", "f1").put("on", true).put("shown", true).put("own", true)
            .put("before_kill", "After a kill Jacques homes itself: keep your hands out.")
            .put("can", JSONObject().put("resume", its.any { it.third && it.second != "paused before" }).put("kill", true))
            .put("machines", JSONArray().apply { its.forEach { (id, how, goesOn) -> put(JSONObject().put("id", id).put("called", id).put("how", how)
                .put("can", JSONObject().put("resume", goesOn).put("with_all", goesOn && how != "paused before").put("kill", how.startsWith("paused")))) } }))
        // (and the order names them, whoever they are: what isn't on the button isn't let go on, nor let go of)
        val one = listOf("jacques"); val two = listOf("jacques", "the Prusa")
        assertEquals(RedButton.Buttons("all", "all", false, two, two), can(jacques, prusa, resin).buttons(""))
        assertEquals("the only one, by its name", RedButton.Buttons("Jacques", "Jacques", false, one, one), can(jacques, resin).buttons(""))
        assertEquals("a print that was paused on purpose goes on only when it is chosen", RedButton.Buttons("Jacques", "all", false, one, two),
            can(jacques, Triple("the Prusa", "paused before", true)).buttons(""))
        assertEquals(RedButton.Buttons("2 of 3", "all", false, listOf("jacques", "branzino"), listOf("jacques", "branzino", "the Prusa")),
            can(jacques, Triple("branzino", "paused", true), Triple("the Prusa", "paused before", true)).buttons(""))
        assertEquals("one can't be reached", RedButton.Buttons("Jacques", "Jacques", false, one, one), can(jacques, Triple("the Prusa", "away", false)).buttons(""))
        assertEquals("one is ended already: all that is left", RedButton.Buttons("all", "all", false, two, two), can(jacques, prusa, Triple("branzino", "ended", false)).buttons(""))
        assertEquals(RedButton.Buttons("The Prusa", "The Prusa", false, listOf("the Prusa"), listOf("the Prusa")), can(jacques, prusa).buttons("the Prusa"))
        // It has gone on, or was ended: Resume and Kill are nobody's until they tap again, and never the other machine's.
        for (how in listOf("resuming", "running", "ending", "ended", "nothing"))
            assertEquals(how, RedButton.Buttons(), can(jacques, Triple("the Prusa", how, false)).buttons("the Prusa"))
        assertEquals("gone from the list", RedButton.Buttons(), can(jacques).buttons("the Prusa"))
        assertEquals("tapped once more", "Jacques", can(jacques, Triple("the Prusa", "ended", false)).buttons("").kill)
        assertFalse("not this watch's to say", told(true, false, true, jacques).buttons("").any)
        val its = can(jacques, prusa)
        assertTrue("the arm homes after a kill: said before one for all, or for that one", its.warning(two).isNotEmpty() && its.warning(one).isNotEmpty())
        assertEquals("", its.warning(listOf("the Prusa")))
    }

    @Test fun `with nothing left to let go on or to end, Done is there`() {
        fun its(goesOn: Boolean, going: Boolean, trouble: Boolean) = RedButton.parse(JSONObject().put("on", true).put("shown", true).put("own", true).put("going", going)
            .put("trouble", trouble).put("can", JSONObject().put("resume", goesOn))).buttons("")
        assertTrue(its(goesOn = false, going = false, trouble = false).done)
        assertFalse("something is still on its way", its(goesOn = false, going = true, trouble = false).done)
        assertTrue("on its way for ever, maybe: it can't be reached", its(goesOn = false, going = true, trouble = true).done)
        assertFalse(its(goesOn = true, going = false, trouble = false).done)
    }

    @Test fun `a printer that doesn't answer isn't told of as one with nothing to do`() {
        val its = told(true, true, true, Triple("jacques", "paused", true), Triple("branzino", "nothing", false), Triple("the Prusa", "quiet", false)).machines
        assertEquals(listOf(false, true, true), its.map { it.idle })
        assertEquals(listOf(false, false, true), its.map { it.quiet })
    }

    @Test fun `a print that was paused before they were frozen goes on only by its name`() {
        val its = told(true, true, true, Triple("jacques", "paused", true), Triple("the Prusa", "paused before", true)).machines
        assertEquals(listOf(true, false), its.map { it.withAll })
        assertEquals(listOf(true, true), its.map { it.goesOn })
        assertEquals("and with nothing frozen it is what Resume is for", listOf(true), told(false, true, true, Triple("the Prusa", "paused", true)).machines.map { it.withAll })
    }

    @Test fun `with Puck on the screen, a freeze from the dashboard comes up within seconds`() {
        puck.freeze("before"); puck.change { on = false; shown = false; going = false }
        red.watch(state.watched(front = true, dimmed = false, talking = false, has = true))
        waitFor("a first look") { asked.isNotEmpty() }
        Thread.sleep(200)
        assertEquals("and no more than one every few seconds", 1, asked.size)
        assertFalse("Wi-Fi isn't held for that", wifi)
        red.watch(Watch.Off); Thread.sleep(50)
        red.glance(); red.watch(Watch.Line)   // (what happens as Puck comes to the front)
        waitFor("a glance") { asked.size == 2 }
        Thread.sleep(200)
        assertEquals("and that was the first look", 2, asked.size)
        puck.freeze("the dashboard's")
        waitFor("the face", 7000) { state.open && state.told?.on == true }
    }

    @Test fun `how closely it is looked at`() {
        val nothing = RedButton.State()
        assertEquals("Puck idle on the screen", Watch.Line, nothing.watched(true, false, false, true))
        assertEquals("no machine that could be frozen", Watch.Off, nothing.watched(true, false, false, false))
        assertEquals("a conversation says so by itself", Watch.Off, nothing.watched(true, false, true, true))
        assertEquals("dimmed, nobody looks", Watch.Off, nothing.watched(true, true, false, true))
        assertEquals("another app", Watch.Off, nothing.watched(false, false, false, true))
        val frozen = told(true, true, true, Triple("jacques", "paused", true))
        assertEquals(Watch.Face, RedButton.State(open = true, told = frozen).watched(true, false, true, true))
        assertEquals("put away, also while they talk", Watch.Line, RedButton.State(told = frozen).watched(true, false, true, true))
        assertEquals("dimmed, and something is still to come", Watch.Face, RedButton.State(open = true, press = Press.Telling).watched(true, true, false, true))
        assertEquals(Watch.Off, RedButton.State(open = true, press = Press.Telling).watched(false, true, false, true))
    }

    @Test fun `a glance as Puck comes to the front finds what is frozen`() {
        puck.freeze("the dashboard's")
        red.glance()
        waitFor("up") { state.open && state.told?.on == true }
    }

    @Test fun `once they go on the face goes by itself`() {
        puck.atOnce = true
        red.press(); red.watch(Watch.Face)
        waitFor("frozen") { state.told?.on == true }
        red.order("resume", emptyList(), state.told!!.ticket)
        waitFor("going on") { state.told?.on == false }
        assertTrue(state.open)
        puck.change { going = false }
        Thread.sleep(1000)
        assertTrue("long enough to be read", state.open)
        waitFor("gone", 6000) { !state.open }
    }

    @Test fun `an order goes once, over the way that answered, with the ticket of what they saw`() {
        puck.atOnce = true
        ways = listOf("slow", "home")
        goes = { w, a, _ -> if (w == "slow") delay(400); puck.answer(a) }
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        locked = false
        red.order("kill", listOf("prusa"), "t-seen")
        red.order("resume", emptyList(), "t-later")   // (a second one while that is under way isn't sent)
        waitFor("done") { state.ordering.isEmpty() && puck.done.size == 2 }
        assertTrue(state.rests)
        red.order("kill", emptyList(), "t-again")   // (held down again, unsure whether it worked: it would be for the others)
        Thread.sleep(200)
        assertEquals(2, puck.done.size)
        assertEquals("kill [\"prusa\"] t-seen", puck.done.last())
        val order = asked.single { it.second.getString("do") == "kill" }
        assertEquals("home", order.first)
        assertEquals(false, order.second.getBoolean("locked"))
        assertEquals("", state.note)
    }

    @Test fun `an order refused, unanswered or never sent, each is said for what it is`() {
        puck.atOnce = true
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        puck.refuses = "Somebody pressed again meanwhile, so nothing was done."
        red.order("resume", emptyList(), "old")
        waitFor("said") { state.note == puck.refuses }
        assertTrue("and they still stand", state.told!!.on)
        waitFor("felt") { buzzes(Felt.Trouble) == 1 }
        fun rested() = waitFor("the last one is over") { state.ordering.isEmpty() && !state.rests }
        rested()
        goes = { _, a, _ -> if (a.getString("do") == "look") puck.answer(a) else throw IOException("no answer") }
        red.order("resume", emptyList(), "t")
        waitFor("said") { state.note == RedButton.MAY_START }
        rested()
        red.order("kill", listOf("prusa"), "t")
        waitFor("said") { state.note == RedButton.LOOK_THERE }
        rested()
        puck.change { its = listOf(Held.machine("jacques", "paused"), Held.machine("prusa", "paused")) }
        red.watch(Watch.Face)
        waitFor("looked at") { state.told!!.machines.size == 2 }
        red.watch(Watch.Off)
        red.order("kill", listOf("jacques", "prusa"), "t")   // (Jacques' arm would home: their hands come first)
        waitFor("said") { state.note == RedButton.MAY_MOVE }
        rested()
        red.order("release", emptyList(), "t")
        waitFor("said") { state.note == RedButton.NOT_SURE }
        rested()
        assertEquals("sent once each", 5, asked.count { it.second.getString("do") in setOf("resume", "kill", "release") })
        ways = emptyList()
        red.order("resume", emptyList(), "t")
        waitFor("said") { state.note == RedButton.NOT_SENT }
    }

    @Test fun `what an order may have done is said over anything, also with the face put away meanwhile`() {
        puck.atOnce = true
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        goes = { _, a, _ -> if (a.getString("do") == "look") puck.answer(a) else { delay(300); throw IOException("no answer") } }
        red.order("resume", emptyList(), state.told!!.ticket)
        red.putAway()
        waitFor("the face is back") { state.open && state.note == RedButton.MAY_START }
        waitFor("felt") { felt.last() == Felt.Trouble to RedButton.MAY_START }
    }

    @Test fun `the watch stays awake, and on Wi-Fi, for the answer to an order`() {
        puck.atOnce = true
        red.press()
        waitFor("Puck has it, and all is still") { buzzes(Felt.Stands) == 1 && awake.get() == 0 && !wifi }
        goes = { _, a, _ -> if (a.getString("do") == "look") puck.answer(a) else { delay(800); throw IOException("no answer") } }
        red.order("resume", listOf("prusa"), "t")   // (and the wrist goes down)
        Thread.sleep(400)
        assertTrue("held $awake, $wifi", awake.get() == 1 && wifi)
        waitFor("the word") { felt.last() == Felt.Trouble to RedButton.MAY_START }
        waitFor("let go of") { awake.get() == 0 && !wifi }
    }

    @Test fun `the same words a second time stay as long as the first`() {
        goes = { _, _, _ -> throw IOException("no answer") }
        red.order("resume", listOf("jacques"), "t")
        waitFor("said") { state.note == RedButton.MAY_START }
        waitFor("it is taken again") { !state.rests }
        Thread.sleep(2500)
        red.order("resume", listOf("jacques"), "t")
        waitFor("said again") { state.note == RedButton.MAY_START && state.rests }
        Thread.sleep(3500)   // (over the time of the first)
        assertEquals(RedButton.MAY_START, state.note)
        waitFor("and gone after that") { state.note.isEmpty() }
    }

    @Test fun `the late answer to Done leaves the face of the next press alone`() {
        puck.atOnce = true
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        val over = JSONObject(puck.told().toString()).put("on", false).put("shown", false)   // (as it was before that press)
        goes = { _, a, _ -> if (a.getString("do") == "release") { delay(500); over } else puck.answer(a) }
        red.order("release", emptyList(), "t")
        Thread.sleep(150)
        red.press()
        waitFor("the next freeze is up") { puck.done.size == 2 && state.press == Press.None }
        waitFor("the answer to Done") { state.ordering.isEmpty() }
        Thread.sleep(100)
        assertTrue("its face is gone", state.open)
    }

    @Test fun `nor does it when Puck hasn't answered that press yet`() {
        puck.atOnce = true
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        val over = JSONObject(puck.told().toString()).put("on", false).put("shown", false)
        goes = { _, a, _ -> if (a.getString("do") == "release") { delay(400); over } else awaitCancellation() }
        red.order("release", emptyList(), "t")
        Thread.sleep(150)
        red.press()
        waitFor("the answer to Done") { state.ordering.isEmpty() }
        Thread.sleep(100)
        assertTrue("its face is gone: $state", state.open && state.press == Press.Telling)
    }

    @Test fun `an answer from before is not taken for how it stands now`() {
        puck.freeze("the dashboard's")
        val slow = AtomicInteger()
        goes = { _, a, _ -> if (a.getString("do") == "look" && slow.getAndIncrement() == 0) { val old = puck.told(); delay(500); old } else puck.answer(a) }
        red.glance()
        Thread.sleep(100)
        puck.change { going = false }
        red.press()
        waitFor("Puck has it") { state.press == Press.None && state.told != null }
        val now = state.told!!.n
        Thread.sleep(700)
        assertTrue("the late one was put on the screen", state.told!!.n >= now)
    }

    @Test fun `the wrist up again after a while, what was so then is marked as old until Puck has looked`() {
        puck.atOnce = true
        red.press(); red.watch(Watch.Face)
        waitFor("Puck has it") { state.press == Press.None && state.told?.on == true }
        red.watch(Watch.Off)
        Thread.sleep(5300)
        goes = { _, a, _ -> delay(500); puck.answer(a) }
        red.watch(Watch.Face)
        assertTrue(state.old)
        waitFor("looked at again") { !state.old }
        red.watch(Watch.Off); red.watch(Watch.Face)
        assertFalse("a moment ago is now", state.old)
        // ...and the line, whose looks are further apart
        red.putAway(); red.watch(Watch.Line)
        assertFalse(state.old)
        red.watch(Watch.Off)
        Thread.sleep(10_300)
        red.watch(Watch.Line)
        assertTrue(state.old && state.line("14:05") == "Frozen at 14:05")
    }

    @Test fun `whether the watch is locked goes along with everything, as it is then`() {
        locked = true
        red.press()
        waitFor("Puck has it") { state.press == Press.None }
        assertTrue(freezes().all { it.second.getBoolean("locked") })
        locked = false
        red.watch(Watch.Face)
        waitFor("a look unlocked") { asked.any { it.second.getString("do") == "look" && !it.second.getBoolean("locked") } }
    }

    @Test fun `nonsense in an answer is no way to a button that does something`() {
        val t = RedButton.parse(JSONObject("""{"on": true, "shown": true, "can": {"resume": true, "kill": true}, "own": false, "machines": [7, null, {"id": "a", "can": {"kill": true}}]}"""))
        assertTrue(!t.goesOn && !t.ends && t.machines.single().let { !it.ends && !it.goesOn })
        val ticket = "1f-ab-" + (1..20).joinToString(",") { "machine-number-$it-of-the-lab" } + "-" + "c".repeat(32)
        assertEquals("a ticket names the machines, and a part of one is none", ticket, RedButton.parse(JSONObject().put("ticket", ticket)).ticket)
        val long = RedButton.parse(JSONObject().put("title", "x".repeat(900)).put("machines", JSONArray(List(90) { JSONObject().put("called", "y".repeat(900)).put("words", "z".repeat(900)) })))
        assertTrue(long.title.length <= 60 && long.machines.size <= 20 && long.machines.all { it.called.length <= 40 && it.words.length <= 120 })
    }
}

/** ...and in the app: PuckClient against a server that checks and signs as Puck does (app.freeze_from_device). */
class RedClientTest {
    private val key = "0123456789abcdef".repeat(4)
    private val puck = Held()
    private val home = MockWebServer()
    private val away = MockWebServer()
    private val ca = HeldCertificate.Builder().certificateAuthority(0).build()
    private val cert = HeldCertificate.Builder().signedBy(ca).addSubjectAlternativeName("localhost").build()
    private val got = CopyOnWriteArrayList<Pair<String, JSONObject>>()     // where it came in, and what
    private val talk = CopyOnWriteArrayList<JSONObject>()
    private val wrong = CopyOnWriteArrayList<String>()                     // what Puck would have refused, and why
    @Volatile private var signs = true
    @Volatile private var drops = false
    @Volatile private var cuts: (String) -> Boolean = { false }           // hung up on, once Puck has read what is asked (what: "resume")
    @Volatile private var ws: WebSocket? = null
    private lateinit var c: FakeContext
    private var app: PuckClient? = null

    private fun mac(key: String, text: String) = Mac.getInstance("HmacSHA256").run {
        init(SecretKeySpec(key.chunked(2).map { it.toInt(16).toByte() }.toByteArray(), "HmacSHA256"))
        doFinal(text.toByteArray()).joinToString("") { "%02x".format(it) }
    }
    private inner class Answers(private val where: String) : Dispatcher() {
        override fun dispatch(request: RecordedRequest): MockResponse = when {
            request.path == "/puck/freeze" -> {
                val body = request.body.readUtf8()
                if (drops) MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE) else {
                    if (request.method != "POST") wrong += "a ${request.method}"
                    if (request.getHeader("Origin") != null) wrong += "as a web page"
                    val paired = c.getSharedPreferences("puck", 0).getBoolean("paired", false)
                    if (where == "away" && request.getHeader("X-Puck-Key") != key) wrong += "from away without the key"
                    if (where == "home" && request.getHeader("X-Puck-Key") != null) wrong += "the key over plain http"
                    if (where == "home" && paired && request.getHeader("X-Puck-Proof") != mac(key, "red:${request.getHeader("Device-Id")}\n$body")) wrong += "no proof"
                    val o = JSONObject(body)
                    got += where to o
                    val said = kotlinx.coroutines.runBlocking { puck.answer(o) }.toString()
                    if (cuts(o.getString("do"))) MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST) else MockResponse().setBody(said).apply {
                        request.getHeader("X-Puck-Nonce")?.let { if (signs) setHeader("X-Puck-Sig", mac(key, "nonce:red:$it\n$said")) }
                    }
                }
            }
            request.path!!.contains("ota") -> {
                val said = """{"websocket":{"url":"ws://127.0.0.1:${home.port}/xiaozhi/v1/","token":"t"}}"""
                MockResponse().setBody(said).setHeader("X-Puck-Sig", mac(key, "nonce:${request.getHeader("X-Puck-Nonce")}\n$said"))
            }
            else -> MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) { ws = webSocket }
                override fun onMessage(webSocket: WebSocket, text: String) {
                    val m = JSONObject(text)
                    if (m.getString("type") == "hello") webSocket.send("""{"type":"hello"}""") else if (m.getString("type") == "freeze") talk += m
                    else if (m.getString("type") == "abort") webSocket.send("""{"type":"tts","state":"stop"}""")
                }
                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { webSocket.close(1000, null) }
            })
        }
    }

    @Before fun up() {
        World.reset()
        c = FakeContext(Files.createTempDirectory("puck").toFile())
        home.dispatcher = Answers("home"); home.start()
        away.useHttps(HandshakeCertificates.Builder().heldCertificate(cert, ca.certificate).build().sslSocketFactory(), false)
        away.dispatcher = Answers("away"); away.start()
    }
    @After fun down() {
        puck.change { going = false; on = false; shown = false }
        app?.close()
        // (whatever still looks on hears that it is over: else it told the next test that Puck isn't answering)
        val end = System.nanoTime() + 1_500_000_000
        do Thread.sleep(50) while ((World.wifiHeld != 0 || World.wakeLocks.get() != 0) && System.nanoTime() < end)
        runCatching { home.shutdown() }; runCatching { away.shutdown() }
        World.reset()
    }

    private fun watch(paired: Boolean = true, set: String = "127.0.0.1:${home.port}", far: String = "https://127.0.0.1:1"): PuckClient {
        c.getSharedPreferences("puck", 0).edit().putString("key", key).putBoolean("paired", paired).commit()
        return PuckClient(c, home = set, away = far).also {
            app = it
            val trusting = HandshakeCertificates.Builder().addTrustedCertificate(ca.certificate).build()
            PuckClient::class.java.getDeclaredField("http").apply { isAccessible = true }.let { f ->   // (the stand-in's certificate)
                f.set(it, (f.get(it) as okhttp3.OkHttpClient).newBuilder().sslSocketFactory(trusting.sslSocketFactory(), trusting.trustManager).build())
            }
        }
    }
    private val state get() = app!!.red.state.value
    private fun waitFor(what: String, ms: Long = 5000, ok: () -> Boolean) {
        val end = System.nanoTime() + ms * 1_000_000
        while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what ($state; got $got; wrong $wrong)"); Thread.sleep(3) }
    }
    private fun frozen() = waitFor("Puck has it") { state.press == Press.None && state.told?.on == true }

    @Test fun `at home it needs no conversation, proves whose it is, and lets the Wi-Fi go again`() {
        val p = watch()
        p.freeze()
        frozen()
        assertEquals(emptyList<String>(), wrong.toList())
        assertEquals(Phase.Idle, p.phase.value)
        assertTrue("no microphone for it", World.mics.isEmpty())
        assertTrue("held while a machine is still on its way", World.wifiHeld == 1 && World.wakeLocks.get() > 0)
        puck.change { going = false }
        waitFor("let go") { World.wifiHeld == 0 && World.wakeLocks.get() == 0 }
    }

    @Test fun `an answer that isn't signed for this watch is none, and it says that Puck can't be reached`() {
        signs = false
        watch().freeze()
        waitFor("the alarm") { state.press == Press.Unreached }
        assertNull("nothing of it is shown", state.told)
        signs = true
        frozen()
    }

    @Test fun `before it is paired it works at home, with no proof to give and nothing it may let go on`() {
        signs = false; puck.own = false
        watch(paired = false).freeze()
        frozen()
        assertFalse(state.told!!.goesOn || state.told!!.ends)
    }

    @Test fun `unpaired, an answer from beyond its own Wi-Fi is nobody's`() {
        signs = false
        World.link = android.net.LinkProperties(listOf(android.net.LinkAddress(java.net.InetAddress.getByName("10.1.2.3"), 24)))
        watch(paired = false).freeze()
        waitFor("the alarm") { state.press == Press.Unreached }
        assertEquals("not even asked there", 0, got.size)
    }

    @Test fun `away from home, over the phone's link, with the key and over https`() {
        World.wifi = false; World.phone = true
        watch(set = "", far = "https://localhost:${away.port}").freeze()
        frozen()
        assertEquals(setOf("away"), got.map { it.first }.toSet())
        assertEquals(emptyList<String>(), wrong.toList())
    }

    @Test fun `a phone's link with no internet behind it is no way`() {
        World.wifi = false; World.phone = true; World.phoneOnline = false
        watch(far = "https://localhost:${away.port}").freeze()
        waitFor("the alarm") { state.press == Press.Unreached }
        assertEquals(0, got.size)
        World.phoneOnline = true
        frozen()
    }

    @Test fun `Wi-Fi still asleep, the phone's link takes it home at once`() {
        World.wifiDelayMs = 3000; World.phone = true
        val since = System.nanoTime()
        watch().freeze()
        frozen()
        assertTrue("${(System.nanoTime() - since) / 1_000_000} ms", (System.nanoTime() - since) / 1_000_000 < 1500)
        assertEquals(emptyList<String>(), wrong.toList())
    }

    @Test fun `in a conversation it goes into that too, as the same press, and Puck goes quiet`() {
        val p = watch()
        p.tap()
        waitFor("listening") { p.phase.value == Phase.Listening && ws != null }
        ws!!.send("""{"type":"tts","state":"start"}""")
        waitFor("talking") { p.phase.value == Phase.Speaking }
        p.freeze()
        waitFor("quiet") { p.phase.value != Phase.Speaking }
        frozen()
        waitFor("said there too") { talk.isNotEmpty() }
        assertEquals(got.first { it.second.getString("do") == "freeze" }.second.getString("press"), talk.single().getString("press"))
        assertEquals(listOf("freeze"), puck.done.toList())
    }

    @Test fun `a light or a gauge is out of the way of it`() {
        val p = watch()
        p.device.torch.value = "white"
        p.freeze()
        assertEquals("", p.device.torch.value)
    }

    @Test fun `Puck closed right after the press, it goes out all the same, and trouble is a notification`() {
        World.wifiDelayMs = 500
        val p = watch()
        p.freeze()
        p.close()
        waitFor("Puck has it") { puck.done.isNotEmpty() }
        puck.change { trouble = true; going = false }
        waitFor("a notification") { World.shown.isNotEmpty() }
        assertEquals("The Prusa: no answer: stop it by hand", World.shown.values.single().text.toString())
        waitFor("let go") { World.wifiHeld == 0 && World.wakeLocks.get() == 0 }
    }

    @Test fun `pressed on a timer's alert, it is with Puck before Puck's own screen is up, and is one press`() {
        val alert = watch()
        val made = alert.red.ahead()
        waitFor("Puck has it") { puck.done == listOf("freeze") }
        assertFalse("nothing is shown there", state.open)
        waitFor("let go of") { World.wifiHeld == 0 && World.wakeLocks.get() == 0 }
        val own = watch()   // (Puck's own screen, seconds later)
        own.freeze(made)
        frozen()
        assertTrue(state.open)
        assertEquals(listOf("freeze"), puck.done)
        assertEquals("felt once", 1, World.vibrations)
        alert.close()
    }

    @Test fun `a connection gone without a word costs no more than the next go`() {
        val p = watch()
        p.freeze(); frozen()
        puck.change { going = false }
        waitFor("still") { state.told?.going == false }
        drops = true
        Thread.sleep(200)
        val since = System.nanoTime()
        p.freeze()
        Thread.sleep(300)
        drops = false
        waitFor("the second press") { puck.done.size == 2 }
        assertTrue("${(System.nanoTime() - since) / 1_000_000} ms", (System.nanoTime() - since) / 1_000_000 < 1200)
    }

    @Test fun `Puck closed and opened again right after the press, what became of it is a notification`() {
        val p = watch()
        drops = true
        p.freeze()
        p.close()
        val front = MainActivity::class.java.getDeclaredField("front").apply { isAccessible = true }
        val again = PuckClient(c, home = "127.0.0.1:${home.port}", away = "https://127.0.0.1:1")
        try {
            front.set(null, again)   // (its screen is the one they see, and that one knows of no press)
            waitFor("told all the same") { World.shown.isNotEmpty() }
            assertEquals(RedButton.CANT_REACH, World.shown.values.single().text.toString())
            World.shown.clear()
            front.set(null, p)
            Alert.red(c, Felt.Trouble, "on the screen", seen = MainActivity.shows(p))
            assertTrue("on the screen it isn't one", World.shown.isEmpty())
        } finally { front.set(null, null); again.close(); drops = false }
        waitFor("Puck has it") { puck.done.isNotEmpty() }
    }

    private fun far() {
        World.wifi = false; World.phone = true
        World.names["localhost"] = listOf("127.0.0.1")   // (one address, whatever this computer has for it: at GitHub ::1 as well)
    }

    @Test fun `one address of Puck's name down, the next one is asked at once`() {
        far()
        World.names["localhost"] = listOf("127.0.0.2", "127.0.0.1")   // (nobody listens on the first)
        val since = System.nanoTime()
        watch(set = "", far = "https://localhost:${away.port}").freeze()
        frozen()
        assertTrue("${(System.nanoTime() - since) / 1_000_000} ms", (System.nanoTime() - since) / 1_000_000 < RedButton.AGAIN_MS)
    }

    @Test fun `one address of Puck's name swallowing everything, the next go begins with another`() {
        far()
        java.net.ServerSocket(away.port, 50, java.net.InetAddress.getByName("127.0.0.2")).use {   // (connected, and then nothing)
            World.names["localhost"] = listOf("127.0.0.2", "127.0.0.1")
            val since = System.nanoTime()
            watch(set = "", far = "https://localhost:${away.port}").freeze()
            frozen()
            assertTrue("${(System.nanoTime() - since) / 1_000_000} ms", (System.nanoTime() - since) / 1_000_000 < RedButton.AGAIN_MS + 700)
        }
    }

    @Test fun `a lookup that hangs is waited for once, and then Puck is asked where it was last`() {
        far()
        c.getSharedPreferences("puck", 0).edit().putString("red_name localhost", "127.0.0.1").commit()   // (from a look on another day)
        World.lookupMs = 20_000
        val since = System.nanoTime()
        watch(set = "", far = "https://localhost:${away.port}").freeze()
        frozen()
        assertTrue("${(System.nanoTime() - since) / 1_000_000} ms", (System.nanoTime() - since) / 1_000_000 < RedButton.AGAIN_MS + 700)
        assertEquals("kept for the next time", "127.0.0.1", c.getSharedPreferences("puck", 0).getString("red_name localhost", ""))
    }

    @Test fun `lookups that hang don't stand in the way of the next go`() {
        far()
        World.lookupMs = 20_000
        watch(set = "", far = "https://localhost:${away.port}").freeze()
        waitFor("several hang", 9000) { World.lookups.get() >= 6 }   // (more than OkHttp has under way to one host)
        World.lookupMs = 0
        val since = System.nanoTime()
        frozen()
        assertTrue("${(System.nanoTime() - since) / 1_000_000} ms", (System.nanoTime() - since) / 1_000_000 < RedButton.AGAIN_MS + 700)
        assertEquals("127.0.0.1", c.getSharedPreferences("puck", 0).getString("red_name localhost", ""))
    }

    @Test fun `hung up on in the middle, a stop goes out again at once, and what lets them go on does not`() {
        val p = watch()
        puck.atOnce = true
        p.freeze(); p.red.watch(Watch.Face)
        frozen()
        cuts = { it == "resume" }
        p.red.order("resume", emptyList(), state.told!!.ticket)
        waitFor("nobody knows") { state.note == RedButton.MAY_START }
        assertEquals("once, whatever became of it", 1, got.count { it.second.getString("do") == "resume" })
        val left = AtomicInteger(1)
        cuts = { it == "freeze" && left.getAndDecrement() > 0 }
        val before = got.count { it.second.getString("do") == "freeze" }
        val since = System.nanoTime()
        p.freeze()
        frozen()
        assertTrue("${(System.nanoTime() - since) / 1_000_000} ms", (System.nanoTime() - since) / 1_000_000 < RedButton.AGAIN_MS + 500)
        val presses = got.filter { it.second.getString("do") == "freeze" }.drop(before).map { it.second.getString("press") }
        assertTrue("two goes, one press: $presses", presses.size >= 2 && presses.toSet().size == 1)
    }

    @Test fun `over a timer that rings the button is felt, and the timer goes on after it`() {
        for (what in Felt.values()) {
            val alone = Alert.knock(what, 0)
            assertTrue("off, on, off, on", alone.size % 2 == 0 && alone[0] == 0L)
            val over = Alert.knock(what, 33_500)
            assertEquals("the knock first", alone.toList(), over.take(alone.size))
            assertEquals("a pause between them", 900L, over[alone.size])
            assertEquals("ten more times", 10 * 6, over.size - alone.size - 1)
            assertEquals("and as it began", listOf(500L, 300L, 500L, 300L, 500L, 1200L), over.drop(alone.size + 1).take(6))
        }
        assertEquals("its time is over", Alert.knock(Felt.Pressed, 0).toList(), Alert.knock(Felt.Pressed, -5000).toList())
        assertTrue("not for longer than it rings", Alert.knock(Felt.Pressed, Long.MAX_VALUE / 2).sum() < 95_000)
    }

    @Test fun `a resume is signed for, sent once, and goes with the ticket`() {
        val p = watch()
        puck.atOnce = true
        p.freeze(); p.red.watch(Watch.Face)   // (as the screen does: the Wi-Fi stays for it)
        frozen()
        val ticket = state.told!!.ticket
        p.red.order("resume", listOf("prusa"), ticket)
        waitFor("done") { puck.done.size == 2 }
        assertEquals("resume [\"prusa\"] $ticket", puck.done.last())
        assertEquals(emptyList<String>(), wrong.toList())
        assertEquals(1, got.count { it.second.getString("do") == "resume" })
    }

    // ---- pressed as the app was stopped for its update (PuckService.takeOn) ----

    private fun presses() = got.filter { it.second.getString("do") == "freeze" }.map { it.second.getString("press") }
    private fun kept() = c.getSharedPreferences("puck", 0).getString("red_press", "")!!
    private fun startedAgain(press: String, ago: Long) {
        c.getSharedPreferences("puck", 0).edit().putString("key", key).putBoolean("paired", true).putString("set_home", "127.0.0.1:${home.port}")
            .putString("set_away", "").putString("red_press", "$press ${System.currentTimeMillis() - ago}").commit()
        PuckService.Companion::class.java.getDeclaredMethod("takeOn", android.content.Context::class.java).apply { isAccessible = true }.invoke(PuckService.Companion, c)
    }

    @Test fun `unanswered as the app was stopped - the new one sends the same press again, once`() {
        android.os.Process.started = android.os.SystemClock.elapsedRealtime()
        try {
            for ((draws, press) in listOf(false to "00112233aabbccd1", true to "00112233aabbccd2")) {
                android.provider.Settings.draws = draws
                World.log.clear()
                startedAgain(press, ago = 3_000)
                waitFor("Puck has it") { press in presses() }
                waitFor("done with") { kept().isEmpty() }
                assertEquals("", PuckService.pressed(c))
                assertEquals("on the screen, where that may come up", draws, World.log.any { "startActivity" in it })
            }
            assertEquals("two presses, whatever became of them", 2, puck.done.size)
            assertEquals(emptyList<String>(), wrong.toList())
            // Nobody waits for one of a minute ago any more, and one made in this very app is under way.
            got.clear()
            for (ago in listOf(61_000L, -50L)) { startedAgain("00112233aabbccd3", ago); assertEquals("", PuckService.pressed(c)) }
            Thread.sleep(300)
            assertEquals(emptyList<String>(), presses())
        } finally { android.provider.Settings.draws = false; android.os.Process.started = 0 }
    }
}
