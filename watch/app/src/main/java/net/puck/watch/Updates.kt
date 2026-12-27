package net.puck.watch

import android.util.Log
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import net.puck.watch.PuckClient.Phase
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.nio.channels.OverlappingFileLockException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

/** A newer app than this one, as Puck's server names it in a config check. [hold]: what it had better wait for ("Jacques is
 *  running"), which the server says only when no conversation follows. */
data class Offer(val version: String, val code: Long, val size: Long, val sha256: String, val url: String, val hold: String = "") {
    companion object {
        const val MOST_BYTES = 64L * 1024 * 1024   // (server: watchapp.py; the app is 3 MB)
        private val VERSION = Regex("""[\w.-]{1,32}""")
        private val SHA = Regex("[0-9a-f]{64}")

        /** What an answer names, if all of it is as it should be and lies where the answer came from ([there]: a host); else
         *  there is none. */
        fun read(o: JSONObject?, scheme: String, there: (String) -> Boolean): Offer? {
            val url = o?.optString("url").orEmpty()
            val host = url.toHttpUrlOrNull()?.host
            if (o == null || host == null || !url.startsWith(scheme) || !there(host)) return null
            return Offer(o.optString("version"), o.optLong("code"), o.optLong("size"), o.optString("sha256"), url, o.optString("hold").trim().take(80))
                .takeIf { VERSION.matches(it.version) && it.code in 1..Int.MAX_VALUE && it.size in 1..MOST_BYTES && SHA.matches(it.sha256) }
        }
    }
}

/** What a check said: the app to fetch over [http] ([offer]; null: nothing newer than this one). [alone]: no conversation
 *  followed, so the server has also said whether it had better wait ([Offer.hold]). [ahead]: it was asked before the tap
 *  ([Ready]), and left out what this app says once (ServerCheck.request). */
class Found(val offer: Offer?, val http: OkHttpClient, val alone: Boolean, val ahead: Boolean = false)

/** Puck's screen, for as long as there is one (PuckClient). */
interface Front {
    val phase: StateFlow<Phase>
    /** The conversation on its way was tapped for, and is about nothing yet: no lab note to go on with, no alert. */
    val plain: Boolean
    /** What an update would get in the way of there ("": nothing), beside a conversation. [seen]: somebody may be looking. */
    fun busy(why: Updater.Why, seen: Boolean): String
    /** Said into the conversation that is open, if one is (updating.py). */
    fun tell(state: String, o: Offer)
    /** It goes in: the conversation ends, and the microphone goes off. */
    fun leave()
    /** It didn't go in after all, and they had tapped to talk. */
    fun talk()
}

/** All of it that is Android's (OnWatch). */
interface Ground {
    val code: Long
    val version: String
    val dir: File
    /** What this watch says of itself in a check: whether it can put an update in by itself, and what the server chooses one by. */
    fun about(): JSONObject
    /** Asks Puck's server about the update alone. Null: it couldn't be asked. */
    suspend fun check(): Found?
    /** What is wrong with a file as an update of this app ("": nothing). */
    fun wrong(apk: File, o: Offer): String
    /** Has Android put it in. If that works, this app is stopped in the middle of it; else it comes back with the reason.
     *  [quick]: somebody waits for it; what Android can do later is left for later.
     *  [waits]: asked once more, right before Android has it. If something has come in the way of it by then, it isn't put in. */
    suspend fun install(apk: File, o: Offer, quick: Boolean, waits: () -> String): String
    /** What else on the watch it would get in the way of ("": nothing): a timer, a call, an empty battery. */
    fun busy(why: Updater.Why): String
    /** Nobody is at the watch, as far as that can be told without the app: it is dark, and nothing is said or listened to on it. */
    fun idle(): Boolean
    /** What was changed a moment ago is on the disk: this app is about to be stopped. */
    fun written()
    /** The watch stays awake until what is returned is called, or for [mostMs]. */
    fun awake(mostMs: Long): () -> Unit
    fun now(): Long   // the clock's time, ms
    fun up(): Long    // since the watch started, asleep or not, ms
}

/**
 * The app's own update, over the air, and the first thing at every wake of Puck.
 *
 * Whether there is a newer app, Puck's server says in its answer to a config check: the one before each conversation, the one in
 * the background every few minutes (PuckService), and one for this alone when Puck is opened, or the wrist raised, without a
 * question. It is fetched, looked over, and handed to Android, which puts it in without asking anybody (an app may update
 * itself), stops this one and starts the new one, and that brings Puck back as it was. It takes a few seconds.
 *
 *  - At a wake, the first use after Puck was left alone for a minute, it is on the screen, and goes in. Whoever begins to talk
 *    is answered first, without having to say why: the microphone is on from their tap as ever, and Puck's server says when
 *    nobody has spoken for a moment (updating.py). "Not now", tapped or said, puts it off too.
 *  - Put off, or found in the background, it goes in by itself once Puck is left alone.
 *  - Asked for by voice ("update yourself"), at once.
 *
 * And never while it would be in the way: of a conversation, the red button, a protocol, a timer about to ring ([Front.busy],
 * [Ground.busy]), or a robot that is running ([Offer.hold]). One that doesn't go in is tried again later, further and further
 * apart; one that breaks off on the way goes on from there.
 *
 * What it leans on: the offer comes in an answer that is signed with this watch's key, or over https (ServerCheck); it names the
 * app by its SHA-256; and Android takes an update only from whoever signed the app that is there, and never an older one.
 */
class Updater(private val ground: Ground, private val scope: CoroutineScope, private val t: Times = Times()) {
    /** Why it goes in now. */
    enum class Why { Wake, Rest, Asked }
    /** Puck's screen: not in front, in front but dark (the wrist is down), or in front of somebody. */
    enum class Place { Away, Dark, Seen }
    /** How the new app brings Puck back: not by itself, on the screen, listening as well, or saying an alert that came meanwhile. */
    enum class Back { Not, Screen, Talk, Alert }
    enum class Step { Coming, Ready, GoingIn }
    /** The update on Puck's screen; [share] of it is here. */
    data class Face(val version: String, val step: Step, val share: Float = 1f)

    /** (ms; less in a test) */
    class Times(
        val rest: Long = 60_000L,          // Puck left alone for so long: the next use is a wake, and an update may go in by itself
        val restAfterNo: Long = 300_000L,  // ...in the time after it was put off, for so long
        val wake: Long = 10_000L,          // the first moments of a use: where an update comes first
        val face: Long = 3_000L,           // on the screen for so long before it goes in, for a "Not now"
        val noFace: Long = 3_600_000L,     // "Not now": not on the screen again for so long
        val noFaceTalked: Long = 600_000L, // ...and when they just began to talk
        val open: Long = 6_000L,           // a conversation on its way, with the update on the screen
        val answer: Long = 10_000L,        // the server's word whether it may go in now (updating.QUIET_S, and the machines are asked)
        val slow: Long = 4_000L,           // looked at how fast it comes, or given up on when nothing does...
        val patience: Long = 25_000L,      // ...and with more than this still to go, nobody is kept waiting for it
        val stall: Long = 20_000L,         // nothing came for so long, and nobody waits: broken off
        val sure: Long = 60_000L,          // an answer to a check counts for so long
        val look: Long = 5_000L,           // how often one that is here is looked at: may it go in?
        val again: Long = 300_000L,        // the server says it had better wait, or can't be asked: asked again after so long
        val install: Long = 90_000L,       // Android's word on it
        val talks: Long = 20_000L,         // so soon after their tap the microphone may come on again by itself
        val awake: Long = 300_000L,        // the watch kept awake for it, at most
        val silent: Long = 2 * 3_600_000L, // the app hasn't asked for so long: it can't any more, maybe (rescue)
        val stuck: Long = 48 * 3_600_000L, // ...or it asks, and one has waited for so long though nobody put it off
    )

    private class Talk {
        val found = CompletableDeferred<Found?>()   // what this conversation's check said of an update
        val go = CompletableDeferred<Boolean>()     // the server's word: nobody is speaking
    }

    private val _face = MutableStateFlow<Face?>(null)
    val face: StateFlow<Face?> = _face
    private val _words = MutableStateFlow("")
    /** To be said on the screen, once ([said]). */
    val words: StateFlow<String> = _words
    fun said() { _words.value = "" }

    private val kept by lazy { ground.dir.mkdirs(); Kept(File(ground.dir, "kept.json")) }
    private val after get() = File(ground.dir, "after.json")
    private fun apk(o: Offer) = File(ground.dir, "${o.sha256}.apk")

    private val lock = Any()
    @Volatile private var front: Front? = null
    private var following: Job? = null
    @Volatile private var place = Place.Away
    @Volatile private var found: Found? = null         // the last answer that named one...
    @Volatile private var last: Found? = null          // ...and the last of all
    @Volatile private var foundAt = LONG_AGO
    private var doing: Job? = null                     // one thing at a time
    private val notDone = mutableSetOf<Job>()          // ...and what was stopped for it, until it has really ended
    @Volatile private var talk: Talk? = null
    @Volatile private var goingIn: Offer? = null       // from here on nothing stops it
    private var back = Back.Not
    private var looking: Job? = null
    private var usedAt = LONG_AGO
    private var wokeAt = LONG_AGO
    private var firstAt = LONG_AGO                     // the wake that has been looked after
    @Volatile private var nextLook = LONG_AGO
    @Volatile private var nextFetch = LONG_AGO
    private var brokeOff = 0
    @Volatile private var off = false

    // ---- what it hears of ----

    /** Puck's screen is there. */
    fun front(f: Front): Unit = synchronized(lock) {
        off = false
        if (front === f) return
        following?.cancel()
        front = f
        was = Phase.Idle
        following = scope.launch { f.phase.collect { follow(f) } }
    }
    private var was = Phase.Idle
    private fun follow(f: Front): Unit = synchronized(lock) {
        val before = was
        if (front !== f) return
        was = f.phase.value
        if (was != before) moved(f, before, was)
    }

    /** ...and gone. */
    fun gone(f: Front): Unit = synchronized(lock) {
        if (front !== f) return
        following?.cancel()
        front = null
        at(Place.Away)
    }

    /** Puck was stopped, until they open it again: so is this. */
    fun off(): Unit = synchronized(lock) { off = true; looking?.cancel(); stop(); atMost(Back.Not) }

    /** They have left Puck by hand, for something else: it doesn't come back over that. (Only then: the watch face takes its place
     *  by itself, too.) */
    fun left(): Unit = synchronized(lock) { atMost(Back.Not) }

    /** Where Puck's screen is now. In front of them again after a while: a wake, and this comes first. */
    fun at(p: Place) {
        val f: Front
        synchronized(lock) {
            val before = place
            place = p
            // Left in the middle of it: then not in front of whatever they left it for. It goes in once Puck is left alone.
            if (p == Place.Away && before != Place.Away) return stop()
            if (p != Place.Seen || before == Place.Seen) return
            off = false
            used()
            tellThem()
            if (comesBack(Back.Screen)) return
            f = front ?: return
            if (firstAt == wokeAt || !justWoken() || f.phase.value !in QUIET) return
            firstAt = wokeAt
        }
        begin("at a wake") { atWake(f) }
    }

    /** Puck is being used: touched, or talked to. */
    fun used(): Unit = synchronized(lock) {
        val now = ground.up()
        if (now - usedAt >= t.rest) wokeAt = now
        usedAt = now
    }
    private fun justWoken() = ground.up() - wokeAt < t.wake

    private fun moved(f: Front, from: Phase, to: Phase) {
        used()
        // (opened in the last moment before it goes in: by a tap, or by an alert that Puck is to say)
        if (to !in QUIET && comesBack(if (f.plain) Back.Talk else Back.Alert)) return
        if (from in QUIET && to in TALKING) {
            val t = if (f.plain && justWoken()) Talk() else null
            talk = t
            if (t == null) return stop()   // Puck is needed: whatever of it was under way waits
            firstAt = wokeAt
            begin("at a wake, to talk") { inTalk(f, t) }
        } else if (to in QUIET) {
            talk?.found?.complete(null)   // (over before it had begun: nothing comes any more)
            if (to == Phase.Error) stop()
        } else if (to !in TALKING && talk != null) {
            talk = null   // (once: what they ask for from here on isn't for this to stop)
            stop()
        }
    }

    /** The answer to a check in the background, or to one for something else than a question. */
    fun checked(f: Found) {
        val was = found?.offer
        took(f)
        if (was != null && was.sha256 != f.offer?.sha256) stop()   // (another one, or none any more)
        if (f.offer != null) look()
    }

    /** The answer to the check of the conversation that was just opened; null: one that can't be trusted with this. */
    fun opened(f: Found?) {
        if (f != null) took(f)
        front?.let(::follow)   // (that they tapped may not have come through yet)
        talk?.found?.complete(f)
    }

    /** The server's word on it, in a conversation (updating.py). */
    fun heard(msg: JSONObject) {
        when (msg.optString("say")) {
            "go" -> talk?.go?.complete(true)
            "wait" -> if (goingIn == null) { putOff(t.noFaceTalked); stop() }
            "later" -> { putOff(t.noFace, notBefore = msg.optLong("at") * 1000); stop() }
            "now" -> front?.let { f -> begin("as they asked") { asked(f) } }
        }
    }

    /** "Not now", a tap beside it, or three for quiet. (Too late for the first two once it goes in; and after the three, the
     *  microphone doesn't come on again by itself.) */
    fun notNow() {
        if (synchronized(lock) { atMost(Back.Screen) }) return
        (face.value ?: return).let { Log.i(TAG, "not now: ${it.version} waits") }
        putOff(t.noFace)
        found?.offer?.let { front?.tell("later", it) }
        stop()
    }

    // ---- how it goes in ----

    /** They have tapped to talk, after Puck was left alone: the microphone is on, and this goes in unless they say something. */
    private suspend fun inTalk(f: Front, talk: Talk) {
        if (waitsFor(Why.Wake, inTalk = true).isNotEmpty()) return hide()   // (then nothing is said of it either)
        showIfHere()   // (fetched ahead: on the screen from the tap on)
        if (withTimeoutOrNull(t.open) { talk.found.join() } == null) hide()   // (then the screen says how it is with the connection)
        val answer = talk.found.await()
        val o = answer?.offer ?: return hide()
        if (!mayShow(o)) return hide()
        if (!isHere(o)) {
            show(o, Step.Coming)
            f.tell("coming", o)
            if (!fetch(answer, waited = true)) return f.tell("not yet", o)
        }
        show(o, Step.Ready)
        if (f.phase.value in QUIET) return first(o)   // (nobody said anything while it came, and the server hung up on that)
        f.tell("ready", o)
        if (withTimeoutOrNull(t.answer) { talk.go.await() } == true) goIn(o, Back.Talk, Why.Wake)
    }

    /** Puck was opened, or the wrist raised, after it was left alone: this first. */
    private suspend fun atWake(f: Front) {
        if (waitsFor(Why.Wake).isNotEmpty()) return
        val answer = withTimeoutOrNull(t.open) { sure() } ?: return   // (not on the screen before that: it may have to wait, for a robot)
        val o = answer.offer ?: return
        if (o.hold.isNotEmpty() || !mayShow(o)) return
        if (!isHere(o)) {
            show(o, Step.Coming)
            if (!fetch(answer, waited = true)) return
        }
        first(o)
    }

    /** It is here and on the screen, and nobody is talking: a moment for a "Not now", and in. */
    private suspend fun first(o: Offer) {
        show(o, Step.Ready)
        delay(t.face - (ground.up() - faceSince))
        val sure = sure()?.offer ?: return   // (at a wake it was asked just now)
        if (sure.sha256 == o.sha256 && sure.hold.isEmpty()) goIn(o, Back.Screen, Why.Wake)
    }

    /** "Update yourself." */
    private suspend fun asked(f: Front) {
        hide()
        f.phase.first { it in QUIET }   // Puck has said "Back in a few seconds" to the end
        showIfHere(anyway = true)
        val answer = ground.check()?.also(::took) ?: return say("Can't reach Puck for the update.")
        val o = answer.offer ?: return say("Puck is up to date.")
        if (o.hold.isNotEmpty()) return say("Not while ${o.hold}.")
        if (!isHere(o)) {
            show(o, Step.Coming)
            if (!fetch(answer, waited = false)) return say("The update didn't get through. I'll try again.")
        }
        show(o, Step.Ready)
        val why = goIn(o, Back.Screen, Why.Asked)
        if (why.isNotEmpty()) say("The update waits for $why.")
    }

    /** Puck is left alone, and one is here. */
    private suspend fun byItself() {
        val o = (sure() ?: return later()).offer ?: return
        if (o.hold.isNotEmpty()) return later()
        if (!isHere(o) || waitsFor(Why.Rest).isNotEmpty()) return
        if (place == Place.Seen) { show(o, Step.Ready); delay(t.face) }   // (lit and in front, though nobody has touched it)
        goIn(o, if (place == Place.Away) Back.Not else Back.Screen, Why.Rest)
    }

    /** Nobody needs Puck: it is fetched, and goes in as well if Puck has been left alone for long. (Now, while the watch is kept
     *  awake: with the wrist down the next look may be a quarter of an hour away.) */
    private suspend fun quietly() {
        val answer = sure() ?: return later()
        if (answer.offer?.let { isHere(it) } != false || fetch(answer, waited = false)) byItself()
    }

    /** Android puts it in, and stops this app for it. "": it was tried, and didn't go in; otherwise what it waits for. */
    private suspend fun goIn(o: Offer, back: Back, why: Why): String = alone {
        val f = front
        val job = currentCoroutineContext()
        synchronized(lock) {
            job.ensureActive()   // (stopped until here: not at all)
            val waits = waitsFor(why, inTalk = back == Back.Talk)
            if (waits.isNotEmpty()) { Log.i(TAG, "${o.version} waits for $waits"); return@alone waits }
            this.back = back
            goingIn = o
            writeAfter(o)
        }
        withContext(NonCancellable) { handOver(o, f, why) }
    } ?: "its turn"   // (its rescue is at it: UpdateJob)

    /** ...from where nothing stops it any more, but for what comes in the way of it in the last moment. Nothing here after the
     *  install is reached unless it didn't go in. */
    private suspend fun handOver(o: Offer, f: Front?, why: Why): String {
        val began = ground.up()
        val before = kept.get()
        var waits = ""
        var said = "it wasn't put in"
        try {
            Log.i(TAG, "${o.version} goes in ($why)")
            if (_face.value != null || place == Place.Seen) _face.value = Face(o.version, Step.GoingIn)
            f?.tell("going", o)
            f?.leave()
            ground.written()
            // Counted before it is tried: Android stops this app first, and may find only then that it can't put it in.
            failed(o, "the app was stopped for it, and it didn't go in")
            said = withTimeoutOrNull(t.install) {
                ground.install(apk(o), o, quick = why != Why.Rest) { ground.busy(why).ifEmpty { f?.busy(why, seen = place == Place.Seen).orEmpty() }.also { waits = it } }
            } ?: "no word from Android"
        } catch (e: Exception) {
            said = "$e"
        } finally {
            synchronized(lock) { after.delete(); goingIn = null }
        }
        kept.change {
            if (waits.isNotEmpty()) put("failed", before.optJSONObject("failed"))   // (null: none any more)
            else optJSONObject("failed")?.put("why", said.take(200))?.put("at", ground.now())
        }
        if (waits.isNotEmpty()) {
            Log.i(TAG, "${o.version} waits after all, for $waits")
            hide()
            return waits
        }
        Log.w(TAG, "${o.version} didn't go in: $said")
        say("The update didn't go in. I'll try again.")
        if (back == Back.Talk && place == Place.Seen && ground.up() - began < t.talks) f?.talk()
        return ""
    }

    // ---- when ----

    /** What it would be in the way of now ("": nothing). [inTalk]: it comes first in a conversation in which nothing was said yet. */
    private fun waitsFor(why: Why, inTalk: Boolean = false): String {
        val f = front
        val talking = f != null && f.phase.value.let { it !in QUIET && !(inTalk && it in TALKING) }
        return when {
            talking -> "a conversation"
            why == Why.Rest && ground.up() - usedAt < restNeeded() -> "a quiet moment"
            else -> ground.busy(why).ifEmpty { f?.busy(why, seen = place == Place.Seen).orEmpty() }
        }
    }
    private fun restNeeded() = if (putOffTill("no_face", t.noFace)) t.restAfterNo else t.rest
    /** (Never for longer than was ever meant, whatever the watch's clock was at the time.) */
    private fun putOffTill(key: String, most: Long) = kept.get().optLong(key).let { ground.now() in it - most until it }

    /** On the screen without being asked for: not when they have put it off, nor soon after it failed. */
    private fun mayShow(o: Offer) = mayTry(o) && !putOffTill("no_face", t.noFace)
    private fun mayTry(o: Offer): Boolean {
        if (o.code <= ground.code || putOffTill("not_before", WEEK)) return false
        val failed = kept.get().optJSONObject("failed")?.takeIf { it.optLong("code") == o.code } ?: return true
        val wait = AGAIN[(failed.optInt("times") - 1).coerceIn(AGAIN.indices)]
        return ground.now() - failed.optLong("at") !in 0 until wait
    }

    private fun putOff(noFace: Long, notBefore: Long = 0) {
        val now = ground.now()
        kept.change {
            put("no_face", maxOf(now + noFace, optLong("no_face").coerceAtMost(now + t.noFace)))
            if (notBefore in now + 1..now + WEEK) put("not_before", notBefore)
            optJSONObject("waits")?.put("since", maxOf(now, optLong("not_before").coerceAtMost(now + WEEK)))
        }
    }

    /** From time to time, for as long as there is one: fetched when nobody needs Puck, put in when Puck is left alone. (While
     *  the watch sleeps this does too: the background check comes by an alarm, and looks at once: checked.) */
    private fun keepLooking(): Unit = synchronized(lock) {
        if (off || looking?.isActive == true) return
        looking = scope.launch { while (found != null) { delay(t.look); look() } }
    }
    private fun look(): Unit = synchronized(lock) {
        val o = found?.offer ?: return
        val now = ground.up()
        if (off || doing != null || goingIn != null || now < nextLook || !mayTry(o)) return
        val idle = front?.phase?.value.let { it == null || it in QUIET } && now - usedAt >= t.look
        if (!isHere(o)) { if (idle && now >= nextFetch) begin("quietly") { quietly() } }
        else if (waitsFor(Why.Rest).isEmpty()) begin("by itself") { byItself() }
    }
    private fun later() { nextLook = ground.up() + t.again }

    /** One thing at a time: all that was under way ends first. (A tap brings the screen and then the microphone, so two of these
     *  within a moment: the second waited for the first alone, which hadn't begun, and found the file still in the hands of the
     *  one before that. "Slow to come", 2026-12-26.) Nothing takes the place of one that goes in. */
    private fun begin(what: String, work: suspend () -> Unit): Unit = synchronized(lock) {
        if (goingIn != null || off) return
        val before = notDone.toList()
        before.forEach { it.cancel() }
        val sleep = ground.awake(t.awake)
        val job = scope.launch(start = CoroutineStart.LAZY) {
            before.joinAll()
            Log.i(TAG, "the update, $what")
            work()
        }
        doing = job
        notDone += job
        job.invokeOnCompletion { sleep(); synchronized(lock) { notDone -= job; if (doing === job) { doing = null; hide() } } }
        job.start()
    }
    private fun stop() { synchronized(lock) { if (goingIn == null) doing?.cancel() } }

    // ---- the screen ----

    private var faceSince = 0L
    private fun show(o: Offer, step: Step) {
        if (_face.value?.version != o.version) faceSince = ground.up()
        _face.value = Face(o.version, step, if (step == Step.Coming) (part(o).length().toFloat() / o.size).coerceIn(0f, 1f) else 1f)
    }
    private fun hide() { _face.value = null }
    private fun say(words: String) { hide(); _words.value = words }
    private fun showIfHere(anyway: Boolean = false) {
        val o = kept.get().optJSONObject("here")?.let { Offer(it.optString("version"), it.optLong("code"), it.optLong("size"), it.optString("sha256"), "") }
        // (nor if it had to wait for something when it was last asked about: a robot runs for longer than that)
        if (o != null && isHere(o) && (if (anyway) o.code > ground.code else mayShow(o) && found?.offer?.hold.isNullOrEmpty())) show(o, Step.Ready) else hide()
    }

    // ---- fetching it ----

    /** What there is, by an answer that also says whether it had better wait: one of the last minute, or a new one. */
    private suspend fun sure(): Found? =
        last?.takeIf { it.alone && ground.up() - foundAt < t.sure } ?: ground.check()?.also(::took)

    private fun took(f: Found) {
        // (Asked before the tap, it can be older than what was heard since: it takes no offer away.)
        if (f.ahead && (f.offer?.code ?: 0) < (found?.offer?.code ?: 0)) return
        val now = ground.now()
        val k = kept.get()
        val waits = k.optJSONObject("waits")   // (which one, and since when: rescue)
        val another = waits?.optLong("code") != f.offer?.code
        val told = !f.ahead && k.optJSONObject("in")?.optBoolean("told") == false
        if (now - k.optLong("asked") !in 0 until ASKED_EVERY || k.optLong("by") != ground.code || another || told) kept.change {
            put("asked", now).put("by", ground.code)
            if (told) optJSONObject("in")?.put("told", true)
            if (f.offer == null) remove("waits")
            else if (another || f.offer.hold.isNotEmpty()) put("waits", JSONObject().put("code", f.offer.code).put("since", now))
        }
        foundAt = ground.up()
        last = f
        found = f.takeIf { it.offer != null }
        if (f.offer != null) keepLooking()
    }

    private fun isHere(o: Offer) = apk(o).length() == o.size
    private fun part(o: Offer) = File(ground.dir, "${o.sha256}.part")

    /** All of it here, and what it should be. [waited]: somebody is waiting for it, but not for long. */
    private suspend fun fetch(f: Found, waited: Boolean): Boolean {
        val o = f.offer ?: return false
        try {
            return alone {
                ground.dir.listFiles()?.forEach { if (it.name.length > 64 && !it.name.startsWith(o.sha256)) it.delete() }   // (another one's)
                val part = part(o)
                if (part.length() > o.size) part.delete()
                if (part.length() < o.size) download(f.http, o, part, waited)
                val wrong = if (sha256(part) != o.sha256) "what came isn't what was offered" else ground.wrong(part, o)
                if (wrong.isNotEmpty() || !part.renameTo(apk(o))) {
                    part.delete()
                    failed(o, wrong.ifEmpty { "it couldn't be kept" })
                    Log.w(TAG, "${o.version} doesn't go in: $wrong")
                    return@alone false
                }
                kept.change { put("here", JSONObject().put("version", o.version).put("code", o.code).put("size", o.size).put("sha256", o.sha256)) }
                Log.i(TAG, "${o.version} is here")
                brokeOff = 0
                true
            } ?: false
        } catch (e: IOException) {
            currentCoroutineContext().ensureActive()   // (stopped: that is no failure of its)
            Log.i(TAG, "${o.version} didn't get through ($e)")
            if (e !is TooSlow) nextFetch = ground.up() + (t.sure shl brokeOff.coerceAtMost(5)).also { brokeOff++ }
            return false
        }
    }

    private class TooSlow : IOException("it would take too long now")

    private suspend fun download(http: OkHttpClient, o: Offer, to: File, waited: Boolean) = coroutineScope {
        val have = to.length()
        val call = http.newBuilder().readTimeout(if (waited) t.slow else t.stall, TimeUnit.MILLISECONDS).pingInterval(0, TimeUnit.MILLISECONDS).build()
            .newCall(Request.Builder().url(o.url).apply { if (have > 0) header("Range", "bytes=$have-") }.build())
        val stopped = launch { try { awaitCancellation() } finally { call.cancel() } }
        try {
            withContext(Dispatchers.IO) {
                call.execute().use { answer ->
                    val from = when (answer.code) { 200 -> 0L; 206 -> have; else -> { if (answer.code == 416) to.delete(); throw IOException("the server says ${answer.code}") } }
                    val comes = answer.body!!.contentLength()   // (a network's sign-in page answers for everybody, too)
                    if (comes >= 0 && comes != o.size - from) throw IOException("the server has $comes bytes of it from $from on, not ${o.size - from}")
                    RandomAccessFile(to, "rw").use { file ->
                        file.setLength(from)
                        file.seek(from)
                        val source = answer.body!!.source()
                        val piece = ByteArray(32 * 1024)
                        val began = ground.up()
                        var done = from
                        while (true) {
                            val n = source.read(piece)
                            ensureActive()
                            if (n < 0) break
                            done += n
                            if (done > o.size) { to.delete(); throw IOException("more than was offered") }
                            file.write(piece, 0, n)
                            _face.value?.let { if (it.step == Step.Coming && it.version == o.version) _face.compareAndSet(it, it.copy(share = done.toFloat() / o.size)) }
                            val took = ground.up() - began
                            if (waited && took >= t.slow && took * (o.size - done) / (done - from) > t.patience) throw TooSlow()
                        }
                        file.fd.sync()
                        if (done < o.size) throw IOException("it broke off after $done of ${o.size}")
                    }
                }
            }
        } finally {
            stopped.cancel()
        }
    }

    /** With nobody else at it: the app and its rescue (UpdateJob) are two processes. Null: somebody is. */
    private suspend fun <T> alone(work: suspend () -> T): T? = RandomAccessFile(File(ground.dir, "lock"), "rw").use { f ->
        val held = try { f.channel.tryLock() } catch (e: OverlappingFileLockException) { null }
        if (held == null) null else try { work() } finally { held.release() }
    }

    // ---- over the restart ----

    private fun writeAfter(o: Offer) {
        whole(after, JSONObject().put("from", ground.version).put("to", o.code).put("back", back.name).put("at", ground.now()).toString())
    }
    /** ...no further than that, whatever they had wanted before. False: none goes in. */
    private fun atMost(b: Back): Boolean {
        val o = goingIn ?: return false
        if (b < back) { back = b; writeAfter(o) }
        return true
    }
    /** Puck was opened, or talked to, while one goes in: then it comes back for that. False: none does. */
    private fun comesBack(b: Back): Boolean {
        val o = goingIn ?: return false
        if (b > back) { back = b; writeAfter(o) }
        _face.value = Face(o.version, Step.GoingIn)
        return true
    }

    /** The app was replaced: how Puck is to come back ([Back.Not] too when it took so long that nobody waits any more, and before
     *  that, not with the microphone on). */
    fun cameBack(): Back {
        val a = runCatching { JSONObject(after.readText()) }.getOrDefault(JSONObject())
        after.delete()
        val took = ground.now() - a.optLong("at")
        ground.dir.listFiles()?.forEach { if (it.name.length > 64) it.delete() }   // (done with)
        kept.change { listOf("here", "failed", "no_face", "not_before", "waits").forEach(::remove) }
        if (a.optLong("to") != ground.code || took < 0) return Back.Not   // (put in from a computer)
        Log.i(TAG, "${ground.version} is in, $took ms after ${a.optString("from")} let go")
        kept.change { put("in", JSONObject().put("from", a.optString("from")).put("took_ms", took).put("told", false).put("shown", false)) }
        val how = Back.entries.firstOrNull { it.name == a.optString("back") } ?: Back.Not
        return if (took >= BACK_MS) Back.Not else if (how == Back.Talk && took >= t.talks) Back.Screen else how
    }

    /** "Updated to 1.12.1", once, when they next look. */
    private fun tellThem() {
        if (kept.get().optJSONObject("in")?.optBoolean("shown", true) != false) return
        kept.change { optJSONObject("in")?.put("shown", true) }
        _words.value = "Updated to ${ground.version}"
    }

    private fun failed(o: Offer, why: String) {
        kept.change {
            val times = optJSONObject("failed")?.takeIf { it.optLong("code") == o.code }?.optInt("times") ?: 0
            put("failed", JSONObject().put("code", o.code).put("times", times + 1).put("at", ground.now()).put("why", why.take(200)))
        }
    }

    /** What this app says of itself in every check. */
    fun application(): JSONObject {
        val k = kept.get()
        val updates = ground.about()
        k.optJSONObject("here")?.let { if (it.optLong("code") > ground.code) updates.put("has", it.optLong("code")) }
        if (goingIn == null) k.optJSONObject("failed")?.let { updates.put("trouble", it.optString("why")) }
        if (putOffTill("not_before", WEEK)) updates.put("not_before", k.optLong("not_before") / 1000)
        k.optJSONObject("in")?.let { if (!it.optBoolean("told")) updates.put("from", it.optString("from")).put("took_ms", it.optLong("took_ms")) }
        return JSONObject().put("version", ground.version).put("name", "puck-watch").put("code", ground.code).put("updates", updates)
    }

    /**
     * From a process of its own (UpdateJob), every few hours: is the app well? It asks at least every half hour. If it hasn't for
     * long, or not once since it was updated (the one before it did, until Android stopped it), it may not start any more, and
     * then nothing in it could ever put in the version that mends it. So that is done here; and if it does ask, and yet the same one has waited for days. True: it is well.
     */
    suspend fun rescue(): Boolean {
        if (well()) return true
        val sleep = ground.awake(t.awake)
        try {
            val answer = ground.check() ?: return false
            val o = answer.offer ?: return false
            if (o.hold.isNotEmpty() || !mayTry(o) || !isHere(o) && !fetch(answer, waited = false)) return false
            // (The app may have asked meanwhile, if both of them had waited for a network. And it may be in use, in the dark too:
            // somebody dictates.)
            if (well()) return true
            if (!ground.idle()) return false
            Log.w(TAG, "the app hasn't asked for long, or nothing goes in there: ${o.version} is put in from here")
            goIn(o, Back.Not, Why.Rest)
            return false
        } finally {
            sleep()
        }
    }
    private fun well(): Boolean {
        val k = kept.again()
        val now = ground.now()
        return k.optLong("by") == ground.code && now - k.optLong("asked") in 0 until t.silent && k.optJSONObject("waits").let { it == null || now - it.optLong("since") in -WEEK until t.stuck }
    }

    /** What is remembered over a restart, in a file of two processes: the app and its rescue. A change is made to what the file
     *  says then (one that had taken a download's time wiped out what the other had written meanwhile). */
    private class Kept(private val file: File) {
        private var known: JSONObject? = null
        @Synchronized fun get(): JSONObject = known ?: (runCatching { JSONObject(file.readText()) }.getOrDefault(JSONObject())).also { known = it }
        /** As the other process may have left it. */
        @Synchronized fun again(): JSONObject { known = null; return get() }
        @Synchronized fun change(edit: JSONObject.() -> Unit) {
            val o = JSONObject(again().toString()).apply(edit)
            known = o
            whole(file, o.toString())
        }
    }

    companion object {
        private const val TAG = "PuckUpdate"
        private const val LONG_AGO = Long.MIN_VALUE / 2
        private val QUIET = setOf(Phase.Idle, Phase.Error)
        private val TALKING = setOf(Phase.Connecting, Phase.Listening)
        /** After a failure: tried again so much later, the last of these for good. */
        private val AGAIN = listOf(10 * 60_000L, 3_600_000L, 24 * 3_600_000L)
        private const val ASKED_EVERY = 10 * 60_000L    // written down no more often (the background check comes every 20 s at times)
        private const val BACK_MS = 60_000L
        private const val WEEK = 7 * 24 * 3_600_000L

        /** Written as a whole or not at all: this app may be stopped at any moment. */
        private fun whole(file: File, text: String) {
            runCatching {
                val new = File(file.path + ".new")
                new.writeText(text)
                if (!new.renameTo(file)) throw IOException("not renamed")
            }.onFailure { Log.w(TAG, "${file.name} couldn't be written down: $it") }
        }

        fun sha256(f: File): String = f.inputStream().use { from ->
            val sum = MessageDigest.getInstance("SHA-256")
            val piece = ByteArray(64 * 1024)
            while (true) { val n = from.read(piece); if (n < 0) break; sum.update(piece, 0, n) }
            sum.digest().joinToString("") { "%02x".format(it) }
        }
    }
}
