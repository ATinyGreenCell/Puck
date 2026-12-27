package net.puck.watch

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.util.Log
import androidx.annotation.RequiresPermission
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import java.io.IOException
import java.util.UUID
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock
import kotlin.coroutines.resume

/**
 * Puck on the wrist: the same voice protocol the puck speaks to the server.
 *
 * Tap -> a way to the server (Way.kt: home Wi-Fi, any Wi-Fi, or the phone's connection) -> config
 * check (the voice URL and token, as the puck gets them) -> WebSocket -> "listen start" and Opus frames from the
 * microphone. The server ends the turn at a pause (or on "listen stop"), then streams its answer
 * as 24 kHz Opus, which plays here. Timers it sets arrive as tool calls (Timers.kt). When the
 * server closes the conversation (nothing said for a while), Wi-Fi is let go again.
 */
class PuckClient(private val context: Context, private val home: String = BuildConfig.PUCK_SERVER, private val away: String = BuildConfig.PUCK_AWAY,
                 /** The app's own update, told of what each check says of it (Puck's screen's, and the service's). */
                 internal val updates: Updater? = null,
                 /** What was got ready for a tap here (Puck's screen's; the service's client is the one that gets it ready). */
                 private val ready: Ready? = null) : Front {

    enum class Phase { Idle, Connecting, Listening, Thinking, Speaking, Error }

    /** A lab entry: being written down ([Open]), or cut off in the middle, by a call or by leaving ([Left]): to go on with. */
    enum class Note { None, Open, Left }

    private val _phase = MutableStateFlow(Phase.Idle)
    override val phase: StateFlow<Phase> = _phase
    private val _heard = MutableStateFlow("")
    val heard: StateFlow<String> = _heard        // what the server transcribed
    private val _said = MutableStateFlow("")
    val said: StateFlow<String> = _said          // what Puck is saying
    private val _note = MutableStateFlow(Note.None)
    val note: StateFlow<Note> = _note
    private val _level = MutableStateFlow(0f)
    val level: StateFlow<Float> = _level         // mic or voice level, 0..1, for the screen

    // Anything that goes wrong in here is said on the screen. Uncaught, it took the whole app down
    // (a tap with the microphone not allowed did).
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO + CoroutineExceptionHandler { _, e ->
        Log.e(TAG, "unexpected", e)
        stopMic()
        fail(if (e is OpusEncoderNative.Missing) NO_OPUS else "Something went wrong.")
    })
    private val http = OkHttpClient.Builder()
        .connectTimeout(4, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.SECONDS)
        .pingInterval(8, TimeUnit.SECONDS)   // a link that is gone is noticed in 8 to 16 s (30 with 15)
        .followRedirects(false)   // the server never sends one, and the key goes nowhere else
        .build()
    private val prefs = context.getSharedPreferences("puck", Context.MODE_PRIVATE)
    private val timers = Timers(context)
    /** The watch itself: battery, volume, Wi-Fi, its screen as a flashlight. */
    val device = Device(context, { OUTPUTS[outputIndex].stream }, { way?.let { Device.Link(it.network, it.wifi) } })

    /** The open protocol's steps, and the sensors as instruments. */
    val protocol = Protocol(context)
    /** Fixes to Puck's own code, waiting for a yes or no on this screen while Puck is connected. */
    val fixes = Fixes()
    val gauges = Gauges(context, scope)
    /** A machine's reading on the screen, its curve in the cloud's dots (self.screen.reading: the NanoDrop's). */
    val readings = Readings()

    /** What the answer is about, for the cloud: the server asked the watch for it just now. [value]: how full,
     *  or beats a minute. */
    data class Topic(val shape: Shape, val value: Float, val atMs: Long = android.os.SystemClock.uptimeMillis())
    private val _topic = MutableStateFlow<Topic?>(null)
    val topic: StateFlow<Topic?> = _topic

    @Volatile private var network: Network? = null   // Wi-Fi, while we hold it
    @Volatile private var way: Way? = null           // how the open conversation reaches the server
    @Volatile private var networkCallback: ConnectivityManager.NetworkCallback? = null
    @Volatile private var socket: WebSocket? = null
    @Volatile private var mic: Mic? = null
    @Volatile private var leaving: WebSocket? = null   // left while it was thinking: see hush()
    @Volatile private var closed = false
    private var talking: Job? = null         // a tap on its way to a conversation
    private val turn = Any()                 // the microphone starting, against hush()
    @Volatile private var muted = false      // they interrupted: the rest of that answer isn't played
    /** Part way through something they started that the microphone has to outlive: a lab entry, a
     *  guided session, a minute of the room. The watch face taking over is not leaving, then.
     *  Only while the conversation that said so is the one open: the server ends a capture left alone (two
     *  minutes of nothing) by closing, with no word about it, and the flag outlived it -- the next ordinary
     *  question could then not be left, and its answer was spoken behind the watch face (audit, 2026-12-19).
     *  A lab entry open in it counts too: one picked up with "Go on" is only told by `note: open`. */
    val capturing: Boolean get() = socket.let { it != null && (it === capturingOn || _note.value == Note.Open) }
    @Volatile private var capturingOn: WebSocket? = null
    /** That goes on with Puck off the screen; but not through a phone call. Android doesn't say that they left when a call's
     *  screen covers Puck (its own example of when it doesn't), so a call was taken for the watch face, and what was said into
     *  the phone went on into the lab entry (2026-12-22). */
    val outlivesScreen: Boolean get() = capturing && !called()
    /** A call rings or is on, by Android's audio mode, that wasn't when they last tapped: in one of before, it is Puck they
     *  meant to talk to. */
    private fun called(): Boolean {
        val on = onACall()
        if (!on) callBefore = false
        return on && !callBefore
    }
    private fun onACall() = onACall(context)
    @Volatile private var callBefore = false
    /** Watching the wrist for the server, which keeps every movement it judges -- the ones the detector
     *  calls a flick and the ones it doesn't (gestures.py). Only while a session asks for it, and never past
     *  the end of that session ([wristFor]): the server says "stop" only when the training ends as it should. */
    private var watchingWrist: Wrist? = null
    private var wristFor: WebSocket? = null
    @Volatile private var listeningSince = 0L
    @Volatile private var unseen = false     // an entry was cut off by something that covered Puck, and they aren't back yet
    private val answer = AtomicInteger()     // which answer is being spoken (a late "stop" isn't the next one's)
    private var player: AudioTrack? = null
    val outputIndex: Int
    private var decoder: OpusDecoderNative? = null   // per answer: a fresh stream each time
    private var given = 0L                   // samples handed to the player: how far it has to get
    private val shaper = VoiceShaper()
    // What is being said right now, kept so it can be said again on the watch's own speaker when
    // earbuds walk off mid-sentence (SPOKEN_KEPT_MS). A lab number half-heard is worse than one
    // heard twice. All of this is under playLock.
    private val spoken = ArrayDeque<ShortArray>()
    private var spokenSamples = 0
    private var spokenRate = OUT_RATE
    @Volatile private var arriving = 0       // the answer whose voice is coming in now ("tts start" to "stop"); 0: none
    private var repeated = 0                 // the answer already said again: once is enough
    private var behind: ArrayDeque<ShortArray>? = null   // while one is said again, what arrives meanwhile, in order
    @Volatile private var cut = 0            // changed by whatever stops the voice: a repeat being written lets go
    @Volatile private var answered = false   // Puck has said all of this answer, and asks nothing back: nothing is lost with the link

    // The watch's own device id: MAC-shaped (the server keys conversations by it), made up once.
    private val deviceId: String = prefs.getString("device_id", null) ?: run {
        val r = java.security.SecureRandom()
        val b = ByteArray(6).also { r.nextBytes(it) }
        b[0] = ((b[0].toInt() and 0xFC) or 0x02).toByte()   // locally administered, unicast
        val id = b.joinToString(":") { "%02x".format(it) }
        prefs.edit().putString("device_id", id).apply()
        id
    }
    private val clientId: String = prefs.getString("client_id", null)
        ?: UUID.randomUUID().toString().also { prefs.edit().putString("client_id", it).apply() }

    // Where Puck is: as set up on this watch (Setup: a ready-made build has no addresses built in), else as built. A paired
    // watch may also have found it elsewhere on the Wi-Fi since (FOUND_HOME: atHome, lookFor).
    private fun setHome(): String = prefs.getString(Setup.HOME, null) ?: home
    private fun setAway(): String = prefs.getString(Setup.AWAY, null) ?: away
    private val finder = Finder(context)
    // What the server knows this watch by away from home. The key is made once and, like the device
    // id, lives in the app's own storage.
    private val server = ServerCheck({ "http://${setHome()}" }, { setAway() }, object : ServerCheck.Who {
        override val deviceId = this@PuckClient.deviceId
        override val clientId = this@PuckClient.clientId
        override val key: String = prefs.getString("key", null) ?: ServerCheck.randomHex(32).also {
            prefs.edit().putString("key", it).commit()   // written before the server ever sees it
        }
        override var paired: Boolean
            get() = prefs.getBoolean("paired", false)
            set(value) {
                prefs.edit().putBoolean("paired", value).apply()
                if (value) PrinterAlert.forgetHad(context)
                Log.i(TAG, if (value) "paired with the server" else "not paired with the server")
            }
        private val prefs get() = this@PuckClient.prefs
    }, BuildConfig.VERSION_NAME, updates?.let { it::application } ?: { JSONObject().put("version", BuildConfig.VERSION_NAME).put("name", "puck-watch") })
    /** To approve with tools/puck-net pair, so that Puck works away from home; "" once it is. */
    val pairCode: StateFlow<String> = server.code

    /** The emergency stop for the machines Puck can reach, with a conversation or without (RedButton.kt). */
    val red = RedButton(prefs, ::roads, overTalk = { sendJson(it) }, locked = { lockedNow() }, wifi = ::redWifi,
        felt = { what, words -> Alert.red(context, what, words, seen = MainActivity.shows(this)) }, awake = ::keptAwake, changed = { Glance.refresh(context) })

    /** The red button. What is in the way of it goes: a light, a gauge, and what Puck is saying. [made]: pressed on a timer's
     *  alert, and sent from there (RedButton.ahead). */
    fun freeze(made: String = "") {
        red.press(made)
        device.torch.value = ""
        gauges.close()
        if (_phase.value == Phase.Speaking) tap()
    }

    init {
        require(ServerCheck.httpsOrNone(away)) { "the key goes over https only" }
        outputIndex = prefs.getInt("voice_output", 0).coerceIn(0, OUTPUTS.size - 1)
    }

    /** The microphone isn't allowed: say what to do about it instead of a tap that does nothing. */
    fun needsMicrophone() = fail("Allow Puck the microphone, in the watch's settings.")

    private fun fail(why: String) {
        _said.value = why
        _phase.value = Phase.Error
        if (!Timers(context).ringing()) Alert.nudge(context)   // nobody looks at a watch that they think is listening
    }

    /** The cloud has shown what it was about for long enough. */
    fun forget(topic: Topic) { _topic.compareAndSet(topic, null) }

    private fun mayListen() =
        context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    /** The one button: start talking, finish talking, or interrupt Puck. */
    @SuppressLint("MissingPermission")
    fun tap() {
        val now = _phase.value
        Log.i(TAG, "tap while $now")
        when (now) {
            Phase.Idle, Phase.Error -> if (mayListen()) begin(now) else needsMicrophone()
            // "That was all." The screen says so at once: it went on saying "Listening" while the server had
            // stopped, when nothing had been said yet, and whatever was said next went nowhere.
            Phase.Listening -> if (_phase.compareAndSet(now, Phase.Thinking)) {
                val last = mic; val to = socket
                last?.done = true   // what is in the microphone still goes along
                val which = answer.get()
                scope.launch {
                    thatWasAll(last, to)
                    delay(3000)   // nothing to answer: the server says nothing
                    synchronized(turn) { if (answer.get() == which && _phase.compareAndSet(Phase.Thinking, Phase.Idle)) stopMic() }
                }
            }
            Phase.Speaking, Phase.Thinking -> {
                muted = true   // packets already on their way would start the voice again
                stopMic()      // on while it thinks (see "tts start")
                // A printer alert cut off is quiet too, as any answer is: no microphone after it. It came on, and the room
                // went to the server, after a tap that only meant "enough" (the decision, 2026-12-21: tap = quiet). (Its
                // turn stays: with nothing said after all, the screen still goes back to idle: awaitAlert.)
                alertNext = false; alertSaying = 0
                saidAlerts(tapped = true)
                sendJson(JSONObject().put("type", "abort").put("reason", "user"))
                stopPlayback()
            }
            Phase.Connecting -> hush("a tap")   // it takes long, or wasn't meant
        }
    }

    /** They have said all of it, with a tap or by leaving: the last of it ([last], done) goes along and then "listen stop", over
     *  the connection that heard the rest ([to]). By then that needn't be the open one: a tap and the crown right behind it,
     *  and neither arrived. */
    private suspend fun thatWasAll(last: Mic?, to: WebSocket?) {
        withTimeoutOrNull(400) { last?.job?.join() }
        synchronized(turn) { if (mic === last) stopMic(keep = to != null && socket === to) }
        to?.send(JSONObject().put("type", "listen").put("state", "stop").toString())
    }

    /** Printer alerts the background check found (PrinterAlert): in a conversation opened for them, where Puck says them
     *  first; or, with one open already, into that one; or, with one on its way, into that one once it is there.
     *
     *  Each once (ALERT_ONCE_MS): the full-screen notification and PrinterAlert's own start of the screen can both bring
     *  the same ones, and the second went into the conversation the first had just opened, where Puck said it again. One
     *  that came while a conversation was on its way went nowhere: there was no connection yet to send it over, and the
     *  server had already given it to this watch, so nobody ever said it (review, 2026-12-21). */
    fun alerted(ids: List<Int>) {
        val fresh = taken(ids, true)
        if (fresh.isEmpty()) return
        val now = _phase.value
        Log.i(TAG, "printer alert(s) $fresh while $now")
        when {
            now == Phase.Idle || now == Phase.Error -> {   // (no microphone needed to be told: see startTalking)
                forAlert = fresh
                if (!begin(now)) { forAlert = null; taken(fresh, false) }
            }
            now == Phase.Connecting -> scope.launch {
                val there = withTimeoutOrNull(CONNECTING_MS) { _phase.first { it != Phase.Connecting } }
                if (there == null || there == Phase.Idle || there == Phase.Error || !sendAlert(fresh)) {
                    taken(fresh, false); Log.i(TAG, "printer alert(s) $fresh: the conversation they were for never came")
                }
            }
            socket != null -> if (!sendAlert(fresh)) taken(fresh, false)
            else -> taken(fresh, false)   // (a conversation ending this moment)
        }
    }
    @Volatile private var forAlert: List<Int>? = null

    /** Whether the watch is locked now (MainActivity: its keyguard). A printer alert's own conversation says so in each
     *  of its listen starts ("locked"), and over the lock screen the server answers only printer questions and acts in
     *  it ("Unlock your watch for that"): by voice, everything of Puck was in reach there, the notebook and starting a
     *  print included (the decision, 2026-12-21). Asked at each listen start: unlocked part way, the next says so. */
    @Volatile var lockedNow: () -> Boolean = { false }
    @Volatile private var alertTalk = false   // this conversation was opened for a printer alert (and its turns handed back)

    /** Into the conversation that is open: what is being said there gives way to them, alerts too (server: session.alert). So
     *  the ones not said to the end yet go again, with them: of two at once, the first was never said. */
    private fun sendAlert(ids: List<Int>): Boolean {
        val all = synchronized(alertsSent) { (alertsSent + alertsBegun + ids).toList() }
        return (socket?.send(JSONObject().put("type", "alert").put("ids", org.json.JSONArray(all)).toString()) == true).also { if (it) sent(all) }
    }

    /** Printer alerts on their way to being said: once Puck has said them to the end (the next answer, begun within
     *  ALERT_SAID_MS), or they tapped it quiet, their notification goes (PrinterAlert.said). Not before: one the server
     *  didn't say kept nothing on the watch at all; and one that broke off, with the link gone or the watch put away, left a
     *  buzz and nothing that said which printer (2026-12-22).
     *
     *  One set for the conversation, until it ends or another begins (unsaid): a second alert sent before the first was
     *  said took the first one's place, which then waited on though said; and one kept past the end of its conversation
     *  was taken for said by the next conversation's answer (the decision, 2026-12-21). */
    private fun sent(ids: List<Int>) = synchronized(alertsSent) {
        alertsSent += ids
        alertsSentAt = android.os.SystemClock.elapsedRealtime()
    }
    private val alertsSent = LinkedHashSet<Int>()
    private var alertsSentAt = 0L   // (under alertsSent)
    private val alertsBegun = LinkedHashSet<Int>()   // ...of those, the ones the answer that has begun is to say (under alertsSent)

    /** Puck begins an answer ("tts start"): the alerts sent just before are what it is to say. All of them; also those of an
     *  answer that never came to a word (theirs was being answered as the alert came: the server dropped that). */
    private fun saying() = synchronized(alertsSent) {
        val ids = alertsSent + alertsBegun
        alertsSent.clear(); alertsBegun.clear()
        if (android.os.SystemClock.elapsedRealtime() - alertsSentAt < ALERT_SAID_MS) alertsBegun += ids
    }

    /** ...and that answer has come to its end; or was [tapped] quiet. (With another alert just sent, that end is only the first
     *  one's giving way to it: sendAlert. So it is when another answer begins at once: an alert that the server tells by itself
     *  takes its place too, as with two printers out of reach one look apart. The server doesn't say which end it was.) A tap in
     *  its first second was on its way already, for what Puck was saying as the alert cut in (the server takes it so too:
     *  session.ALERT_BEGUN_S): they hadn't heard it, and its notification stays. */
    private fun saidAlerts(tapped: Boolean = false) {
        val heard = _said.value.isNotEmpty() && (!tapped || android.os.SystemClock.elapsedRealtime() - saidSince >= ALERT_HEARD_MS)
        val ids = synchronized(alertsSent) {
            if (!tapped && (!heard || alertsSent.isNotEmpty())) return
            alertsBegun.toList().also { alertsBegun.clear() }
        }
        if (!heard || ids.isEmpty()) taken(ids, false, stillMs = ALERT_TWICE_MS)
        else if (tapped) PrinterAlert.said(context, ids)
        else { val which = answer.get(); scope.launch {
            try { delay(ALERT_CUT_MS) } finally {   // (or Puck is closed meanwhile)
                if (answer.get() == which) PrinterAlert.said(context, ids) else taken(ids, false, stillMs = ALERT_TWICE_MS - ALERT_CUT_MS)
            }
        } }
    }
    @Volatile private var saidSince = 0L   // when the first words of this answer came

    /** The conversation is over, or another begins: the alerts sent into it that Puck hadn't said to the end won't be said
     *  there. [lost] (the link went, or the server ended it): brought again, they are tried again at once, not only once
     *  the 30 s in which each is taken once are up (the decision, 2026-12-21). Not when it was stopped (a tap, a quiet):
     *  the same alert's second delivery doesn't undo that. That one comes within a moment, though (ALERT_TWICE_MS), and the
     *  notification is still there: tapped after that, it is said. */
    private fun unsaid(lost: Boolean) {
        val ids = synchronized(alertsSent) { (alertsSent + alertsBegun).toList().also { alertsSent.clear(); alertsBegun.clear() } }
        if (ids.isNotEmpty()) taken(ids, false, stillMs = if (lost) 0 else ALERT_TWICE_MS)
    }

    /** Which of [ids] weren't taken in the last ALERT_ONCE_MS, now [taking] them; or, not [taking], let go of (they
     *  went nowhere after all), [stillMs] from now. */
    private fun taken(ids: List<Int>, taking: Boolean, stillMs: Long = 0): List<Int> = synchronized(alertsTaken) {
        val nowMs = android.os.SystemClock.elapsedRealtime()
        if (!taking) { ids.forEach { alertsTaken[it] = nowMs - ALERT_ONCE_MS + stillMs }; return emptyList() }
        alertsTaken.values.removeAll { nowMs - it >= ALERT_ONCE_MS }
        ids.distinct().filter { it !in alertsTaken }.onEach { alertsTaken[it] = nowMs }
    }
    private val alertsTaken = HashMap<Int, Long>()

    /** For the service, in the background (PuckService): what new Puck has to say unasked, and when to ask again (seconds;
     *  0: alerts are off; -1: it couldn't be asked). Over whatever network is up already -- no Wi-Fi is woken for it --
     *  the way from away, which works from home too. Paired watches only: an unpaired one has no way from away. */
    suspend fun alerts(): Pair<List<ServerCheck.Note>, Int> {
        if (!prefs.getBoolean("paired", false) || setAway().isEmpty()) return emptyList<ServerCheck.Note>() to 0
        val net = context.getSystemService(ConnectivityManager::class.java).activeNetwork
            ?: return emptyList<ServerCheck.Note>() to -1
        val had = PrinterAlert.had(context)
        val over = clientOn(net)
        val voice = server.away(over, alerts = true, had = had)
        val fresh = PrinterAlert.given(context, had, voice.alerts, voice.alertsStill)
        // (An alert comes first, and an update waits for the next check: in the same moment, it took the alert's screen away.)
        if (fresh.isEmpty()) updates?.checked(Found(voice.app, over, alone = true))
        return fresh to voice.alertsEvery
    }

    /** The button, after a lab entry was cut off: they are dictating again at once, and nobody asks or says anything. */
    fun goOn() {
        val now = _phase.value
        Log.i(TAG, "going on with the lab entry")
        if (!mayListen()) needsMicrophone() else if (now == Phase.Idle || now == Phase.Error) begin(now, goOn = true)
    }

    /** The microphone on. [goOn]: for the entry that was cut off. [again]: in the conversation that is open, or not at all. */
    @SuppressLint("MissingPermission")   // checked by whoever calls it
    private fun begin(from: Phase, goOn: Boolean = false, again: Boolean = false): Boolean = synchronized(turn) {
        // Taken here, not in the coroutine: a double tap opened two connections.
        plain = !goOn && !again && forAlert == null
        if (closed || !_phase.compareAndSet(from, Phase.Connecting)) return false
        if (!again) callBefore = onACall()
        start = if (again) null else Start.ofTap()
        val before = talking   // one that was hushed cleans up after itself first
        // A connection made quietly (a fix's face, the look back after one went in) is given up, not waited for: the
        // microphone starts with the talk, and the talk makes its own connection (a review, 2026-12-21: the first words
        // of a question were lost while a quiet one took its time). One already made is used as it is.
        val quiet = quietJob?.takeIf { it === before }
        talking = scope.launch { quiet?.cancelAndJoin(); before?.join(); startTalking(goOn, again) }
        true
    }

    @Volatile private var start: Start? = null   // the tap that a conversation is being opened for
    @Volatile override var plain = false; private set   // ...and it was a tap to talk, nothing else

    // ---- the app's own update (Updater) ----

    override fun busy(why: Updater.Why, seen: Boolean): String {
        val now = red.state.value
        val step = protocol.open.value
        return when {
            now.open || now.press == RedButton.Press.Telling || now.press == RedButton.Press.Unreached -> "the red button"
            leaving != null -> "what they asked before they left"
            why == Updater.Why.Asked -> ""   // (what else is on the screen, they have seen)
            _note.value != Note.None -> "a lab note"
            device.torch.value.isNotEmpty() -> "the flashlight"
            gauges.gauge.value != null -> "an instrument"
            readings.shown.value != null -> "a reading"
            faceOpen -> "a fix that is being read"
            step != null && (seen || System.currentTimeMillis() - step.moved < STEP_MS) -> "a protocol"
            else -> ""
        }
    }
    override fun tell(state: String, o: Offer) = sendJson(JSONObject().put("type", "update").put("state", state).put("version", o.version))
    override fun leave() = hush("an update")
    override fun talk() { if (mayListen()) _phase.value.let { if (it == Phase.Idle || it == Phase.Error) begin(it) } }

    /** Puck is on the screen again. If something had covered it in the middle of a lab entry (a call), they feel that
     *  it is waiting, once. Never a word aloud: nobody knows who is there now. */
    fun seen() {
        if (!unseen) return
        unseen = false
        if (_note.value == Note.Left && !Timers(context).ringing()) Alert.nudge(context)
    }

    private fun note(to: Note) {
        val was = _note.value
        _note.value = to
        // (See stopMic. In the middle of an answer, its "tts stop" decides.)
        if (was == Note.Open && to != Note.Open && mic == null && _phase.value != Phase.Thinking && _phase.value != Phase.Speaking) declare(false)
        if (to == Note.Left && was != Note.Left) scope.launch { delay(NOTE_KEPT_MS); _note.compareAndSet(Note.Left, Note.None) }
    }

    /** Quiet, at once, whatever Puck is doing: the voice, the microphone and the conversation all end, on
     *  the server too. Nothing starts again until the next tap. (Timers still go off when they are due.)
     *
     *  [finish]: they only looked away (the crown right after "set a timer for ten minutes"). It is as quiet,
     *  but if Puck was still thinking, a timer it was about to set is set: there was none, and nothing said so.
     *
     *  [byHand]: and they did it themselves (the crown), while it was listening: what they had said by then was meant, as
     *  with a tap, and is said to the end. For the half second in which the server waits out their pause it wasn't
     *  "thinking" yet, and the timer was gone all the same (2026-12-22). Not when something covers Puck by itself: in the
     *  middle of a sentence, half of it isn't what they asked for. */
    fun hush(why: String, finish: Boolean = false, byHand: Boolean = false) {
        val doing = _phase.value
        val ended = synchronized(turn) {
            val last = mic?.takeIf { byHand && doing == Phase.Listening && !capturing }
            if (_note.value == Note.Open) {   // the server keeps what there is of it. (Thinking: they had said it was all.)
                note(if (doing == Phase.Thinking) Note.None else Note.Left)
                unseen = _note.value == Note.Left && finish
            }
            talking?.cancel()
            quietJob?.cancel()   // (a talk that was waiting for one had only cancelled itself)
            faceOpen = false
            muted = true
            val open = socket
            socket = null   // from here on nothing it sends is played or shown
            forgetAlertTurn()
            unsaid(lost = false)
            fixes.lost()   // (a fix is decided only while Puck is connected)
            if (!finish) leaving?.let(::endLeft)
            if (open != null && open !== greeted) open.cancel()   // (nothing has begun on it that could end)
            else if (open != null) {
                if (finish && (last != null || doing == Phase.Thinking || doing == Phase.Speaking && _said.value.isEmpty())) {
                    val before = leaving
                    leaving = open
                    before?.let { end(it, "left") }   // (one left a moment ago: its time is up now)
                    if (last != null) { last.done = true; scope.launch { thatWasAll(last, open) } }
                    scope.launch { delay(LEFT_MS); endLeft(open) }
                } else end(open, why)
                over()
            }
            if (!finish || mic?.done != true) stopMic()   // (what was said to the end still goes along: thatWasAll)
            talking
        }
        capturingOn = null   // whatever was being recorded, this ended it
        stopWatchingWrist()
        stopPlayback()
        synchronized(turn) { if (talking === ended) rest() }   // (or a tap has begun something new since)
        if (doing != Phase.Idle && doing != Phase.Error) Log.i(TAG, "quiet ($why) while $doing")
        scope.launch {
            delay(300)   // a packet that was being handled just then
            if (socket == null && _phase.value != Phase.Connecting) stopPlayback()
            // Looked at and put to rest in one go: a tap that came in between was put to rest as it began. The microphone was
            // on, Puck heard them, and the screen said nothing (seen once, in a test, 2026-12-26).
            synchronized(turn) { if (socket == null && _phase.value != Phase.Connecting) rest() }
            releaseIfUnused()
        }
    }

    private fun end(open: WebSocket, why: String) {
        open.send(JSONObject().put("type", "abort").put("reason", why).toString())
        open.close(1000, why)
    }

    /** What a conversation they walked out of still says: only its timers count, and once there is something
     *  to say aloud, it is over. */
    private fun leftBehind(which: WebSocket, msg: JSONObject) {
        when (msg.optString("type")) {
            "mcp" -> msg.optJSONObject("payload")?.let {
                val tool = it.optJSONObject("params")?.optString("name").orEmpty()
                if (it.optString("method") != "tools/call" || tool.startsWith("self.timer.")) handleMcp(it, which)
            }
            "tts" -> if (msg.optString("state") in setOf("sentence_start", "stop")) endLeft(which)
        }
    }

    private fun endLeft(which: WebSocket) {
        synchronized(turn) {
            if (leaving !== which) return
            leaving = null
        }
        end(which, "left")
        over()
        if (closed) letGo() else releaseIfUnused()
    }

    // (In one go too: what a tap has just asked for isn't what is let go of.)
    private fun releaseIfUnused() = synchronized(turn) {
        if (socket == null && leaving == null && talking?.isActive != true) releaseNetwork()
    }

    private fun rest() {
        _heard.value = ""
        _said.value = ""
        _phase.value = Phase.Idle
    }

    /** A conversation has ended: a print may have been started in it, and its first minutes are when it fails, so the
     *  printer alerts' check comes soon (PuckService). Only then: asked from rest(), it came at every quiet, which is every
     *  raise of the wrist while Puck sits behind the watch face (MainActivity.lit), twice each; and never when the server
     *  ended the conversation, as it ends most (review, 2026-12-21). */
    private fun over() = PuckService.askSoon()

    /** The screen is gone for good: nothing keeps running behind it, least of all the microphone. */
    fun close() {
        closed = true
        red.watch(RedButton.Watch.Off)   // (a stop on its way goes on: RedButton.WORK)
        val open = socket
        socket = null   // from here on its events are nobody's
        unsaid(lost = false)
        fixes.lost()   // (a fix is decided only while Puck is connected)
        if (open === greeted) open?.close(1000, "bye") else open?.cancel()
        stopMic()
        stopWatchingWrist()   // the gyroscope ran on after Puck was put away (audit, 2026-12-19)
        stopPlayback()
        runCatching {
            context.getSystemService(android.media.AudioManager::class.java)?.unregisterAudioDeviceCallback(outputs)
        }
        if (leaving == null) letGo()   // else when that is done: 10 s at most
    }

    private fun letGo() {
        releaseNetwork()
        scope.cancel()
    }

    @RequiresPermission(Manifest.permission.RECORD_AUDIO)
    private suspend fun startTalking(goOn: Boolean, again: Boolean) {
        _topic.value = null
        _said.value = ""
        _heard.value = ""
        stopPlayback()   // the tail of the last answer would go straight into the microphone
        muted = false
        val connected = CompletableDeferred<WebSocket?>()
        val alert = forAlert.also { forAlert = null }   // (said first, by the server, in this conversation)
        forgetAlertTurn()
        if (!again) {   // (a turn handed back is the same conversation: what was sent in it stays, and what it is)
            unsaid(lost = false)
            alertTalk = alert != null
        }
        // Every listen start says it: true only in an alert's own conversation on a locked watch (if that can't be told,
        // locked: the narrower answer). (A conversation of their own is never "locked": none goes on behind the lock screen.)
        val locked = alertTalk && runCatching { lockedNow() }.getOrDefault(true)
        try {
            val job = currentCoroutineContext()
            // The microphone is on from the tap, and what it hears waits for the connection: people talk when they
            // have tapped, not when a screen says so, and the first words of a question were lost.
            // Not for a printer alert, which nobody tapped for: its microphone comes on once Puck has said it (the answer
            // to it: "tts stop"). On from the start, it sent the room to the server, listening, before a word of the
            // alert (review, 2026-12-21). Nor does it need the microphone allowed to be said.
            synchronized(turn) {   // hushed until here: no microphone. From here: hush() turns it off.
                if (closed || !job.isActive) throw CancellationException("not any more")
                if (alert == null) startMic(connected) else {
                    _said.value = if (PrinterAlert.reminders(context, alert)) REMINDER_COMING else ALERT_COMING
                    if (mayListen()) declare(true)   // (not on yet: only so that it may come on, with the wrist lowered by then)
                }
            }
            val listen = JSONObject().put("type", "listen").put("state", "start").put("mode", "auto").put("locked", locked)
                .apply { if (goOn) put("note", "go on"); if (alert != null) put("alert", org.json.JSONArray(alert)) }.toString()
            if (socket?.send(listen) != true) {
                if (again) throw Gone()
                // No connection, or one that has gone without a word: a fresh one.
                dropSocket()
                val (found, voice) = reach()
                if (socket?.send(listen) != true) throw IllegalStateException("the new connection refused it")
                updates?.opened(if (voice.ours) Found(voice.app, found.http, alone = false, found.ahead) else null)
                if (!found.away) scope.launch { askToPair(found.http) }
            }
            if (alert != null) sent(alert)
            synchronized(turn) {
                if (closed || !job.isActive) throw CancellationException("not any more")
                if (_phase.value == Phase.Error) throw CancellationException("no microphone")   // the screen says why
                connected.complete(socket)
                listeningSince = android.os.SystemClock.elapsedRealtime()
                if (alert == null) _phase.compareAndSet(Phase.Connecting, Phase.Listening)
                else if (_phase.compareAndSet(Phase.Connecting, Phase.Thinking)) awaitAlert()
            }
        } catch (e: Exception) {
            if (_note.value == Note.Open) note(Note.Left)
            stopMic()
            dropSocket()   // one that never said hello would be taken for a live one by the next tap
            releaseNetwork()
            if (e is CancellationException) throw e
            if (!currentCoroutineContext().isActive) throw CancellationException("not any more")   // hushed: nothing to report
            Log.w(TAG, "couldn't start: $e")
            // A printer alert's conversation that couldn't be made: its notification is still up, and opening it again
            // brings the alert again at once. Taken for 30 s (alerted: the same one brought twice is said once), that
            // tap did nothing: and unlocking the watch to open the notification again easily comes within the 30 s
            // (second review, 2026-12-21).
            // (Not when it was stopped: a tap that ended it isn't undone by the same alert's second delivery.)
            alert?.let { taken(it, false) }
            fail(couldntReach(e))
        }
    }

    /** The conversation opened for a printer alert, waiting for Puck to say it: once Puck has (its "tts stop"), the
     *  microphone comes on for the answer ("pause the Prusa"), if it is allowed; if Puck says nothing in ALERT_SAID_MS
     *  (an alert the server has forgotten), the screen goes back to idle. */
    private fun awaitAlert() {
        alertNext = true
        val which = answer.get()
        val mine = alertTurns.incrementAndGet().also { alertTurn = it }
        scope.launch {
            delay(ALERT_SAID_MS)
            // (Its own turn, not alertNext: a tap that cut it off clears that, and nothing said after all must still
            // bring the screen back to idle.)
            synchronized(turn) {
                if (answer.get() == which && alertTurn == mine) { forgetAlertTurn(); if (_phase.compareAndSet(Phase.Thinking, Phase.Idle)) stopMic() }
            }
        }
    }
    @Volatile private var alertNext = false   // what Puck says next is a printer alert this conversation was opened for
    @Volatile private var alertSaying = 0     // ...the answer that is it: the microphone comes on after it
    @Volatile private var alertTurn = 0       // ...the turn waiting for it (alertTurns), until the conversation moves on
    private val alertTurns = AtomicInteger()

    private fun forgetAlertTurn() { alertNext = false; alertSaying = 0; alertTurn = 0 }

    /** Why Puck couldn't be reached, as the screen says it. */
    private fun couldntReach(e: Exception): String {
        // Of every way: the last to fail may not be the one that matters. (Not of what was only a head start.)
        val why = e.failures().filter { it !is NotReady }
        return when {
            why.any { it is ServerCheck.NotPaired } -> "Not paired for away from home yet."   // the code is on the screen
            setHome().isEmpty() && setAway().isEmpty() -> NOT_SET_UP   // a ready-made build, before Setup
            why.all { it is NoConnection } -> "No Wi-Fi, and no phone nearby."
            restarting() -> RESTARTING
            e is Gone -> "Lost the connection."
            !mayReachHome() && setHome().isNotEmpty() -> NOT_ALLOWED_HOME   // (asked for once, and declined)
            else -> "Can't reach Puck's server."
        }
    }

    /** Puck has said that it restarts: for so long that is why it can't be reached, unless it is back before. "Lost the
     *  connection", said to somebody who had just approved a fix, sounded as if that had gone wrong (2026-12-26). */
    @Volatile private var backBy = Long.MIN_VALUE
    internal var restartMs = RESTART_MS   // (less in a test)
    private fun restarting() = android.os.SystemClock.elapsedRealtime() < backBy

    /** The voice channel that said hello last. One that hasn't yet is given up on by dropping it: closed the polite way, its
     *  request stayed under way for as long as its connection hung, and could come in behind the next one's. */
    @Volatile private var greeted: WebSocket? = null

    private fun dropSocket() {
        val old = socket
        socket = null   // first: what the old one still reports is ignored (ended)
        if (old != null) unsaid(lost = true)   // (gone without a word, or given up on)
        fixes.lost()   // (a fix is decided only while Puck is connected)
        old?.cancel()
    }

    // ---- network ------------------------------------------------------------------------------

    /** A way to the server that answered: over Wi-Fi or the phone's link, at home or from away. [ahead]: it was got ready
     *  before the tap ([Ready]). */
    class Way(val http: OkHttpClient, val network: Network, val wifi: Boolean, val away: Boolean, val ahead: Boolean = false) {
        override fun toString() = (if (wifi) "Wi-Fi" else "the phone's link") + (if (away) ", away" else ", at home") + if (ahead) ", got ready before" else ""
    }
    private class NoConnection : java.io.IOException("no Wi-Fi and no phone")
    private class Gone : java.io.IOException("the conversation is over")
    /** What was got ready for the tap is no good ([Ready]): no news for anybody, the way is found as ever. [word]: why, for the
     *  server's log ([Start.notTaken]). */
    private class NotReady(val word: String, why: String) : java.io.IOException("what was got ready is no good: $why")

    /** Puck's server, with the voice channel open. Over the way that was got ready for this tap, if one was ([Ready]). It has
     *  [Ready.FIRST_MS] to itself; then, or as soon as it turns out to be no good, the way is found beside it as ever, and the
     *  first of the two has the conversation. */
    private suspend fun reach(): Pair<Way, ServerCheck.Voice> {
        val ahead = ready?.take()?.let {
            start?.made(it.times)
            if (it.coming == null && it.times > 0) start?.notTaken("old")
            it.coming
        }
        val other = Job()   // (over once the way beside it has led nowhere)
        val got = if (ahead == null) findServer() else try {
            firstOf(Ready.FIRST_MS, { openAhead(ahead, other) }, { try { findServer() } catch (e: Throwable) { other.complete(); throw e } })
        } finally {
            Ready.letGo(ahead)   // (still on its way, or no good. A connection that has the conversation stays)
        }
        val (found, voice) = got
        if (!found.ahead) {
            dropSocket()   // (what was got ready, if it is still trying)
            if (ahead != null) start?.notTaken("slow")
            way = found
            start?.found(found.wifi)
        }
        Log.i(TAG, "reached the server: $found")
        if (!found.wifi) releaseNetwork()   // Wi-Fi didn't come, or led nowhere
        if (!found.ahead) openSocket(found, voice)
        return got
    }

    /** The voice channel on the connection that was got ready, once that is through; and nothing left of it if it is no good. A
     *  link that is only slow has as long as any channel has. But once the [other] way has led nowhere, it is [Ready.LAST_MS] in
     *  all: whoever taps is told that nothing works, and not only when this has hung for ten seconds. */
    private suspend fun openAhead(coming: Deferred<Ready.Made?>, other: Job): Pair<Way, ServerCheck.Voice> = try {
        val until = android.os.SystemClock.elapsedRealtime() + Ready.LAST_MS
        coroutineScope {
            val opens = async { overAhead(coming) }
            val late = launch { other.join(); delay(until - android.os.SystemClock.elapsedRealtime()) }
            select {
                opens.onAwait { late.cancel(); it }
                late.onJoin { throw NotReady("slow", "no answer yet, and no other way") }
            }
        }
    } catch (e: Exception) {
        currentCoroutineContext().ensureActive()
        dropSocket()
        val not = e as? NotReady ?: NotReady("failed", "$e")
        Log.i(TAG, "${not.message}")
        start?.notTaken(not.word)
        throw not
    }

    private suspend fun overAhead(coming: Deferred<Ready.Made?>): Pair<Way, ServerCheck.Voice> {
        val it = coming.await()
        if (it == null) {
            if (wifiNow()?.let(::mayAskAhead) == false) throw NotReady("new", "Puck hasn't answered on this Wi-Fi yet")
            throw NotReady("none", "there was no way")
        }
        val net = it.way.network
        // (Android knows of a network that has gone before the connection does.)
        if (if (it.way.wifi) wifiNow() != net else !isPhones(net)) throw NotReady("gone", "its network has gone")
        // The Wi-Fi was only up by itself: from here on it is asked for, and stays for the conversation.
        if (it.way.wifi && withTimeoutOrNull(WIFI_HELD_MS) { acquireWifi() } != net) throw NotReady("wifi", "that Wi-Fi wasn't given")
        way = it.way
        start?.wifi(wifiIsUp())
        start?.ready(it.way.wifi, it.since)
        openSocket(it.way, it.voice)
        return it.way to it.voice
    }

    /** The way that a tap would take, found and asked ahead of it ([Ready]): over what is up by itself. No Wi-Fi is woken for it,
     *  nothing is looked for, and only a paired watch does it: from away another gets no more than its code. Null: there is
     *  no way now. */
    internal suspend fun wayAhead(): Pair<Way, ServerCheck.Voice>? {
        if (closed || !prefs.getBoolean("paired", false)) return null
        val wifi = wifiNow(); val phone = phonesLink()
        if (wifi != null && !mayAskAhead(wifi)) return null
        // (Connections of its own: they are closed when no tap takes them, Ready.letGo.)
        val own = okhttp3.ConnectionPool(2, Ready.KEEP_MS, TimeUnit.MILLISECONDS)
        fun on(net: Network) = clientOn(net).newBuilder().connectionPool(own).build()
        val ways = listOfNotNull<suspend () -> Pair<Way, ServerCheck.Voice>>(
            wifi?.let { { overWifi(it, on(it), ahead = true) } },
            phone?.takeIf { setAway().isNotEmpty() }?.let { { over(it, on(it), ahead = true) } })
        return try {
            if (ways.isEmpty()) null else firstOf(Prefer.FIRST_MS, *ways.toTypedArray())
        } catch (e: Throwable) {
            own.evictAll()
            throw e
        }
    }

    /** A tap may come ([Ready]): the way for it is got ready, if it is [worth] it now. By the service's client, for the screen's. */
    internal fun getReady(ready: Ready, worth: () -> Boolean) {
        fun now() = !closed && runCatching(worth).getOrDefault(false)
        // (Android lists a Wi-Fi from when it is joined: nobody can be asked over it before it has given the watch an address.)
        fun up() = wifiNow()?.let(::ownOn)?.ipv4() != null || phonesLink() != null
        scope.launch {
            if (!now()) return@launch
            // Without the phone the Wi-Fi may only be coming up, with the wrist. It is waited for, not asked for: once at a time, and for
            // [UP_MS] from the last raise of the wrist. (The watch may have slept in the middle of it.)
            if (!up()) {
                waitsUntil = android.os.SystemClock.elapsedRealtime() + upMs
                if (!waitsForNet.compareAndSet(false, true)) return@launch
                try { while (!up() && android.os.SystemClock.elapsedRealtime() < waitsUntil) delay(UP_LOOK_MS) } finally { waitsForNet.set(false) }
                if (!up() || !now()) return@launch
            }
            ready.look(scope, ::wayAhead)
        }
    }
    private val waitsForNet = java.util.concurrent.atomic.AtomicBoolean()
    @Volatile private var waitsUntil = 0L
    internal var upMs = UP_MS   // (less in a test)

    /** A conversation is open, or on its way: a tap needs no other. */
    internal val engaged get() = socket != null || talking?.isActive == true

    /** Over Wi-Fi (the LAN at home, Funnel elsewhere) or the phone's connection: which goes first, Prefer says. The other
     *  is tried beside it soon after, or at once if the first leads nowhere (a hotel's login page, no phone nearby). */
    private suspend fun findServer(): Pair<Way, ServerCheck.Voice> {
        val wasPaired = prefs.getBoolean("paired", false)
        return try {
            firstWay(wasPaired)
        } catch (e: Exception) {
            currentCoroutineContext().ensureActive()
            // Paired when we asked, and the server says no longer: its answers at home aren't signed
            // any more, and were refused. Once more, knowing that.
            if (wasPaired && !prefs.getBoolean("paired", false)) firstWay(paired = false) else throw e
        }
    }

    private suspend fun firstWay(paired: Boolean): Pair<Way, ServerCheck.Voice> {
        val up = wifiIsUp()
        start?.wifi(up)
        val (wifiFirst, headStartMs) = Prefer.order(up, paired)
        val ways = mutableListOf<suspend () -> Pair<Way, ServerCheck.Voice>>(::overWifi, ::overPhone)
        if (!wifiFirst) ways.reverse()
        // Nothing at all is up: the phone may be about to come back.
        if (paired && !up && phonesLink() == null) ways += ::overPhoneOnceUp
        return firstOf(headStartMs, *ways.toTypedArray())
    }

    /** Is there a Wi-Fi connection now, without having to ask for one? */
    private fun wifiIsUp() = wifiNow() != null
    private fun wifiNow(): Network? {
        network?.let { return it }
        val cm = context.getSystemService(ConnectivityManager::class.java)
        @Suppress("DEPRECATION")   // the callback that replaces it is for watching, not for asking once
        return runCatching { cm.allNetworks.firstOrNull { cm.getNetworkCapabilities(it)?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true } }.getOrNull()
    }

    private fun mayReachHome() = android.os.Build.VERSION.SDK_INT < 37 ||
        context.checkSelfPermission(Manifest.permission.ACCESS_LOCAL_NETWORK) == PackageManager.PERMISSION_GRANTED

    private suspend fun overWifi(): Pair<Way, ServerCheck.Voice> = (acquireWifi() ?: throw NoConnection()).let { overWifi(it, clientOn(it)) }

    /** [ahead]: before a tap ([Ready]): asked where Puck should be, and not looked for anywhere else. */
    private suspend fun overWifi(net: Network, http: OkHttpClient, ahead: Boolean = false): Pair<Way, ServerCheck.Voice> {
        val own = ownOn(net)
        val (set, found) = homesOn(own)
        // Only a paired watch looks for Puck, when these lead nowhere. An unpaired one would have to believe whoever answered.
        val mayLook = !ahead && prefs.getBoolean("paired", false) && own != null && mayReachHome() && (set.isNotEmpty() || setHome().isEmpty())
        val ways = mutableListOf<suspend () -> Pair<Way, ServerCheck.Voice>>()
        if (set.isNotEmpty() || found.isNotEmpty()) {
            ways += {
                try {
                    Way(http, net, wifi = true, away = false, ahead) to atHome(http, set, found, hereOn(own), ahead).also { if (it.ours) homeIsHere(own) }
                } catch (e: Throwable) {
                    if (mayLook && currentCoroutineContext().isActive) lookFor(net, http, own!!)   // at once, beside the rest
                    throw e
                }
            }
        } else if (mayLook) lookFor(net, http, own!!)
        ways += { Way(http, net, wifi = true, away = true, ahead) to server.away(http, ahead = ahead) }
        if (mayLook) ways += {
            Way(http, net, wifi = true, away = false) to (lookFor(net, http, own!!).await() ?: throw IOException("no Puck of ours on this network"))
        }
        var home = false
        try {
            return firstOf(AWAY_AFTER_MS, *ways.toTypedArray()).also { home = !it.first.away }
        } finally {
            // Away answered while home was still being tried: the look goes on by itself, and what it finds is there for the
            // next question.
            if (mayLook && !home && currentCoroutineContext().isActive) lookFor(net, http, own!!)
        }
    }

    /** The watch's own addresses on this Wi-Fi: what is home here, and what may be asked. Null: not known. */
    private fun ownOn(net: Network): List<Pair<java.net.InetAddress, Int>>? =
        context.getSystemService(ConnectivityManager::class.java).getLinkProperties(net)?.linkAddresses?.map { it.address to it.prefixLength }
    private fun List<Pair<java.net.InetAddress, Int>>.ipv4() = firstOrNull { it.first is java.net.Inet4Address }?.first?.hostAddress

    /** Where Puck may be at home on a Wi-Fi: the address set up, if that is on it, and where a look last found Puck ("": nowhere).
     *  (Not allowed to reach anything on this network, from Android 17 on: a try would only time out. Then from away. And where a
     *  look found Puck, only a paired watch goes: another would have to believe whoever answered.) */
    private fun homesOn(own: List<Pair<java.net.InetAddress, Int>>?): Pair<String, String> {
        if (!mayReachHome()) return "" to ""
        val set = setHome().takeIf { own == null || ServerCheck.onSameNetwork(it, own) }.orEmpty()
        val found = if (own == null || !prefs.getBoolean("paired", false)) "" else prefs.getString(FOUND_HOME, "").orEmpty().takeIf { Finder.onWifi(it, own) }
        return set to found.orEmpty()
    }

    /** Puck has answered this watch at home, signed. The Wi-Fi is known again by the watch's own address on it ([HOME_AS]): a router gives
     *  it the same one each time, and its name would take a permission. */
    private fun homeIsHere(own: List<Pair<java.net.InetAddress, Int>>?) {
        val me = own?.ipv4() ?: return
        if (prefs.getString(HOME_AS, null) != me) prefs.edit().putString(HOME_AS, me).apply()
    }

    /** Whether Puck may be asked over this Wi-Fi before anybody has tapped ([Ready]). The question at home crosses it unencrypted, with
     *  this watch's Device-Id: at each raise of the wrist, it is only for a Wi-Fi where Puck has answered before. Where Puck may be and
     *  hasn't yet, nothing is got ready, over the phone neither: that takes a tap, which goes and sees. */
    private fun mayAskAhead(wifi: Network): Boolean {
        val own = ownOn(wifi); val (set, found) = homesOn(own)
        return set.isEmpty() && found.isEmpty() || own?.ipv4().let { it != null && it == prefs.getString(HOME_AS, null) }
    }

    /** Puck at home: at the address set up and, close behind it ([FOUND_AFTER_MS]), where a look last found it. That one
     *  counts only with an answer signed with this watch's key, and is forgotten at its first failure of any kind.
     *  [here]: whether an address is on this Wi-Fi, where an unpaired watch's unsigned answer has to come from. */
    private suspend fun atHome(http: OkHttpClient, set: String, found: String, here: (String) -> Boolean, ahead: Boolean = false): ServerCheck.Voice {
        val ways = mutableListOf<suspend () -> ServerCheck.Voice>()
        if (set.isNotEmpty()) ways += { server.home(http, "http://$set", here = here, ahead = ahead) }
        if (found.isNotEmpty() && found != set) ways += {
            try {
                server.home(http, "http://$found", signedOnly = true, here = here, ahead = ahead)
            } catch (e: Throwable) {
                // (Called off is no failure of its. And nothing comes of what fails before anybody asked: the Wi-Fi may only be
                // waking up with the wrist.)
                if (!ahead && currentCoroutineContext().isActive) forgetFound(found)
                throw e
            }
        }
        return firstOf(FOUND_AFTER_MS, *ways.toTypedArray())
    }

    /** Whether an address is on this Wi-Fi, going by the watch's own addresses there ([own]; not known: none is). */
    private fun hereOn(own: List<Pair<java.net.InetAddress, Int>>?): (String) -> Boolean = { ip -> own != null && Finder.onWifi("$ip:0", own) }

    private fun forgetFound(address: String) = synchronized(lookLock) {
        if (prefs.getString(FOUND_HOME, null) == address) {
            prefs.edit().remove(FOUND_HOME).apply()
            Log.i(TAG, "Puck isn't at $address any more: back to the address set up")
        }
    }

    private val lookLock = Any()
    @Volatile private var looking: Deferred<ServerCheck.Voice?>? = null

    /**
     * Puck looked for on this Wi-Fi (paired watches only), outside any one question's race: what it finds is kept even when
     * away answers that question first. Only an address on this Wi-Fi ([own]) is asked, and only an answer signed with this
     * watch's key counts: that address is kept (FOUND_HOME) then, and not before. The id it answered for only says which
     * one to try first next time (FOUND_ID). One look at a time.
     */
    private fun lookFor(net: Network, http: OkHttpClient, own: List<Pair<java.net.InetAddress, Int>>): Deferred<ServerCheck.Voice?> =
        synchronized(lookLock) {
            looking?.takeIf { it.isActive } ?: scope.async {
                try {
                    finder.look(prefs.getString(FOUND_ID, "").orEmpty(), net) take@{ f ->
                        if (!Finder.onWifi(f.address, own)) return@take null
                        try {
                            server.home(http, "http://${f.address}", signedOnly = true, here = hereOn(own)).also {
                                synchronized(lookLock) { prefs.edit().putString(FOUND_HOME, f.address).putString(FOUND_ID, f.id).apply() }
                                homeIsHere(own)
                                Log.i(TAG, "Puck found at ${f.address}, and it answered as ours")
                            }
                        } catch (e: Throwable) {
                            currentCoroutineContext().ensureActive()   // a time limit inside is only a failure
                            Log.i(TAG, "${f.address} says it is Puck, and isn't ours ($e)")
                            null
                        }
                    }
                } catch (e: Throwable) {
                    currentCoroutineContext().ensureActive()
                    Log.w(TAG, "the look went wrong: $e")
                    null
                }
            }.also { looking = it }
        }

    /** The phone's own connection, over Bluetooth (Wear OS keeps it up): slower, but enough for
     *  voice, and there wherever the phone is. Never the LAN way: it isn't on the LAN. */
    private suspend fun overPhone(): Pair<Way, ServerCheck.Voice> = over(phonesLink() ?: throw NoConnection())

    private suspend fun over(link: Network, http: OkHttpClient = clientOn(link), ahead: Boolean = false): Pair<Way, ServerCheck.Voice> =
        Way(http, link, wifi = false, away = true, ahead) to server.away(http, ahead = ahead)

    /** The phone's link (or a watch's own mobile data), if it is up now. */
    private fun phonesLink(): Network? {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        @Suppress("DEPRECATION")   // the callback that replaces it is for watching, not for asking once
        return cm.allNetworks.firstOrNull { n -> cm.getNetworkCapabilities(n)?.let(::isPhones) == true }
    }
    private fun isPhones(n: Network) = context.getSystemService(ConnectivityManager::class.java).getNetworkCapabilities(n)?.let(::isPhones) == true
    private fun isPhones(has: NetworkCapabilities) =
        !has.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) && has.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)

    /** The same, once it is up. It was looked for once, at the tap: that waited eight seconds for the Wi-Fi and then said "No
     *  Wi-Fi, and no phone nearby.", with the phone back by then. Now it is waited for as long as the Wi-Fi is, and no longer
     *  once that is there: it has a way of its own.
     *  (A watch's own mobile data comes up thirty seconds after the Wi-Fi was lost, no sooner. Wear OS sees to that, and
     *  asking it for mobile data changes nothing: tried on a virtual watch with 7.1, 2026-12-26.) */
    private suspend fun overPhoneOnceUp(): Pair<Way, ServerCheck.Voice> {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        val first = kotlinx.coroutines.CompletableDeferred<Network?>()
        val watching = object : ConnectivityManager.NetworkCallback() {
            override fun onCapabilitiesChanged(n: Network, has: NetworkCapabilities) {
                if (has.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) first.complete(null) else if (isPhones(has)) first.complete(n)
            }
        }
        // (It only watches: nothing is asked of Android with it.)
        cm.registerNetworkCallback(NetworkRequest.Builder().addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build(), watching)
        try {
            return over(withTimeoutOrNull(WIFI_WAIT_MS - Prefer.FIRST_MS) { first.await() } ?: throw NoConnection())
        } finally {
            runCatching { cm.unregisterNetworkCallback(watching) }
        }
    }

    // ---- the red button's ways ----

    private val redLock = Any()
    @Volatile private var redNet: Network? = null   // Wi-Fi that was asked for because of it
    private var redAsked: ConnectivityManager.NetworkCallback? = null
    private var redClients = mapOf<Network, OkHttpClient>()

    /** Wi-Fi for the red button, a request of its own: a conversation's comes and goes as that does. */
    private fun redWifi(on: Boolean): Unit = synchronized(redLock) {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        if (!on) {
            redAsked?.let { runCatching { cm.unregisterNetworkCallback(it) } }
            redAsked = null
            redNet = null
        } else if (redAsked == null) {
            val asked = object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(n: Network) { if (redAsked === this) redNet = n }
                override fun onLost(n: Network) { if (n == redNet) redNet = null }
            }
            redAsked = asked
            runCatching {
                cm.requestNetwork(NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
                    .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build(), asked)
            }.onFailure { redAsked = null; Log.w(TAG, "no Wi-Fi for the red button: $it") }
        }
    }

    /** Every way to Puck over what is up now, for the red button, which tries them all at once: at home over the Wi-Fi, at
     *  the address set up and where a look last found it; from away, over that and over the phone's link. A paired watch
     *  tries home over the phone's link too: where the phone hands it on it is the shortest way, and only an answer signed
     *  with this watch's key counts. */
    private fun roads(): List<RedButton.Road> {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        @Suppress("DEPRECATION")   // the callback that replaces it is for watching, not for asking once
        val nets = (listOfNotNull(network, redNet) + runCatching { cm.allNetworks.toList() }.getOrDefault(emptyList())).distinct()
        val paired = prefs.getBoolean("paired", false)
        val homes = if (!mayReachHome()) emptyList() else listOf(setHome(), if (paired) prefs.getString(FOUND_HOME, "").orEmpty() else "").filter { it.isNotEmpty() }.distinct()
        val away = setAway().isNotEmpty()
        return nets.flatMap { net ->
            val has = cm.getNetworkCapabilities(net)
            val isWifi = net == network || net == redNet || has?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
            if (!isWifi && has?.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) != true) return@flatMap emptyList()
            val own = if (isWifi) cm.getLinkProperties(net)?.linkAddresses?.map { it.address to it.prefixLength } else null
            val here: (String) -> Boolean = if (isWifi) hereOn(own) else { _ -> false }
            val over = if (isWifi) "Wi-Fi" else "the phone's link"
            homes.filter { if (isWifi) own == null || ServerCheck.onSameNetwork(it, own) else paired }.map { at ->
                RedButton.Road("$at over $over ($net)") { asked, again ->
                    server.redAtHome(redClient(net, again), "http://$at", asked, RedButton.HOME_MS, here)
                }
            } + if (!away) emptyList() else listOf(RedButton.Road("away over $over ($net)") { asked, again ->
                server.redFromAway(redClient(net, again), asked, RedButton.AWAY_MS)
            })
        }
    }

    /** For each network one, kept, with its connections: a press goes over the one that the look before it made. [again]: one
     *  whose connections are all new, and that waits for no lookup of a name. HTTP/1.1, where a request that hangs holds up
     *  nothing but itself; and no queue of OkHttp's: with five to one host under way, or five lookups that hang, the next go
     *  waited for them (8 s, a review, 2026-12-25). */
    private fun redClient(net: Network, again: Boolean): OkHttpClient {
        val one = synchronized(redLock) {
            redClients[net] ?: clientOn(net).newBuilder().protocols(listOf(okhttp3.Protocol.HTTP_1_1)).dns(RedNames(net, again = false))
                .dispatcher(okhttp3.Dispatcher().apply { maxRequests = 200; maxRequestsPerHost = 200 }).build().also { made ->
                    redClients = redClients.entries.toList().takeLast(3).associate { it.key to it.value } + (net to made)
                }
        }
        return if (again) one.newBuilder().dns(RedNames(net, again = true)).connectionPool(okhttp3.ConnectionPool(0, 1, TimeUnit.MILLISECONDS)).build() else one
    }

    /** Puck's name from away, looked up for the red button. A go beside one that hangs takes the addresses that were found
     *  last (kept over a restart of the app), and begins with another of them each time: a lookup can hang for as long as no
     *  stop can wait, and one address of several can be down. A wrong one does no harm: the certificate has to be the name's. */
    private inner class RedNames(private val net: Network, private val again: Boolean) : okhttp3.Dns {
        override fun lookup(hostname: String): List<java.net.InetAddress> {
            val known = if (again) known(hostname) else emptyList()
            if (known.isNotEmpty()) return (redTurn.incrementAndGet() % known.size).let { known.drop(it) + known.take(it) }
            val found = net.getAllByName(hostname).toList()
            val kept = found.mapNotNull { it.hostAddress }.joinToString(" ")
            if (kept != hostname && kept != prefs.getString(RED_NAME + hostname, "")) prefs.edit().putString(RED_NAME + hostname, kept).apply()
            return found
        }

        // (addresses, written down as such: nothing is looked up for them)
        private fun known(hostname: String): List<java.net.InetAddress> = runCatching {
            prefs.getString(RED_NAME + hostname, "").orEmpty().split(' ').filter { it.isNotEmpty() }.map { java.net.InetAddress.getByName(it) }
        }.getOrDefault(emptyList())
    }
    private val redTurn = java.util.concurrent.atomic.AtomicInteger()

    /** The watch kept awake while a stop is on its way, or a machine still on its way to standing, with the wrist down too. */
    private fun keptAwake(limitMs: Long): () -> Unit {
        val lock = context.getSystemService(android.os.PowerManager::class.java)
            .newWakeLock(android.os.PowerManager.PARTIAL_WAKE_LOCK, "puck:red button")
        lock.acquire(limitMs)
        return { if (lock.isHeld) lock.release() }
    }

    /** Connections and name lookups on this network, whatever the system's default is by then. */
    private fun clientOn(net: Network): OkHttpClient = http.on(net)

    /** Not paired yet: ask for a code to show, before they are away and need it. */
    suspend fun askToPair(with: OkHttpClient = http) {
        if (prefs.getBoolean("paired", false)) return
        try {
            server.away(with)
        } catch (e: Exception) {
            currentCoroutineContext().ensureActive()
            Log.i(TAG, "pairing: ${pairCode.value.ifEmpty { e.toString() }}")
        }
    }

    /** The app was opened. */
    fun opened() {
        scope.launch { askToPair() }
    }

    /** Wi-Fi, asked for: Wear OS otherwise stays on the phone's Bluetooth link, slow for streaming
     *  voice, and off the LAN. Null if none comes. */
    private suspend fun acquireWifi(): Network? = wifiLock.withLock {   // (one at a time: a second one let go of the first one's request)
        network?.let { return it }
        releaseNetwork()   // Wi-Fi that was lost: its request, forgotten here, would hold Wi-Fi on for good
        val cm = context.getSystemService(ConnectivityManager::class.java)
        val request = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .build()
        withTimeoutOrNull(WIFI_WAIT_MS) {
            suspendCancellableCoroutine { cont ->
                val cb = object : ConnectivityManager.NetworkCallback() {
                    override fun onAvailable(n: Network) {
                        if (networkCallback !== this) return   // let go of meanwhile
                        network = n
                        if (cont.isActive) cont.resume(n)
                    }
                    override fun onLost(n: Network) {
                        if (n == network) network = null
                        if (n == way?.network) { socket?.cancel(); leaving?.cancel() }
                    }
                }
                networkCallback = cb
                cm.requestNetwork(request, cb)
                cont.invokeOnCancellation { releaseNetwork() }
            }
        }
    }
    private val wifiLock = Mutex()

    private fun releaseNetwork() {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        networkCallback?.let { runCatching { cm.unregisterNetworkCallback(it) } }
        networkCallback = null
        network = null
    }

    /** [http], with the voice's host held to [ip], the address that answered for it by name (ServerCheck.Voice.pin): the
     *  token goes there, not to a second address the name may lead to by now. */
    private fun pinned(http: OkHttpClient, url: String, ip: String): OkHttpClient {
        val name = ("http" + url.removePrefix("ws")).toHttpUrlOrNull()?.host ?: return http
        val to = java.net.InetAddress.getByName(ip)   // an address already: nothing is looked up
        val rest = http.dns
        return http.newBuilder().dns(object : okhttp3.Dns {
            override fun lookup(hostname: String) = if (hostname.equals(name, ignoreCase = true)) listOf(to) else rest.lookup(hostname)
        }).build()
    }

    @OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
    private suspend fun openSocket(way: Way, voice: ServerCheck.Voice) {
        val opened = kotlinx.coroutines.CompletableDeferred<Boolean>()
        val request = Request.Builder()
            .url(voice.url)
            .header("Authorization", "Bearer ${voice.token}")
            .header("Protocol-Version", "1")
            .header("Device-Id", deviceId)
            .header("Client-Id", clientId)
            // (Which of its channels the app asked for last: one it gave up on may come in behind it. Server: app.py, _given_up)
            .header("X-Puck-Try", "$RUN.${tries.incrementAndGet()}")
            .build()
        socket = (voice.pin?.let { pinned(way.http, voice.url, it) } ?: way.http).newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                webSocket.send(
                    JSONObject().put("type", "hello").put("version", 1).put("transport", "websocket")
                        .put("features", JSONObject().put("mcp", true))
                        .put("body", Body.hello(context)   // which body this is (server: bodies.py)
                            .apply { start?.let { put("start", it.json()) } }
                            .put("protocol", protocol.open.value?.slug.orEmpty())
                            .put("protocol_step", protocol.open.value?.takeIf { it.told }?.step ?: 0))
                        .put("audio_params", JSONObject().put("format", "opus").put("sample_rate", IN_RATE)
                            .put("channels", 1).put("frame_duration", FRAME_MS))
                        .toString()
                )
            }
            override fun onMessage(webSocket: WebSocket, text: String) {
                val msg = runCatching { JSONObject(text) }.getOrNull() ?: return
                if (webSocket !== socket) {
                    if (webSocket === leaving) leftBehind(webSocket, msg)
                    return
                }
                when (msg.optString("type")) {
                    "hello" -> {
                        greeted = webSocket
                        protocol.news()?.let { webSocket.send(it.toString()) }   // steps turned meanwhile: before any question
                        fixes.hello()   // (decided only with the list this connection's server sends next, and its nonce)
                        scope.launch {   // ...and a server that sends none has nothing waiting here for this watch
                            delay(listWaitMs)
                            if (socket === webSocket && fixes.unlisted()) fixes.reset()
                        }
                        backBy = Long.MIN_VALUE
                        opened.complete(true)
                        sendBodyLog(webSocket)   // what the watch kept in the background since last time
                    }
                    "body_log" -> if (msg.optBoolean("saved")) {
                        Body.kept(context, msg.optString("id"))
                        sendBodyLog(webSocket)   // and the next piece
                    }
                    "protocol" -> protocol.heard(msg)
                    "update" -> updates?.heard(msg)
                    "freeze" -> red.heard(msg)
                    "fixes" -> fixes.shown(msg)
                    "fix" -> {
                        fixes.heard(msg)
                        if (msg.optString("state") == "shipping") lookBackForFix()
                    }
                    else -> handleJson(msg, webSocket)
                }
            }
            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                if (webSocket === socket) play(bytes.toByteArray())
            }
            // The server ends a conversation with a close frame: answer it and go idle now. Not
            // answering it left the socket half-open, the next tap was sent into it and failed,
            // and the microphone came back on with nowhere to send to (seen 2026-12-14).
            // 1000: the conversation is over. Anything else ends it in the middle, as a lost link does: 1001 when the server
            // restarts. A question it was thinking about went back to "Tap to talk", without a word (2026-12-22).
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
                if (code == 1001) backBy = android.os.SystemClock.elapsedRealtime() + restartMs
                over(webSocket, lost = code != 1000)
            }
            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) = over(webSocket, lost = code != 1000)
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                Log.w(TAG, "socket: $t")
                over(webSocket, lost = true)
            }
            /** Before its hello nothing has begun that could end. What was got ready ([Ready]) was only tried, then, and the tap
             *  goes on another way (reach). */
            private fun over(webSocket: WebSocket, lost: Boolean) {
                val began = !opened.complete(false) && opened.getCompleted()
                if (began || !way.ahead) ended(webSocket, lost)
            }
        })
        if (withTimeoutOrNull(if (way.away) 10_000 else 5000) { opened.await() } != true) {
            throw IllegalStateException("no hello from the server")
        }
    }

    private fun sendBodyLog(to: WebSocket) {
        // From away the link may be thin (a phone's, over Bluetooth): the log waits until the answer
        // is done, instead of holding up the question ("stop" calls again).
        if (way?.away == true && _phase.value != Phase.Idle) return
        val (name, entries) = Body.nextPiece(context) ?: return
        to.send(JSONObject().put("type", "body_log").put("id", name).put("entries", entries).toString())
        Log.i(TAG, "sent ${entries.length()} body readings ($name)")
    }

    /** The server ended the conversation (nothing said for a while), or the link dropped. Only the
     *  connection in use counts: one given up on reports its end late, and that used to take the
     *  new conversation down with it. */
    @Synchronized
    private fun ended(which: WebSocket, lost: Boolean = false) {
        // Before anything else: a connection dropped on purpose (dropSocket) is no longer `socket` by now.
        if (wristFor != null && which === wristFor) stopWatchingWrist()
        if (which === leaving) return endLeft(which)
        if (socket !== which) return   // already done (onClosing, then onClosed), or replaced
        socket = null
        forgetAlertTurn()
        unsaid(lost = true)
        over()
        fixes.lost()   // a fix is decided only while Puck is connected
        val writing = _note.value == Note.Open   // and not a word about it being saved: they are talking to nobody
        if (writing) note(Note.Left)
        // (while connecting, the microphone is the next question's, which gets a connection of its own)
        synchronized(turn) { if (_phase.value != Phase.Connecting) stopMic() }
        val was = _phase.value
        val midway = was == Phase.Listening || was == Phase.Thinking || was == Phase.Speaking && !answered
        // The server hung up on a silence just as they tapped for more: that question went nowhere.
        val crossed = was == Phase.Listening && android.os.SystemClock.elapsedRealtime() - listeningSince < 2000
        scope.launch {
            delay(300)   // the last of an answer may still be playing out
            if (socket != null || _phase.value == Phase.Connecting) return@launch   // they tapped again
            stopPlayback()
            // The watch can go back to Bluetooth and sleep its Wi-Fi. Before the screen says a tap is
            // welcome: a quick one's new request for Wi-Fi was the one let go.
            releaseIfUnused()
            synchronized(turn) {   // (a tap comes before this or after it, never in the middle: hush)
                val now = _phase.value
                if (now == Phase.Connecting || now == Phase.Error) return@launch   // tapped again meanwhile
                if (midway && (lost || writing) || crossed) fail(if (restarting()) RESTARTING else "Lost the connection.")
                else _phase.compareAndSet(now, Phase.Idle)
            }
        }
    }

    private fun sendJson(o: JSONObject) {
        socket?.send(o.toString())
    }

    /** Approve or Decline, tapped on the fix's face: sent now, or not at all, and never kept for later. "" when it
     *  went; else what to show. Without a list from this connection to answer, Puck is asked for it again; with no
     *  connection, one is made for the fix (and the tap has to come again, once the list is there). */
    fun decideFix(id: String, approve: Boolean): String {
        val to = socket ?: return if (openForFix()) CONNECTING_FOR_FIX else "Puck is busy: try again in a moment."
        val why = fixes.whyNot()
        if (why == Fixes.LIST_AGAIN) fixView(true)
        if (why.isNotEmpty()) return why
        val message = fixes.decide(id, approve, sign = server::fixProof) ?: return "That fix has gone: ask Puck what's waiting."
        return if (to.send(message.toString())) "" else "Lost the connection to Puck: tap again."
    }

    /** The fix's face opened or closed on this screen: Puck keeps the conversation open meanwhile, and sends what is
     *  waiting again, with a fresh nonce for the watch's signature. Opened with no conversation open (the list stays
     *  after one), a connection is made for it. */
    fun fixView(open: Boolean) {
        faceOpen = open
        if (open && socket == null) {
            openForFix()
            return
        }
        socket?.send(JSONObject().put("type", "fix_view").put("open", open).toString())
    }
    /** Whether the fix's face is up (fixView): what a quiet connection asks Puck to hold it open for, once it is made. */
    @Volatile private var faceOpen = false

    /** A connection for a fix's face, without the microphone: Puck sends its list again over it, with a nonce, and
     *  holds it open while the face is up (fix_view). A tap to talk meanwhile waits for it, then talks over it. False
     *  when it can't be made now: Puck is busy with something else, or the screen is going. */
    private fun openForFix(): Boolean = openQuietly(view = true)

    /** A connection without the microphone: for a fix's face ([view]: Puck holds it while the face is up), or to hear
     *  whether a fix went in (Puck says so as it opens: session._fixes_in_to_watch). */
    private fun openQuietly(view: Boolean): Boolean = synchronized(turn) {
        val now = _phase.value
        if (closed || now != Phase.Idle && now != Phase.Error) return false
        if (socket != null || talking?.isActive == true) return true   // (there, or on its way: it asks for the face, if up)
        val job = scope.launch { connectQuietly(view) }
        talking = job
        quietJob = job
        true
    }
    private var quietJob: Job? = null

    private suspend fun connectQuietly(view: Boolean) {
        try {
            muted = false   // what came of a yes is said out loud too
            start = null     // (nobody is waiting to talk)
            val (found, voice) = findServer()
            way = found
            Log.i(TAG, "reached the server ${if (view) "for a fix" else "to hear of a fix"}: $found")
            if (!found.wifi) releaseNetwork()   // Wi-Fi didn't come, or led nowhere
            openSocket(found, voice)
            currentCoroutineContext().ensureActive()   // hushed meanwhile: no connection left open behind it
            if (closed) throw CancellationException("the screen is gone")
            // Puck is reached: an error still on the screen (an earlier tap that couldn't) is over.
            synchronized(turn) { if (_phase.value == Phase.Error) rest() }
            // The face as it is now, not as it was when this began: closed meanwhile, Puck needn't hold anything open.
            if (faceOpen) socket?.send(JSONObject().put("type", "fix_view").put("open", true).toString())
        } catch (e: Exception) {
            dropSocket()   // one that never said hello would be taken for a live one by the next tap
            releaseNetwork()
            if (e is CancellationException) throw e
            Log.w(TAG, "couldn't reach Puck ${if (view) "for a fix" else "to hear of a fix"}: $e")
            // (looking back for a fix going in, Puck may still be restarting: that is no news for the screen)
            if (view && faceOpen) fixes.unreachable(couldntReach(e))
        }
    }

    /** Puck said it is putting a fix in, and restarts for it: the conversation goes, and nothing on the screen said
     *  what came of it (2026-12-21: a quarter of an hour after an approval, the watch sat idle with nothing to show). So the watch
     *  looks back, quietly, once Puck has had time to come up, and Puck says on the screen that the fix is in. */
    internal var lookBackMs = LOOK_BACK_MS   // (shorter in a test)
    internal var listWaitMs = LIST_WAIT_MS

    private fun lookBackForFix() {
        val id = fixes.goingIn
        lookBack?.cancel()   // (one look back at a time: another fix approved meanwhile takes its place)
        lookBack = scope.launch {
            for (wait in lookBackMs) {
                delay(wait)
                if (fixes.goingIn != id || closed) return@launch
                if (socket == null) openQuietly(view = false)
            }
            delay(lookBackMs.last())
            fixes.noLongerGoingIn(id)   // (nothing said: the next conversation says it out loud)
        }
    }
    private var lookBack: Job? = null

    /** The protocol's next step, or the one before, shown at once. Never a word out loud. */
    fun turn(by: Int): Protocol.Moved = protocol.move(by).also { tellProtocol() }

    /** The timer this step asks for, started here as the server would (same name, so it can be asked about). Again, once it
     *  is over: a second rack of tubes, or one begun too early and stopped. The step's mark ([Protocol.Open.timerAt]) stayed
     *  for good, and with it there was no button and a start did nothing (2026-12-22). */
    fun startStepTimer() {
        val o = protocol.open.value ?: return
        if (o.now.seconds <= 0 || stepTimerRuns(o)) return
        val label = stepLabel(o.title, o.step)
        // (One gone off but not stopped yet is over too: it would go off again, three minutes on, in the middle of this one.)
        timers.all().filter { it.ringing && it.label == label }.forEach { timers.dismiss(it.id) }
        timers.call("self.timer.set", JSONObject().put("seconds", o.now.seconds).put("label", label))
        protocol.timed()
        tellProtocol()
        _topic.value = Topic(Shape.Hourglass, 1f)
    }

    /** Whether the timer of [o]'s step is running: the timers themselves say, whoever started it (here, or by voice). */
    fun stepTimerRuns(o: Protocol.Open): Boolean = stepLabel(o.title, o.step).let { name -> timers.all().any { !it.ringing && it.label == name } }

    private fun tellProtocol() { protocol.news()?.let(::sendJson) }

    /** Watch the wrist and hand every movement to the server, judged or not, with the samples it was
     *  judged from. Nothing is acted on here -- this is a recording, and the flick that steps a
     *  protocol is a different listener with a different job. */
    @Synchronized private fun watchWrist(from: WebSocket) {
        stopWatchingWrist()
        wristFor = from
        watchingWrist = Wrist(context.applicationContext, "training", WATCH_WRIST_MS, { moved ->
            if (moved.samples.isNotEmpty() && from === socket) from.send(JSONObject()
                .put("type", "gesture")
                .put("seen", moved.seen)
                .put("decided", moved.decided)
                .put("samples", org.json.JSONArray().also { rows ->
                    // The sensor's own clock, from the first sample (Wrist keeps it so: absolute nanoseconds
                    // since boot are more than a float holds, and JSON has no integers that wide).
                    val first = moved.samples.first()[0]
                    for (v in moved.samples) rows.put(org.json.JSONArray()
                        .put((v[0] - first).toLong())
                        .put(v[1].toDouble()).put(v[2].toDouble()).put(v[3].toDouble()))
                }).toString())
        }) { /* nothing to carry out: the server is only watching */ }.also { it.start() }
        Log.i(TAG, "watching the wrist for the server")
    }

    @Synchronized private fun stopWatchingWrist() {
        watchingWrist?.stop()
        watchingWrist = null
        wristFor = null
    }

    // ---- what the server says -----------------------------------------------------------------

    private fun handleJson(msg: JSONObject, from: WebSocket) {
        when (msg.optString("type")) {
            "gesture" -> if (msg.optString("state") == "start") watchWrist(from) else stopWatchingWrist()
            "stt" -> {
                _heard.value = msg.optString("text")
                // It comes after "tts start" when there will be an answer. Without one (a lab entry
                // being dictated) the microphone is still on, and the screen should say so.
                if (_phase.value == Phase.Speaking) _phase.value = Phase.Thinking
            }
            "tts" -> when (msg.optString("state")) {
                "start" -> {
                    val which = answer.incrementAndGet()
                    arrivingNow(which)
                    if (alertNext) { alertNext = false; alertSaying = which }
                    saying()
                    muted = false
                    answered = false
                    _phase.value = Phase.Speaking
                    // The microphone stays on until the first word: Puck is only thinking now, and
                    // someone who paused for breath may carry on. (It went off here until 1.6.1, so
                    // every pause in a long question was its end.)
                    _said.value = ""
                }
                "sentence_start" -> {
                    stopMic(keep = true)   // a watch speaker straight into its own mic
                    val t = msg.optString("text")
                    if (_phase.value == Phase.Thinking || _phase.value == Phase.Listening) _phase.value = Phase.Speaking
                    if (_said.value.isEmpty()) saidSince = android.os.SystemClock.elapsedRealtime()
                    _said.value = if (_said.value.isEmpty()) t else _said.value + " " + t
                }
                "stop" -> {
                    arrivingNow(0)   // all of it has come: nothing of it is said again after this
                    saidAlerts()
                    capturingOn = if (msg.optBoolean("capturing")) from else null
                    // Theirs: they carried on talking (the server dropped its answer and hears the rest), or they are
                    // dictating a lab entry, or were asked whether to go on with one. "Go ahead, I'm writing", it
                    // said, and was deaf until they tapped (2026-12-17).
                    // After a printer alert said in the conversation opened for it: the microphone, for the answer to it.
                    val afterAlert = alertSaying != 0 && alertSaying == answer.get()
                    alertSaying = 0
                    val theirs = msg.optBoolean("listening") || afterAlert && mayListen()
                    answered = !theirs
                    val on = mic
                    if (theirs && on?.done == true) return   // "that was all", they have just tapped: the microphone is on its way off
                    if (theirs && on?.job?.isActive == true) _phase.value = Phase.Listening
                    else { val which = answer.get(); val uncut = cut; scope.launch {
                        if (theirs) playedOut() else delay(250)   // let the last frame play
                        if (answer.get() != which) return@launch   // the next answer has begun
                        val now = _phase.value
                        if (socket == null || now != Phase.Speaking && now != Phase.Thinking) return@launch
                        // (An alert tapped away while the last of it played: quiet, as in the middle of it. See tap().)
                        val go = theirs && !(afterAlert && cut != uncut)
                        stopMic(keep = go)   // still on if there was nothing to say
                        if (go && begin(now, again = true)) return@launch
                        // Otherwise a watch is tapped to talk: after an answer the mic stays off (listening on
                        // for a follow-up answered a video playing nearby). The connection stays until
                        // the server closes it, so a follow-up tap starts at once.
                        _phase.compareAndSet(now, Phase.Idle)
                        if (way?.away == true) socket?.let { sendBodyLog(it) }
                    } }
                }
            }
            "note" -> {
                val state = msg.optString("state"); val was = _note.value
                note(when (state) { "open" -> Note.Open; "left" -> Note.Left; else -> Note.None })
                // Saved by itself after two minutes of nothing: on the screen, not aloud.
                if (state == "saved" && was == Note.Open && _phase.value == Phase.Listening) _said.value = SAVED
            }
            "search" -> _topic.value = Topic(if (msg.optString("where") == "online") Shape.Globe else Shape.Book, 1f)
            "mcp" -> msg.optJSONObject("payload")?.let { handleMcp(it) }
        }
    }

    // The server's tool calls: timers live here, on the wrist. Anything else is "unknown", which
    // the server answers kindly ("that comes with my next update").
    private fun handleMcp(payload: JSONObject, to: WebSocket? = socket) {
        val id = payload.opt("id") ?: return
        val method = payload.optString("method")
        val reply = JSONObject().put("jsonrpc", "2.0").put("id", id)
        when (method) {
            "initialize" -> reply.put("result", JSONObject()
                .put("protocolVersion", "2024-11-05")
                .put("capabilities", JSONObject().put("tools", JSONObject()))
                .put("serverInfo", JSONObject().put("name", "puck-watch").put("version", BuildConfig.VERSION_NAME)))
            "tools/list" -> reply.put("result", JSONObject().put("tools", timers.toolList()))
            "tools/call" -> {
                val params = payload.optJSONObject("params") ?: JSONObject()
                val name = params.optString("name")
                val args = params.optJSONObject("arguments") ?: JSONObject()
                if (name == "self.body.status" || name == "self.instrument.open" ||
                    name == "self.sensor.read") {
                    // A heart-rate reading takes seconds: answer when it has one.
                    scope.launch {
                        val result = try {
                            if (name == "self.instrument.open" || name == "self.sensor.read")
                                gauges.call(name, args)!!
                            else {
                                val measure = args.optBoolean("measure")
                                if (measure) _topic.value = Topic(Shape.Heart, 70f)
                                Body.status(context, measure).also { got ->
                                    if (measure) got.optInt("heart_rate").takeIf { it > 0 }?.let { _topic.value = Topic(Shape.Heart, it.toFloat()) }
                                }
                            }
                        } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) {
                            Log.w(TAG, "$name: $e")
                            to?.send(JSONObject().put("type", "mcp").put("payload",
                                reply.put("error", JSONObject().put("code", -32603).put("message", "$name failed"))).toString())
                            return@launch
                        }
                        to?.send(JSONObject().put("type", "mcp").put("payload", JSONObject()
                            .put("jsonrpc", "2.0").put("id", id).put("result", JSONObject()
                                .put("content", org.json.JSONArray().put(JSONObject().put("type", "text").put("text", result.toString())))
                                .put("isError", false))).toString())
                    }
                    return
                }
                val result = try {
                    (timers.call(name, args) ?: protocol.call(name, args) ?: readings.call(name, args) ?: device.call(name, args))
                        .also { about(name, it) }
                } catch (e: Exception) {   // the server says it couldn't; the conversation goes on
                    Log.w(TAG, "$name: $e")
                    // To the conversation that asked, as an answer is: the open one may be another by now (a
                    // left one's went nowhere, or to the next conversation, whose calls count from 1 too).
                    to?.send(JSONObject().put("type", "mcp").put("payload",
                        reply.put("error", JSONObject().put("code", -32603).put("message", "$name failed"))).toString())
                    return
                }
                if (result == null) {
                    reply.put("error", JSONObject().put("code", -32601).put("message", "Unknown tool: $name"))
                } else {
                    reply.put("result", JSONObject()
                        .put("content", org.json.JSONArray().put(JSONObject().put("type", "text").put("text", result.toString())))
                        .put("isError", false))
                }
            }
            else -> reply.put("error", JSONObject().put("code", -32601).put("message", "Unknown method: $method"))
        }
        to?.send(JSONObject().put("type", "mcp").put("payload", reply).toString())
    }

    /** The cloud takes the shape of what was asked about. */
    private fun about(tool: String, result: JSONObject?) {
        if (result == null) return
        _topic.value = when (tool) {
            "self.timer.set" -> Topic(Shape.Hourglass, 1f)
            "self.power.status" -> Topic(Shape.Battery, result.optInt("level") / 100f)
            // -90 dBm: nearly nothing; -45: next to it
            "self.system.health" -> Topic(Shape.Signal, ((result.optJSONObject("network")?.optInt("rssi", -90) ?: -90) + 90) / 45f)
            else -> return
        }
    }

    // ---- microphone -> Opus -> server ---------------------------------------------------------

    // Two jobs, so that sound is never lost: the recorder only reads (it must keep up with the
    // microphone, or the system drops what it can't hold), and the encoder takes frames from a
    // queue. The first version did both in one loop at the encoder's top complexity: on the watch
    // that was ~170 ms of work per 60 ms of sound, so two thirds of every sentence was dropped.
    @RequiresPermission(Manifest.permission.RECORD_AUDIO)
    private fun startMic(connected: Deferred<WebSocket?>) {
        stopMic(keep = true)
        val frames = Channel<ShortArray>(capacity = 100)     // 6 s
        val packets = Channel<ByteString>(capacity = 1500)   // 30 s (20 ms each): longer than any connection is waited for
        val mine = Mic()
        mic = mine
        declare(true)
        mine.job = scope.launch {
            val frame = IN_RATE * FRAME_MS / 1000   // 960 samples
            val min = AudioRecord.getMinBufferSize(IN_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            @SuppressLint("MissingPermission")   // checked in tap()
            val rec = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, IN_RATE,
                AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(min, frame * 8))
            if (rec.state != AudioRecord.STATE_INITIALIZED) {   // another app has it, or it isn't allowed
                rec.release()
                fail("The microphone isn't available.")
                return@launch
            }
            launch {
                val to = connected.await()   // (kept: left with the crown, the last of it still goes there)
                for (packet in packets) if (to?.send(packet) != true) {
                    Log.w(TAG, "a mic packet couldn't be sent (socket ${if (to == null) "gone" else "refused it"})")
                }
            }
            launch(Dispatchers.Default) {   // ends with this job, or when frames is closed and empty
                val encoder = try { OpusEncoderNative(IN_RATE, 24000) } catch (e: Exception) { throw OpusEncoderNative.Missing(e) }
                var encoded = 0
                var spentNs = 0L
                try {
                    for (pcm in frames) {
                        val t0 = System.nanoTime()
                        boost(pcm)
                        _level.value = peak(pcm)
                        encoder.encode(pcm) { packet ->
                            if (packets.trySend(packet.toByteString()).isFailure) Log.w(TAG, "30 s without a connection: a packet dropped")
                        }
                        spentNs += System.nanoTime() - t0
                        encoded++
                    }
                } finally {   // also when the answer begins and the mic is cancelled, as it always is
                    encoder.close()
                    packets.close()
                    _level.value = 0f
                }
                if (encoded > 0) Log.i(TAG, "encoded $encoded frames, %.2f ms each".format(spentNs / 1e6 / encoded))
            }
            var read = 0
            try {
                if (!Timers(context).ringing()) Alert.tick(context)   // felt: go ahead
                rec.startRecording()
                Log.i(TAG, "mic on (state ${rec.recordingState})")
                while (isActive && !mine.done) {
                    if (connected.isCompleted && socket == null) {
                        Log.i(TAG, "the connection is gone: mic off")
                        break
                    }
                    // (Before the first frame and about once a second: a call may also come with Puck off the screen already.)
                    if (read % (1000 / FRAME_MS) == 0 && capturing && called()) {
                        hush("a call", finish = true)
                        break
                    }
                    val pcm = ShortArray(frame)
                    var got = 0
                    while (got < frame && isActive) {
                        val n = rec.read(pcm, got, frame - got)
                        if (n <= 0) break
                        got += n
                    }
                    if (got < frame) {
                        if (isActive) {
                            Log.w(TAG, "mic read stopped short ($got of $frame)")
                            fail("The microphone stopped.")   // it went on saying "Listening"
                        }
                        break
                    }
                    read++
                    if (frames.trySend(pcm).isFailure) Log.w(TAG, "encoder 6 s behind: a frame dropped")
                }
            } finally {
                frames.close()
                runCatching { rec.stop() }
                rec.release()
                Log.i(TAG, "mic off after $read frames (${read * FRAME_MS / 1000.0} s)")
            }
        }
    }

    // The watch's voice-recognition input has no automatic gain (on purpose): speech reached the
    // server at -50 to -53 dBFS against the puck's -41. A fixed +10 dB, with a soft knee near full
    // scale instead of hard clipping, brings it to the puck's level.
    private fun boost(pcm: ShortArray) {
        for (i in pcm.indices) {
            val x = pcm[i] * MIC_GAIN / 32768f
            val y = if (kotlin.math.abs(x) < 0.7f) x else kotlin.math.sign(x) * (0.7f + 0.3f * kotlin.math.tanh((kotlin.math.abs(x) - 0.7f) / 0.3f))
            pcm[i] = (y * 32767f).toInt().toShort()
        }
    }

    /** The microphone off. [keep]: only for now, the turn may be theirs again in a moment ("How many minutes?", "Measuring the
     *  room"), and until Puck's "tts stop" has said whose it is the service keeps it, as while Puck says "go ahead" in a lab
     *  entry: with the wrist lowered meanwhile, Android would not give it again, and the entry would be silence. The minute
     *  of the room was (2026-12-22). */
    private fun stopMic(keep: Boolean = false) {
        val on = mic
        mic = null
        if (on?.job?.isActive == true) Log.i(TAG, "mic stopping")
        on?.job?.cancel()
        if (!keep && _note.value != Note.Open) declare(false)
    }

    /** The service says that it uses the microphone (PuckService.microphone), or not any more. Said once each: said again with
     *  the wrist lowered, Android may take back what it had given. */
    private fun declare(on: Boolean) = synchronized(declaring) {
        if (declared != on) { declared = on; PuckService.microphone(context, on) }
    }
    private val declaring = Any()
    private var declared = false   // (under declaring)

    /** One question's microphone. [done]: they have said all of it; what was recorded is still sent. */
    private class Mic { @Volatile var job: Job? = null; @Volatile var done = false }

    // ---- server -> Opus -> speaker ------------------------------------------------------------

    // Playback is touched from two threads: the socket's (each packet) and the screen's (a tap
    // interrupts). Stopping released the decoder in the middle of a decode, the exception came out
    // on the socket's thread, and OkHttp took that for a dead connection: an interrupt ended the
    // whole conversation. Now one lock, and a decoder fault never reaches the socket. Nothing holds it longer
    // than one packet takes to go into the speaker: a tap, and the socket's next packet, must get it at once.
    // A fair lock, taken in turn: with a plain one the socket's thread, a packet after the next, took it straight
    // back each time it let go, and whatever else waited for it (the last sentence said again once the earbuds
    // had gone) waited for all of the voice already on its way. 32 ms to 2.9 s, by the order threads woke in.
    private val playLock = ReentrantLock(true)

    private fun play(packet: ByteArray): Unit = playLock.withLock {
        if (muted || closed) return
        try {
            val dec = decoder ?: OpusDecoderNative(OUT_RATE).also { decoder = it }
            dec.decode(packet) { pcm, rate ->
                shaper.process(pcm, rate)
                _level.value = peak(pcm)
                val waiting = behind
                if (waiting != null) {   // the last of it is being said again (toWhateverIsLeft): this goes after
                    keep(pcm, rate)
                    waiting.addLast(pcm)
                    return@decode
                }
                val track = player?.takeIf { it.sampleRate == rate } ?: newTrack(rate)
                given += pcm.size
                keep(pcm, rate)
                if (track.write(pcm, 0, pcm.size) < 0) {   // the audio system restarted under it
                    Log.w(TAG, "the speaker's track died: a new one for the next packet")
                    runCatching { track.release() }
                    player = null
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "a voice packet couldn't be played: $e")
            decoder?.close()
            decoder = null   // a fresh one for the next packet
        }
    }

    /** Keep the last SPOKEN_KEPT_MS of what is being said, so it can be said again elsewhere. (The first
     *  fifteen seconds of the answer were kept, and said again from its start however far it had got.) */
    private fun keep(pcm: ShortArray, rate: Int) {
        if (rate != spokenRate) { spoken.clear(); spokenSamples = 0; spokenRate = rate }
        spoken.addLast(pcm.copyOf())
        spokenSamples += pcm.size
        while (spoken.size > 1 && spokenSamples - spoken.first().size >= rate * SPOKEN_KEPT_MS / 1000) {
            spokenSamples -= spoken.removeFirst().size
        }
    }

    /** Answer [which] begins to arrive, or (0) all of it has: what is kept to say again is that answer's alone. */
    private fun arrivingNow(which: Int) = playLock.withLock {
        arriving = which
        spoken.clear(); spokenSamples = 0
    }

    /** Earbuds walked off, or any other output did, while an answer was still arriving: say the last of it
     *  again on whatever the watch has now, which with nothing else connected is its own speaker. A new
     *  AudioTrack is what binds to the new device; the old one drains into a sink that isn't there, and the
     *  stall detector in [playedOut] would simply give up on the rest of the sentence.
     *
     *  Once an answer, and never once it has all come: earbuds put back in their case after an answer had the
     *  whole of it said again, aloud, to whoever was there (audit, 2026-12-19; a headset's two outputs can go
     *  one after the other, too). And a piece at a time, never all of it in one write under [playLock]: that
     *  held a tap's "stop" until all of it was said, and the connection's own thread with it, which then
     *  missed its pings and was taken for dead. What arrives meanwhile waits [behind] it, in order. */
    private suspend fun toWhateverIsLeft() {
        val mine = cut
        val again: ArrayDeque<ShortArray>
        val track: AudioTrack
        playLock.withLock {
            val which = arriving
            if (player == null || spoken.isEmpty() || muted || which == 0 || which != answer.get() || repeated == which) return
            repeated = which
            again = ArrayDeque(spoken)
            track = newTrack(spokenRate, keepSpoken = true)
            behind = ArrayDeque()
        }
        Log.i(TAG, "the output went away mid-sentence: saying ${again.sumOf { it.size }} samples again here")
        var at = 0   // how much of the first in line is written
        while (true) {
            val full = playLock.withLock {
                val next = again.firstOrNull() ?: behind?.removeFirstOrNull()?.also { again.addLast(it) }
                if (next == null || cut != mine || muted || player !== track) {   // all said, or stopped
                    if (player === track) behind = null
                    return
                }
                val n = track.write(next, at, next.size - at, AudioTrack.WRITE_NON_BLOCKING)
                if (n < 0) { behind = null; return }   // the track died: play() makes a new one for the next packet
                given += n
                at += n
                if (at < next.size) true else { again.removeFirst(); at = 0; false }
            }
            if (full) delay(20)   // the speaker has all it can hold: a moment, with the lock let go
        }
    }

    /** Puck's voice follows the output the watch has. Nothing here chooses a device: Android does
     *  that, and this only notices when the one it chose has gone. */
    private val outputs = object : android.media.AudioDeviceCallback() {
        override fun onAudioDevicesRemoved(removed: Array<out android.media.AudioDeviceInfo>) {
            if (removed.none { it.isSink && it.type in GONE_MEANS_SPEAKER }) return
            scope.launch { toWhateverIsLeft() }
        }
    }

    init {
        // Registered for good, not per answer: it is a callback, not a poll, and an output can go
        // away between the answer starting and the first packet arriving. Here, after [outputs] is made: registered
        // from the first init block, at the top, it was still null, and Android takes a null callback without a word.
        // From 1.6.5 on, earbuds that walked off mid-answer never put Puck's voice back on the watch (review,
        // 2026-12-21; the tests handed the callback its news straight, by reflection).
        runCatching {
            context.getSystemService(android.media.AudioManager::class.java)
                ?.registerAudioDeviceCallback(outputs, android.os.Handler(android.os.Looper.getMainLooper()))
        }.onFailure { Log.w(TAG, "can't watch which speaker is there: $it") }
    }

    private fun newTrack(rate: Int, keepSpoken: Boolean = false): AudioTrack {
        player?.let { runCatching { it.stop(); it.release() } }
        given = 0
        if (!keepSpoken) { spoken.clear(); spokenSamples = 0 }
        return AudioTrack.Builder()
            .setAudioAttributes(AudioAttributes.Builder()
                .setUsage(OUTPUTS[outputIndex].usage)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setAudioFormat(AudioFormat.Builder().setSampleRate(rate)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
            .setBufferSizeInBytes(rate)   // half a second of 16-bit mono
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build().also { it.play(); player = it }
    }

    /** Until the speaker has said all it was given. Into the microphone, "...when you're done" would be the end of
     *  the entry it had just begun. */
    private suspend fun playedOut() {
        var last = -1L; var still = 0
        while (true) {
            // (While the last of it is said again, more is waiting behind that: not played out yet.)
            val (at, all) = playLock.withLock {
                player?.let { (it.playbackHeadPosition.toLong() and 0xFFFFFFFFL) to given + (if (behind != null) 1 else 0) }
            } ?: break
            if (at >= all) break
            if (at != last) { last = at; still = 0 } else if (++still >= 8) break   // it won't get any further
            delay(25)
        }
        delay(100)   // through the speaker, and out of the room
    }

    private fun stopPlayback() {
        cut++   // first: a repeat being written lets go of the lock at its next piece (toWhateverIsLeft)
        playLock.withLock {
            player?.let { runCatching { it.pause(); it.flush(); it.stop(); it.release() } }
            player = null
            spoken.clear(); spokenSamples = 0
            behind = null
            arriving = 0
            decoder?.close()
            decoder = null
            _level.value = 0f
        }
    }

    private fun peak(pcm: ShortArray, n: Int = pcm.size): Float {
        var m = 0
        for (i in 0 until n) m = maxOf(m, kotlin.math.abs(pcm[i].toInt()))
        return m / 32768f
    }

    companion object {
        private const val TAG = "PuckClient"
        private const val LEFT_MS = 10_000L       // for a timer asked for just before they left
        // How much of what is being said is kept for a move to another speaker: the last eight seconds, the
        // sentence that was cut off and the one before. The decoder hands over 48 kHz mono 16-bit on this
        // watch, 96 KB a second, so this is about 770 KB.
        private const val SPOKEN_KEPT_MS = 8_000L
        private const val WATCH_WRIST_MS = 10 * 60_000L   // a training's gyroscope, at most (it ran on for good)
        // Outputs whose going away should put Puck's voice back on the watch itself.
        private val GONE_MEANS_SPEAKER = setOf(
            android.media.AudioDeviceInfo.TYPE_BLUETOOTH_A2DP,
            android.media.AudioDeviceInfo.TYPE_BLUETOOTH_SCO,
            android.media.AudioDeviceInfo.TYPE_BLE_HEADSET,
            android.media.AudioDeviceInfo.TYPE_BLE_SPEAKER,
            android.media.AudioDeviceInfo.TYPE_WIRED_HEADSET,
            android.media.AudioDeviceInfo.TYPE_WIRED_HEADPHONES,
            android.media.AudioDeviceInfo.TYPE_USB_HEADSET)
        private const val STEP_MS = 10 * 60_000L   // a protocol's step turned so lately: somebody is at it
        private const val NOTE_KEPT_MS = 3 * 3_600_000L   // an entry cut off longer ago isn't offered (server: dictation.py)
        const val SAVED = "Saved to your notebook."
        /** Said instead of "Something went wrong." on a watch with no Opus encoder: nothing Puck can mend, or the watch's
         *  owner either, but now they know. */
        const val NO_OPUS = "This watch can't encode Opus, so Puck can't hear you."
        private const val WIFI_WAIT_MS = 8000L    // for the Wi-Fi to come up; and the phone's link, when neither is
        private const val WIFI_HELD_MS = 300L     // for one that is up to be this conversation's (openAhead)
        private const val UP_MS = 10_000L         // for a network to come up by itself, before a tap (getReady)...
        private const val UP_LOOK_MS = 300L       // ...looked for every so often
        private val RUN = ServerCheck.randomHex(4)   // this run of the app, and how many voice channels it has asked for
        private val tries = AtomicInteger()
        private const val AWAY_AFTER_MS = 1500L   // the LAN's head start, where it could be home
        private const val FOUND_AFTER_MS = 500L   // the address set up's, over where a look last found Puck
        const val HOME_AS = "home_as"         // the watch's own address on the Wi-Fi where Puck last answered at home, signed (homeIsHere)
        const val FOUND_HOME = "found_home"   // where a look last found Puck on the Wi-Fi, answering as ours (paired only)
        private const val RED_NAME = "red_name "   // ...and a name's addresses, as last looked up for the red button
        const val FOUND_ID = "found_id"       // ...and the id it announced: which instance to try first next time, no more
        /** Said by a ready-made build before it has been told where its Puck is (Setup). */
        const val NOT_SET_UP = "Puck's address isn't set up on this watch yet."
        const val NOT_ALLOWED_HOME = "Can't reach Puck at home: its \u201cNearby devices\u201d permission is off."   // (Android's name for it)
        /** After "Putting the fix in": when the watch looks back for word that it is in (Puck is up in about 20 s). */
        val LOOK_BACK_MS = listOf(25_000L, 25_000L, 30_000L)
        /** After a hello, how long a server that decides fixes over this connection takes to send its list, at most. */
        const val LIST_WAIT_MS = 8_000L
        /** A fix's button, tapped with no conversation open: one is on its way for it. */
        const val CONNECTING_FOR_FIX = "Reaching Puck: tap again in a moment."
        const val RESTARTING = "Puck is restarting: tap again in a moment."
        const val RESTART_MS = 45_000L
        /** A printer alert taken once is not taken again for this long: the same one brought twice comes within a second. */
        const val ALERT_ONCE_MS = 30_000L
        /** ...and one that was quieted, or left, before it was said to the end, for this long. */
        private const val ALERT_TWICE_MS = 3_000L
        /** A tap this long after an alert's first words is for the alert (saidAlerts). */
        private const val ALERT_HEARD_MS = 1_000L
        /** An answer that begins sooner than this after an alert's end cut it off (saidAlerts). */
        private const val ALERT_CUT_MS = 1_000L
        /** How long a conversation on its way is waited for, for a printer alert that came meanwhile (findServer's ways, and
         *  the voice channel's hello: some 30 s at worst). */
        private const val CONNECTING_MS = 40_000L
        /** Printer alerts sent are said within this, or not by the server at all (one it has forgotten). */
        private const val ALERT_SAID_MS = 15_000L
        /** On the screen while a conversation opened for a printer alert is on its way: not "Go ahead", which it would
         *  say there, with no microphone on to go ahead into. */
        const val ALERT_COMING = "A printer alert"
        const val REMINDER_COMING = "A reminder"
        /** "Colony Cracking step 2": what the server calls it too, cut to 32 letters without losing the number. */
        fun stepLabel(title: String, step: Int): String = " step $step".let { title.take(32 - it.length).trim() + it }

        const val IN_RATE = 16000
        const val OUT_RATE = 24000
        const val FRAME_MS = 60
        const val MIC_GAIN = 3.16f   // +10 dB

        // Which of the watch's audio paths Puck's voice takes. They sound very different on a watch
        // speaker (media came out thin and far away): the assistant path, the first, unless the
        // "voice_output" preference says another.
        data class Output(val name: String, val usage: Int, val stream: Int)
        // Measured on the Pixel Watch 4 with a test beep on each: assistant loudest.
        val OUTPUTS = listOf(
            Output("assistant", AudioAttributes.USAGE_ASSISTANT, android.media.AudioManager.STREAM_MUSIC),
            Output("alarm", AudioAttributes.USAGE_ALARM, android.media.AudioManager.STREAM_ALARM),
            Output("media", AudioAttributes.USAGE_MEDIA, android.media.AudioManager.STREAM_MUSIC),
            Output("call", AudioAttributes.USAGE_VOICE_COMMUNICATION, android.media.AudioManager.STREAM_VOICE_CALL),
        )
    }
}

/** A call rings or is on, by Android's audio mode. */
internal fun onACall(context: Context) = context.getSystemService(android.media.AudioManager::class.java)?.mode in CALLS
private val CALLS = setOf(android.media.AudioManager.MODE_RINGTONE, android.media.AudioManager.MODE_IN_CALL,
    android.media.AudioManager.MODE_IN_COMMUNICATION)   // (the last: a call of an app's own)

/** Connections and name lookups on this network, whatever the system's default is by then. */
internal fun OkHttpClient.on(net: Network): OkHttpClient = newBuilder()
    .socketFactory(net.socketFactory)
    .dns(object : okhttp3.Dns {
        override fun lookup(hostname: String) = net.getAllByName(hostname).toList()
    })
    .build()
