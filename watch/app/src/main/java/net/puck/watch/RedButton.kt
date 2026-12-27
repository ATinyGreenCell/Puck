package net.puck.watch

import android.content.SharedPreferences
import android.util.Log
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancelChildren
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.selects.onTimeout
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.supervisorScope
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

/**
 * The red button: the emergency stop for the machines Puck can reach (the server's machines/freeze.py). One touch, and every
 * one of them stands still. Resume and Kill are held down for a moment afterwards, on the face that comes up (RedFace.kt).
 *
 * It needs no conversation, and waits for nothing: a press goes out over every way to Puck there is, all at once -- the
 * conversation that is open, the home Wi-Fi, the way from away, the phone's link -- and again every AGAIN_MS beside those that
 * haven't answered yet, over connections of their own, until one says that Puck has it. It is one press, by its number, and
 * Puck counts it once. Not reached within ALARM_MS, the watch says so and buzzes: whoever pressed has to stop it by hand. Then
 * it goes on looking until everything stands still, whatever has become of the screen by then: a machine that wouldn't stop
 * is felt.
 *
 * What lets a machine move again is the other way round: sent once, over the way that answered last, with the ticket of what
 * they saw as the finger came down. An answer that is lost leaves nobody knowing, and the face says to keep clear.
 */
class RedButton(
    private val kept: SharedPreferences,
    /** Every way to Puck there is at this moment. */
    private val roads: () -> List<Road>,
    /** Into the conversation that is open, if there is one. */
    private val overTalk: (JSONObject) -> Unit,
    private val locked: () -> Boolean,
    /** Wi-Fi wanted, or not any more: it sleeps while the phone is near, and is the quickest way at home. */
    private val wifi: (Boolean) -> Unit,
    /** Felt on the wrist; for Trouble with what it is, to be read where Puck isn't on the screen. */
    private val felt: (what: Felt, words: String) -> Unit,
    /** The watch kept awake, so long at the most, until what is given back is called. */
    private val awake: (Long) -> (() -> Unit) = { {} },
    /** The button has come, or gone (the tile shows it too). */
    private val changed: () -> Unit = {},
    private val now: () -> Long = { android.os.SystemClock.elapsedRealtime() },
) {
    /** One way to Puck. [ask]: asks it, and gives its answer if that is Puck's; [again]: beside one that hasn't answered, so
     *  over a connection of its own (the one that was kept may be gone without a word). */
    class Road(val name: String, val ask: suspend (asked: JSONObject, again: Boolean) -> JSONObject)

    enum class Felt { Pressed, Stands, Trouble }

    /** How far the last press on this watch is. */
    enum class Press { None, Telling, Unreached, Never }

    /** A machine, as Puck has it. [stands]: it stands still, says the machine itself. [goesOn], [ends]: Resume and Kill are for
     *  it. [withAll]: a Resume for all of them is for this one too; not so for a print that was paused on purpose before they
     *  were frozen, nor for one that somebody was sent to, to stop it by hand: that goes on only when it is chosen. [idle]:
     *  nothing runs on it; or it doesn't answer ([quiet]), and nothing ran when Puck last heard from it. [refuses]: it won't
     *  yet, and Puck goes on asking it. */
    data class Machine(val id: String, val called: String, val words: String, val job: String, val idle: Boolean, val quiet: Boolean,
                       val trouble: Boolean, val stands: Boolean, val goesOn: Boolean, val ends: Boolean, val withAll: Boolean,
                       val refuses: Boolean = false) {
        val choosable get() = goesOn || ends
        /** Behind its name: how it is, and what it is at, where there is room for some letters of that (31 in all, on this
         *  watch: "pausing at 41%: ends its move ·…" was all there was of it). */
        val says get() = if (job.isEmpty() || trouble || idle || words.length > 22) words else "$words \u00b7 $job"
    }

    /** What is held down on the face, and whom each is for, as it is written on it (nobody: "", and there is none). [goes],
     *  [ends]: the same by their ids, for the order. That names them always: "Resume, Jacques" held down for everything had
     *  Puck let go of a printer that it couldn't reach yet, which then printed on (a review, 2026-12-26). */
    data class Buttons(val resume: String = "", val kill: String = "", val done: Boolean = false, val goes: List<String> = emptyList(),
                       val ends: List<String> = emptyList()) {
        val any get() = resume.isNotEmpty() || kill.isNotEmpty() || done
    }

    /** How it stands. [n] counts its news; [id] is of one freeze. [own]: this watch may let them go on. */
    data class Told(val n: Int, val id: String, val on: Boolean, val shown: Boolean, val none: Boolean, val title: String, val by: String,
                    val trouble: Boolean, val going: Boolean, val own: Boolean, val ticket: String, val beforeKill: String, val hands: String,
                    val goesOn: Boolean, val ends: Boolean, val machines: List<Machine>) {
        /** With the face put away, how it stands, in a line: which one is frozen, if it is one and stands; else Puck's own
         *  headline ("Not all frozen"). A print that was only paused when somebody asked for that is told of too: here is
         *  where it can be let go on. */
        val line: String get() {
            val partly = title == "Partly frozen"   // (one has been let go on, and runs)
            val stands = if (partly) "frozen" else title.lowercase().takeIf { it == "frozen" || it == "paused" } ?: return title
            val one = machines.filter { if (partly) it.stands && !it.idle else if (on) !it.idle else it.goesOn }.singleOrNull()?.called
            return if (one != null) "$one is $stands" else if (partly) title else "Machines are $stands"
        }

        /** Whom Resume and Kill are for: all that they can be for; or the one that was tapped ([chosen]). That one stays the
         *  one, with nothing left to do about it too, until they tap again: a finger that comes down once more on Kill mustn't
         *  end the other machine's job, nor one on Resume start the other's arm. */
        fun buttons(chosen: String): Buttons {
            if (!own) return Buttons()
            val all = machines.count { it.choosable }   // (that anything can be done with)
            fun whom(its: List<Machine>) = when (its.size) { 0 -> ""; 1 -> its[0].called; all -> "all"; else -> "${its.size} of $all" }
            val its = machines.filter { chosen.isEmpty() || it.id == chosen }
            val go = its.filter { if (chosen.isEmpty()) it.withAll else it.goesOn }
            val end = its.filter { it.ends }
            return Buttons(whom(go), whom(end), done = on && !goesOn && (!going || trouble), goes = go.map { it.id }, ends = end.map { it.id })
        }

        /** What they have to know about their hands: an arm that moves by itself now, or would after a Kill for these. */
        fun warning(ends: List<String>) = hands.ifEmpty {
            beforeKill.takeIf { machines.any { m -> m.id in ends && it.contains(m.called, ignoreCase = true) } }.orEmpty()
        }
        /** Nothing more to come and nothing to do about it. */
        val over get() = !on && !going && !trouble && !goesOn

        /** The same, each machine in the row it had in [old], of the same freeze: none moves away from under a finger. */
        fun inPlaceOf(old: Told): Told {
            val rows = old.machines.withIndex().associate { (i, m) -> m.id to i }
            return copy(machines = machines.sortedBy { rows[it.id] ?: rows.size })
        }
    }

    /** All of it, for the screen. [words]: what they have to know before anything else; [note]: what came of the last order;
     *  [rests]: that was a moment ago, and nothing is taken yet for another; [asOf]: when it was so (by the clock on the
     *  wall); [old]: nobody knows how it has been since, for a while. */
    data class State(val open: Boolean = false, val press: Press = Press.None, val told: Told? = null, val words: String = "",
                     val note: String = "", val ordering: String = "", val rests: Boolean = false, val asOf: Long = 0L, val old: Boolean = false) {
        /** Something is still to come: the screen stays on for it. */
        val busy get() = open && (press == Press.Telling || press == Press.Unreached || ordering.isNotEmpty() || told?.let { it.on && it.going } == true)
        /** With the face put away, there is something to say of it all the same: in a line, which brings the face back. */
        val away get() = !open && (press == Press.Unreached || told?.let { it.shown && (it.on || it.goesOn || it.trouble) } == true)
        /** Not as it should be: the line is red for it. */
        val bad get() = press == Press.Unreached || words == STALE || told?.trouble == true

        /** That line. [at]: when it was so, as a clock shows it: nothing is said to be frozen that nobody has looked at since. */
        fun line(at: String) = when {
            press == Press.Unreached -> NOT_YET
            words == STALE -> SILENT
            old -> "${told?.title} at $at"
            else -> told?.line.orEmpty()
        }

        /** How closely it is looked at. [front]: Puck is what they see. With the face put away, or nothing frozen and machines
         *  there that can be ([has]), every few seconds: somebody may freeze them from the dashboard, or let them go on. While
         *  they are [talking], the conversation says so by itself (heard). */
        fun watched(front: Boolean, dimmed: Boolean, talking: Boolean, has: Boolean) = when {
            !front || dimmed && !busy -> Watch.Off
            open -> Watch.Face
            away || has && !talking -> Watch.Line
            else -> Watch.Off
        }
    }

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state
    /** Puck has said that there is a machine it can stop. Without one there is no red button. */
    private val _has = MutableStateFlow(kept.getBoolean(HAS, false))
    val has: StateFlow<Boolean> = _has

    private var pressing: Job? = null
    private var number = ""
    @Volatile private var pressedAt = Long.MIN_VALUE / 2
    private val oncemore = Channel<Unit>(Channel.CONFLATED)
    @Volatile private var good = ""            // the way that answered last
    @Volatile private var takenAt = Long.MIN_VALUE / 2   // when what is shown was asked for
    @Volatile private var putAwayId: String? = null
    private val noted = AtomicInteger()       // counts the notes: each goes by itself, and none before its time

    /** Pressed a moment ago: a finger beside it now, in a hurry, isn't there to put the face away. */
    val fresh get() = now() - pressedAt < FRESH_MS

    // ---- the press ----

    /** Freeze, everything. A second one while the first is on its way is that one, sent once more now; and if Puck couldn't
     *  be reached so far, that is said and felt again at once: whoever presses again hasn't seen it, or hopes it has worked.
     *  [made]: the number of one that was made on a timer's alert, and felt there ([ahead]): this is that one. */
    @Synchronized fun press(made: String = "") {
        val under = pressing?.isActive == true
        val lost = _state.value.takeIf { under && it.press == Press.Unreached }
        if (lost != null || made.isEmpty()) felt(if (lost == null) Felt.Pressed else Felt.Trouble, lost?.words.orEmpty())
        if (!under) number = made.ifEmpty { ServerCheck.randomHex(8) }
        putAwayId = null
        pressedAt = now()
        _state.update {
            it.copy(open = true, press = if (under) it.press else Press.Telling, words = if (under) it.words else "", note = "",
                told = it.told.takeIf { now() - takenAt < OLD_MS })
        }
        overTalk(JSONObject().put("type", "freeze").put("press", number))
        if (under) { oncemore.trySend(Unit); return }
        while (oncemore.tryReceive().isSuccess) Unit
        val asked = JSONObject().put("do", "freeze").put("press", number)
        pressing = WORK.launch {
            val letSleep = runCatching { awake(triesMs + 10_000L) }.getOrDefault {}
            try {
                wifi(true)
                tell(asked)?.let { (said, at) -> took(said, at, pressed = true) }
            } catch (e: CancellationException) { throw e } catch (e: Exception) {
                Log.e(TAG, "the red button", e)
                never("")
            } finally {
                follow()
                runCatching { letSleep() }
            }
        }
    }

    /** The same press, from a screen that goes with it: a timer's alert (Timers.kt). Puck's own screen takes a moment to come
     *  up, seconds on a watch that was asleep, and the stop doesn't wait for it. Sent, and no more than that: that screen takes
     *  it on, and says what becomes of it ([press]: by the number that this gives back). [before]: one that was felt already, and
     *  cut off ([cutOff]). */
    fun ahead(before: String = ""): String {
        if (before.isEmpty()) felt(Felt.Pressed, "")
        val made = before.ifEmpty { ServerCheck.randomHex(8) }
        WORK.launch {
            val letSleep = runCatching { awake(triesMs + 10_000L) }.getOrDefault {}
            try {
                wifi(true)
                tell(JSONObject().put("do", "freeze").put("press", made), alone = true)
            } finally {
                wifi(false)
                runCatching { letSleep() }
            }
        }
        return made
    }

    /** Puck's answer to a press, and when that was asked for; null: never reached, and they have been told. [alone]: with no
     *  screen of its own ([ahead]), so nothing is said. */
    @OptIn(ExperimentalCoroutinesApi::class)
    private suspend fun tell(asked: JSONObject, alone: Boolean = false): Pair<JSONObject, Long>? {
        val began = now()
        val answer = CompletableDeferred<Pair<JSONObject, Long>>()
        val under = ConcurrentHashMap<String, AtomicInteger>()   // on each way, how many haven't answered yet
        val tried = ConcurrentHashMap.newKeySet<String>()
        val no = AtomicReference("")
        val number = asked.getString("press")
        val written = WORK.launch { if (!isKept(number)) kept.edit().putString(ON_ITS_WAY, "$number ${System.currentTimeMillis()}").commit() }   // (cutOff)
        supervisorScope {
            while (!answer.isCompleted && now() - began < triesMs) {
                for (road in runCatching { roads() }.getOrDefault(emptyList())) {
                    val goes = under.getOrPut(road.name) { AtomicInteger() }
                    if (goes.get() >= MOST_GOES) continue
                    goes.incrementAndGet()
                    launch {
                        val at = now()
                        try {
                            val said = road.ask(JSONObject(asked.toString()).put("locked", isLocked()), !tried.add(road.name))
                            if (answer.complete(said to at)) { good = road.name; Log.i(TAG, "Puck has the stop: ${road.name}, ${now() - began} ms") }
                        } catch (e: Exception) {
                            currentCoroutineContext().ensureActive()
                            if (e is ServerCheck.Refused) no.set(e.words)
                            Log.i(TAG, "the stop, ${road.name}: $e")
                        } finally { goes.decrementAndGet() }
                    }
                }
                val telling = !alone && _state.value.press == Press.Telling
                val wait = if (telling) (ALARM_MS - (now() - began)).coerceIn(1, AGAIN_MS) else AGAIN_MS
                select { answer.onAwait {}; oncemore.onReceive {}; onTimeout(wait) {} }
                if (!answer.isCompleted && telling && now() - began >= ALARM_MS) {
                    val words = if (no.get().isEmpty()) CANT_REACH else "${no.get()} $BY_HAND"
                    _state.update { it.copy(press = Press.Unreached, words = words) }
                    felt(Felt.Trouble, words)
                }
            }
            currentCoroutineContext().cancelChildren()
        }
        WORK.launch { written.join(); if (isKept(number)) kept.edit().remove(ON_ITS_WAY).apply() }
        if (answer.isCompleted) return answer.getCompleted()
        if (!alone) never(no.get())
        return null
    }

    private fun never(why: String) {
        Log.w(TAG, "Puck never got the stop ($why)")
        val words = if (why.isEmpty()) NEVER else "$why $BY_HAND"
        _state.update { it.copy(open = true, press = Press.Never, words = words) }
        felt(Felt.Trouble, words)
    }

    private fun isLocked() = runCatching { locked() }.getOrDefault(true)
    private fun isKept(press: String) = kept.getString(ON_ITS_WAY, "").orEmpty().startsWith("$press ")

    // ---- how it stands ----

    /** What the open conversation says of it: somebody has frozen something, or something has come of it. The face comes up for
     *  a freeze that is news here, and looks for itself. */
    fun heard(msg: JSONObject) {
        if (msg.has("none")) has(!msg.optBoolean("none"))
        val id = msg.optString("id")
        if (msg.optBoolean("on") && id.isNotEmpty() && id != putAwayId) {
            // (A press that is still on its way has its own words up. But a word from Puck has just come: it can be reached.)
            if (_state.value.press.let { it == Press.Telling || it == Press.Unreached }) oncemore.trySend(Unit)
            else if (!_state.value.open) _state.update { it.copy(open = true, press = Press.None, words = "", note = "") }
        } else if (_state.value.let { !it.open && it.told?.shown == true }) once()   // (open, it looks by itself)
    }

    /** Puck has come to the front: is anything frozen, and is there anything to freeze? Over what is up already; and the
     *  connection it makes is there for a press. */
    fun glance() { if (now() - glancedAt >= GLANCE_MS) { glancedAt = now(); once() } }
    @Volatile private var glancedAt = Long.MIN_VALUE / 2

    private fun once() {
        WORK.launch {
            val began = now()
            try { took(ask(JSONObject().put("do", "look")), began) } catch (e: Exception) {
                currentCoroutineContext().ensureActive()
                Log.i(TAG, "no look at what is frozen: $e")
            }
        }
    }

    /** How closely it is looked at: not at all, every few seconds (LINE_MS), or as the face shows it, second by second. */
    enum class Watch { Off, Line, Face }

    private var watch = Watch.Off
    private var followUntil = Long.MIN_VALUE / 2
    private var looking: Job? = null
    private val hurry = Channel<Unit>(Channel.CONFLATED)

    fun watch(how: Watch) {
        synchronized(this) { if (how == watch) return; watch = how }
        // The wrist comes up again: how they stood when it went down is no reason to let them go on, nor is its ticket good.
        if (how != Watch.Off && now() - takenAt >= OLD_MS + between(how)) _state.update { it.copy(old = it.told != null) }
        lookOn()
    }

    /** ...and so are the looks apart, then. */
    private fun between(how: Watch) = if (how == Watch.Face) 0L else LINE_MS

    /** While an answer is waited for, however long that hangs: what is shown gets old, and says since when; and then it is
     *  said that Puck isn't answering. */
    private suspend fun ages(how: Watch, busy: Boolean) {
        delay((takenAt + between(how) + OLD_MS - now()).coerceAtLeast(0))
        _state.update { it.copy(old = it.told != null) }
        delay((takenAt + between(how) + STALE_MS - now()).coerceAtLeast(0))
        gone(busy)
    }

    /** Puck isn't answering any more, or hasn't yet, with the face up for something that was said in a conversation. With a
     *  machine still on its way to standing ([busy]) that is felt, and the face is back. */
    private fun gone(busy: Boolean) {
        if (_state.value.let { it.press != Press.None || it.words == STALE || it.told?.shown != true && !it.open }) return
        _state.update { if (it.press == Press.None) it.copy(words = STALE, old = true, open = it.open || busy) else it }
        if (busy) felt(Felt.Trouble, STALE)
    }

    /** After a press: until nothing more is to come of it, with no screen for it too. (Not only until the first of them is in
     *  trouble: what became of the others was never felt.) */
    private fun follow() { synchronized(this) { followUntil = now() + FOLLOW_MS }; lookOn() }

    private fun wanted(): Watch = synchronized(this) {
        if (now() < followUntil && _state.value.told?.let { it.on && it.going } == true) Watch.Face else watch
    }

    /** The looks go on, or begin, as is wanted; and Wi-Fi is held for a press or an order on its way, and while they are close. */
    private fun lookOn() {
        val how = wanted()
        synchronized(this) {
            if (how != Watch.Off && looking?.isActive != true) looking = WORK.launch { looks() } else hurry.trySend(Unit)
            wifi(pressing?.isActive == true && !_state.value.let { it.press == Press.None || it.press == Press.Never }
                || _state.value.ordering.isNotEmpty() || how == Watch.Face && _state.value.told?.shown != false)
        }
    }

    private suspend fun looks() {
        var missed = 0
        var overAt = 0L
        var letSleep: (() -> Unit)? = null
        hurry.tryReceive()   // (one that was for the looks before these)
        var how = wanted()
        val self = currentCoroutineContext()[Job]
        try {
            val glanced = glancedAt + LINE_MS - now()
            if (how == Watch.Line && glanced > 0) { withTimeoutOrNull(glanced) { hurry.receive() }; how = wanted() }   // (that was a look)
            while (how != Watch.Off) {
                val face = how == Watch.Face
                val busy = face && _state.value.told?.let { it.on && it.going } == true
                if (busy && letSleep == null) letSleep = runCatching { awake(FOLLOW_MS) }.getOrNull()
                if (!busy) { letSleep?.invoke(); letSleep = null }
                if (_state.value.press.let { it == Press.Telling || it == Press.Unreached }) { delay(100); how = wanted(); continue }   // (its answer says how things stand)
                val told = _state.value.told
                val began = now()
                coroutineScope {
                    val ages = launch { ages(how, busy) }
                    try {
                        took(ask(JSONObject().put("do", "look").apply { if (face && told?.shown == true) put("seen", told.n) }), began)
                        missed = 0
                    } catch (e: Exception) {
                        currentCoroutineContext().ensureActive()
                        if (++missed >= 2) gone(busy)
                    }
                    ages.cancel()
                }
                val at = _state.value
                if (face && at.press == Press.None && missed == 0) {
                    if (at.told?.shown != true && at.words.isEmpty()) _state.update { it.copy(open = false) }
                    overAt = if (at.told?.over != true) 0L else if (overAt == 0L) now() else overAt
                    if (overAt > 0 && now() - overAt >= OVER_MS && at.open) putAway()
                }
                val next = if (missed > 0 && face) MISSED_MS else if (face && at.told?.shown == true) BETWEEN_MS else LINE_MS
                withTimeoutOrNull(next) { hurry.receive() }
                how = wanted()
            }
        } finally {
            letSleep?.invoke()
            synchronized(this) { if (looking === self) looking = null }
        }
        lookOn()   // (Wi-Fi let go; and if the screen has come back meanwhile, on)
    }

    /** Asked over the way that answered last; over the others too if that takes long, or fails. */
    private suspend fun ask(asked: JSONObject): JSONObject {
        val all = roads().sortedByDescending { it.name == good }
        if (all.isEmpty()) throw IOException("no way to Puck")
        asked.put("locked", isLocked())
        return firstOf(HEAD_START_MS, *all.map { road -> suspend { road.ask(asked, false).also { good = road.name } } }.toTypedArray())
    }

    /** Puck's answer to what was asked at [began]. One that was asked for before the one on the screen, and says less, is old. */
    @Synchronized private fun took(o: JSONObject, began: Long, pressed: Boolean = false) {
        val old = _state.value.told
        val new = parse(o).let { if (old?.id == it.id) it.inPlaceOf(old) else it }
        if (old != null && began < takenAt && new.n < old.n && !pressed) return
        takenAt = began
        has(!new.none)
        val sameFreeze = old != null && old.id == new.id
        // A machine that they have to see to themselves, and that wasn't one before (or that Puck was still asking): the face
        // is back for it.
        val worse = new.machines.filter { m -> m.trouble && !(sameFreeze && old!!.machines.any { it.id == m.id && it.trouble && (m.refuses || !it.refuses) }) }
        _state.update {
            it.copy(told = new, press = if (pressed) Press.None else it.press, asOf = System.currentTimeMillis(), old = false,
                words = if (pressed && new.none) NONE_HERE else if (pressed || it.press == Press.None && it.words != NONE_HERE) "" else it.words,
                open = it.open || new.shown && (new.on && new.id != putAwayId || worse.isNotEmpty()))
        }
        if (new.shown != (old?.shown == true)) lookOn()   // (nothing left to look at closely, or something: Wi-Fi)
        if (pressed && new.none) felt(Felt.Trouble, NONE_HERE)
        else if (worse.isNotEmpty()) {   // (all that are in trouble, the news first: this takes the place of what was said last)
            felt(Felt.Trouble, (worse + new.machines.filter { it.trouble && it !in worse }).joinToString(". ") { "${it.called}: ${it.words}" })
        } else if (new.on && !new.going && !new.trouble && new.machines.all { it.idle || it.stands }
            && (pressed && new.machines.isNotEmpty() || sameFreeze && old!!.let { it.going || it.trouble })) felt(Felt.Stands, "")
    }

    private fun has(it: Boolean) {
        if (it == _has.value) return
        _has.value = it
        kept.edit().putBoolean(HAS, it).apply()
        changed()
    }

    /** The face put away: a line says that it is so, and brings it back. A stop still on its way goes on, and what is wrong
     *  is still so ([State.words]: for the line, and for the next press). */
    fun putAway() {
        putAwayId = _state.value.told?.id
        _state.update {
            it.copy(open = false, words = if (it.press == Press.Unreached || it.words == STALE) it.words else "", note = "",
                press = if (it.press == Press.Never) Press.None else it.press)
        }
    }

    fun bringBack() {
        putAwayId = null
        _state.update { it.copy(open = true) }
    }

    // ---- what lets them go on, or ends it ----

    /** "resume" or "kill", for [only] these ([Buttons]), or "release", with the [ticket] of what they saw as the finger
     *  came down: if anybody has frozen something since, Puck does nothing. Sent once. Whatever comes of it that isn't what
     *  they wanted is on the face, which is back for it: they may have their hands in there by then. */
    fun order(what: String, only: List<String>, ticket: String) {
        val told = synchronized(this) {
            if (_state.value.let { it.ordering.isNotEmpty() || it.rests }) return
            _state.update { it.copy(ordering = what, note = "") }
            _state.value.told
        }
        WORK.launch {
            val began = now()
            var note = ""
            val letSleep = runCatching { awake(AWAY_MS + 4_000L) }.getOrDefault {}   // (the wrist goes down again right after)
            lookOn()
            try {
                val all = roads()
                val road = all.firstOrNull { it.name == good } ?: all.firstOrNull() ?: throw NoRoad()
                took(road.ask(JSONObject().put("do", what).put("machines", JSONArray(only)).put("ticket", ticket).put("locked", isLocked()), false), began)
                // (what is up by now may be the next press already, and what became of that)
                if (what == "release" && _state.value.let { it.press == Press.None && it.told?.id == told?.id && it.told?.on != true }) putAway()
            } catch (e: ServerCheck.Refused) {
                note = e.words
            } catch (e: NoRoad) {
                note = NOT_SENT
            } catch (e: Exception) {
                Log.w(TAG, "$what: no answer ($e)")
                note = if (what == "resume") MAY_START else if (what == "release") NOT_SURE
                    else if (told?.warning(only).isNullOrEmpty()) LOOK_THERE else MAY_MOVE
                currentCoroutineContext().ensureActive()
            } finally {
                _state.update { it.copy(ordering = "", note = note, rests = true, open = it.open || note.isNotEmpty()) }
                lookOn()
                runCatching { letSleep() }
            }
            val mine = if (note.isEmpty()) 0 else noted.incrementAndGet()
            if (note.isNotEmpty()) felt(Felt.Trouble, note)
            delay(RESTS_MS)
            _state.update { it.copy(rests = false) }
            if (note.isEmpty()) return@launch
            delay(NOTE_MS - RESTS_MS)
            _state.update { if (noted.get() == mine) it.copy(note = "") else it }   // (not the next one, in the same words)
        }
    }
    private class NoRoad : IOException("no way to Puck")

    internal var triesMs = TRIES_MS   // (less in a test)

    companion object {
        private const val TAG = "PuckRed"
        private const val HAS = "red_button"
        /** Whether this watch has a red button (the tile asks, with no screen of Puck's up). */
        fun has(prefs: SharedPreferences) = prefs.getBoolean(HAS, false)

        private const val ON_ITS_WAY = "red_press"
        /** A press that Puck hadn't answered when the app was stopped, less than a minute ago: its number ("": none). An update of
         *  the app may go in in that very moment, or it crashes; the app that comes back takes it on (PuckService). [before]: when
         *  this one began, by the clock on the wall; what was pressed since is under way in it. */
        fun cutOff(prefs: SharedPreferences, before: Long, now: Long = System.currentTimeMillis()): String {
            val (press, at) = prefs.getString(ON_ITS_WAY, "").orEmpty().split(' ').takeIf { it.size == 2 } ?: return ""
            return if (at.toLongOrNull().let { it != null && it <= before && now - it in 0 until TRIES_MS }) press else ""
        }

        /** What a press sets off goes on when the screen it was made on is gone: pressed, and the crown right behind it. */
        private val WORK = CoroutineScope(SupervisorJob() + Dispatchers.IO)

        const val AGAIN_MS = 600L          // no answer yet: another go beside it
        /** ...and so many at once on each way at the most: more than there can be in the time one is given (AWAY_MS). With
         *  four, a press after four that hung waited for one of them to be given up. */
        const val MOST_GOES = 12
        const val ALARM_MS = 2_000L        // no answer at all: they have to stop it by hand
        const val TRIES_MS = 60_000L
        const val FOLLOW_MS = 5 * 60_000L  // a printer that is probing its bed goes on to the end of that
        const val HOME_MS = 3_000L         // an answer takes this long at the most, at home...
        const val AWAY_MS = 6_000L         // ...and from away, over a phone's link
        const val HOLD_MS = 700L           // Resume and Kill are held down this long
        /** After an order nothing is taken for this long: held down once more, unsure whether it worked, it would be for
         *  whatever is left, a print that was paused on purpose. The red button always works. */
        const val RESTS_MS = 1_500L
        /** Nor on a button that has only just come up, or is for others than a moment ago: that finger was on its way to
         *  what was there before. */
        const val NEW_MS = 800L
        private const val FRESH_MS = 1_500L
        const val OLD_MS = 5_000L          // no answer for this long: what is shown is how it was at such a time...
        const val STALE_MS = 8_000L        // ...and Puck isn't answering
        private const val HEAD_START_MS = 1_800L   // a look waits up to a second for news (red_button.py, NEWS_S)
        private const val BETWEEN_MS = 60L
        private const val MISSED_MS = 700L
        private const val LINE_MS = 5_000L
        private const val GLANCE_MS = 5_000L
        private const val OVER_MS = 4_000L
        private const val NOTE_MS = 6_000L

        const val BY_HAND = "Stop them by hand!"
        const val CANT_REACH = "I can't reach Puck! $BY_HAND"
        const val NEVER = "Puck never got that stop. $BY_HAND"
        const val NONE_HERE = "None of your machines can be stopped from here. Use their own switches."
        const val STALE = "Puck isn't answering. This is how it was: look at the machines."
        const val UNKNOWN = "Puck isn't answering. Look at the machines!"   // ...and hasn't yet
        const val MAY_START = "No answer. They may start: keep clear!"
        const val MAY_MOVE = "No answer. It may move by itself: keep your hands out!"
        const val LOOK_THERE = "No answer. Look at the machines."
        const val NOT_SURE = "No answer. Try that once more."
        const val NOT_SENT = "No way to Puck: nothing was sent."
        // With the face put away, at the top of the round screen (some 22 letters there):
        const val NOT_YET = "Nothing stopped yet"
        const val SILENT = "Puck isn't answering"
        private const val LONGEST_TICKET = 1000   // server: red_button.py

        fun parse(o: JSONObject): Told {
            val can = o.optJSONObject("can") ?: JSONObject()
            val own = o.optBoolean("own")
            val its = o.optJSONArray("machines") ?: JSONArray()
            return Told(o.optInt("n"), o.optString("id"), o.optBoolean("on"), o.optBoolean("shown"), o.optBoolean("none"),
                o.optString("title").take(60), o.optString("by").take(40), o.optBoolean("trouble"), o.optBoolean("going"), own,
                o.optString("ticket").take(LONGEST_TICKET), o.optString("before_kill").take(120), o.optString("hands").take(120), own && can.optBoolean("resume"), own && can.optBoolean("kill"),
                (0 until minOf(its.length(), 20)).mapNotNull { i ->
                    val m = its.optJSONObject(i) ?: return@mapNotNull null
                    val may = m.optJSONObject("can") ?: JSONObject()
                    val how = m.optString("how")
                    Machine(m.optString("id"), m.optString("called").take(40).replaceFirstChar { it.uppercase() }, m.optString("words").take(120),
                        m.optString("name").take(60), idle = how == "nothing" || how == "quiet", quiet = how == "quiet", m.optBoolean("trouble"),
                        m.optBoolean("still"), own && may.optBoolean("resume"), own && may.optBoolean("kill"),
                        withAll = own && may.optBoolean("with_all"), refuses = how == "refusing")
                })
        }
    }
}
