package net.puck.watch

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.os.Build
import android.os.Bundle
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.app.NotificationCompat
import androidx.wear.compose.material.Button
import androidx.wear.compose.material.ButtonDefaults
import androidx.wear.compose.material.Text
import org.json.JSONArray
import org.json.JSONObject

/**
 * Timers on the wrist: what the server's "set a timer" does when the watch is who asked. Same
 * tools as the puck's (self.timer.set / cancel / list, same answers), so the server needs nothing
 * new. Each is an exact alarm (it goes off in Doze, on time), and a timer that goes off vibrates
 * until it is dismissed, 90 seconds at a time, and again three minutes later, four times in all: in a loud
 * hood a wrist beats a speaker, but not one that was busy, or bare.
 */
class Timers(private val context: Context) {
    private val prefs = context.getSharedPreferences("timers", Context.MODE_PRIVATE)

    data class Timer(val id: Int, val label: String, val endMs: Long, val durationS: Int, val ringing: Boolean,
                     val rangMs: Long = 0, val rings: Int = 0) {
        val done get() = done(listOf(label))
    }

    fun all(): List<Timer> {
        val arr = runCatching { JSONArray(prefs.getString("list", "[]")) }.getOrDefault(JSONArray())
        return (0 until arr.length()).mapNotNull { i ->
            runCatching {
                val o = arr.getJSONObject(i)
                Timer(o.getInt("id"), o.getString("label"), o.getLong("end"), o.getInt("duration"), o.optBoolean("ringing"),
                    o.optLong("rang"), o.optInt("rings"))
            }.getOrNull()
        }
    }

    // Timers change on three threads (the connection sets them, the alarm rings them, the screen
    // stops them), each through its own Timers: every change reads and writes the list under this
    // one lock, or two at once would lose a timer.
    private fun change(edit: (List<Timer>) -> List<Timer>) {
        synchronized(LOCK) { save(edit(all())) }
        Glance.refresh(context)   // the watch face's countdown and the tile follow every change
    }

    /** Never one used before: an old alarm or notification can't be taken for a new timer's. */
    private fun newId(): Int = synchronized(LOCK) {
        val id = maxOf(prefs.getInt("last_id", 0), all().maxOfOrNull { it.id } ?: 0) % 1_000_000 + 1
        prefs.edit().putInt("last_id", id).commit()
        id
    }

    private fun save(list: List<Timer>) {
        val arr = JSONArray()
        list.forEach {
            arr.put(JSONObject().put("id", it.id).put("label", it.label).put("end", it.endMs)
                .put("duration", it.durationS).put("ringing", it.ringing).put("rang", it.rangMs).put("rings", it.rings))
        }
        prefs.edit().putString("list", arr.toString()).commit()   // on disk before anyone is told it is set
    }

    fun toolList(): JSONArray = JSONArray()
        .put(JSONObject().put("name", "self.timer.set").put("description", "Start a timer on the watch."))
        .put(JSONObject().put("name", "self.timer.cancel").put("description", "Cancel a timer by label, by the id its set gave, or all."))
        .put(JSONObject().put("name", "self.timer.list").put("description", "The watch's timers."))

    /** A tool call from the server; null for a tool the watch doesn't have. */
    fun call(name: String, args: JSONObject): JSONObject? = when (name) {
        "self.timer.set" -> {
            val seconds = args.getInt("seconds").coerceAtMost(24 * 3600)   // none at all was a timer of a second
            require(seconds > 0) { "no time" }
            val label = args.optString("label")
            val t = Timer(newId(), label, System.currentTimeMillis() + seconds * 1000L, seconds, false)
            change { it + t }
            schedule(t)
            JSONObject().put("timers", all().size).put("id", t.id)   // (for "cancel that": which one it was)
        }
        "self.timer.cancel" -> {
            // By whole words, and one: "cancel B" took "western blot" and "Bradford" along with "plate B". One
            // that is buzzing is the one that is meant.
            val want = words(args.optString("label"))
            val list = all()
            val fits = if (want.isEmpty()) list else list.filter { words(it.label) == want }
                .ifEmpty { list.filter { has(words(it.label), want) || has(want, words(it.label)) } }
            // "Cancel that", right after one was set: the server knows which, by the id "set" gave it. Two of one length
            // have one name, and by that the first went while the one just set ran on (2026-12-22). That one or none: if
            // it is gone already, the other of its name isn't what they meant.
            val id = args.optInt("id")   // (0: not said, and never a timer's)
            val chosen = when {
                args.optBoolean("all") -> list
                fits.any { it.buzzing() } -> fits.filter { it.buzzing() }
                id != 0 -> list.filter { it.id == id }
                fits.size == 1 -> fits
                want.isNotEmpty() && fits.distinctBy { words(it.label) }.size == 1 -> listOf(fits.minBy { it.endMs })   // both "5 minute"
                else -> emptyList()
            }
            val ambiguous = id == 0 && chosen.isEmpty() && fits.size > 1
            chosen.forEach { dismiss(it.id) }
            JSONObject().put("cancelled", json(chosen)).put("timers", json(all())).put("ambiguous", ambiguous)
        }
        "self.timer.list" -> JSONObject().put("timers", json(all()))
        else -> null
    }

    private fun words(s: String) = Regex("[\\p{L}\\p{N}]+").findAll(s.lowercase()).map { it.value }.toList()
    private fun has(all: List<String>, some: List<String>) = some.isNotEmpty() && all.windowed(some.size).any { it == some }
    private fun Timer.buzzing() = ringing && System.currentTimeMillis() - rangMs in 0 until Alert.LASTS_MS

    /** One is buzzing now: no other vibration may take its place. */
    fun ringing(): Boolean = all().any { it.buzzing() }

    private fun json(list: List<Timer>): JSONArray {
        val now = System.currentTimeMillis()
        val arr = JSONArray()
        list.forEach {
            arr.put(JSONObject().put("id", it.id).put("label", it.label)
                .put("remaining", ((it.endMs - now) / 1000).coerceAtLeast(0))
                .put("duration", it.durationS).put("ringing", it.ringing).put("snoozed", false))
        }
        return arr
    }

    private fun pending(id: Int): PendingIntent = PendingIntent.getBroadcast(
        context, id, Intent(context, TimerReceiver::class.java).putExtra("id", id),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

    private fun schedule(t: Timer, at: Long = t.endMs) {
        val am = context.getSystemService(AlarmManager::class.java)
        val show = PendingIntent.getActivity(context, 0, Intent(context, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE)
        if (Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()) {
            am.setAlarmClock(AlarmManager.AlarmClockInfo(at, show), pending(t.id))
        } else {
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pending(t.id))   // late beats never
        }
    }

    /** Every timer that is ringing goes quiet and is forgotten. True if one was still buzzing (so the
     *  tap was for it): a tap an hour after one went off is meant for Puck. */
    fun dismissRinging(): Boolean {
        val buzzed = ringing()
        all().filter { it.ringing }.forEach { dismiss(it.id) }
        return buzzed
    }

    /** The alarm went off: the timer, now ringing. Null if it was cancelled, or rings already. Not dismissed, it
     *  goes off again: one buzz of 90 seconds under a glove, or on a desk, was all there ever was. */
    fun ring(id: Int): Timer? = synchronized(LOCK) {
        val t = all().firstOrNull { it.id == id && !it.buzzing() } ?: return null
        val now = System.currentTimeMillis()
        val rung = t.copy(ringing = true, rangMs = now, rings = t.rings + 1)
        change { list -> list.map { if (it.id == id) rung else it } }
        if (rung.rings < RINGS) schedule(rung, now + AGAIN_MS)
        t
    }

    /** Every timer's alarm, asked for again. Android forgets alarms when the watch restarts (it
     *  restarts by itself for updates) or the app is force-stopped: the timer stayed on the watch
     *  face and never rang. One whose time passed meanwhile rings now, and says how late it is.
     *  [rebooted]: or updated. One cut off in the middle of its rings rings again; one that rang itself out hours
     *  ago doesn't (it did, at night, when the watch restarted for an update), nor one that has had all its
     *  RINGS (an update soon after the fourth gave it a fifth: audit, 2026-12-19). */
    fun restore(rebooted: Boolean) {
        val now = System.currentTimeMillis()
        if (rebooted) change { list ->
            list.filter { !it.ringing || it.rings < RINGS && now - it.rangMs < RINGS * AGAIN_MS }.map { it.copy(ringing = false) }
        }
        all().forEach {
            if (!it.ringing) schedule(it)
            else if (it.rings < RINGS && it.rangMs + AGAIN_MS > now) schedule(it, it.rangMs + AGAIN_MS)
        }
    }

    /** Off and forgotten: cancelled before it went off, or dismissed while ringing. */
    fun dismiss(id: Int) {
        context.getSystemService(AlarmManager::class.java).cancel(pending(id))
        change { list -> list.filter { it.id != id } }
        context.getSystemService(NotificationManager::class.java).cancel(NOTIFICATIONS + id)
        if (!ringing()) Alert.stop(context)
    }

    companion object {
        private val LENGTH = Regex("""(?!1 )\d+ (?:second|minute|hour)""")
        /** The name of one that is over: "gel"; and of one without a name, which Puck calls after its length ("the 10 minute timer"), "10 minutes". */
        fun over(label: String) = if (LENGTH.matches(label)) label + "s" else label
        /** What the screen says of these that are over: "gel, 10 minutes done". */
        fun done(labels: List<String>) = labels.joinToString(", ", postfix = " done") { over(it).ifEmpty { "Timer" } }

        private val LOCK = Any()
        const val RINGS = 4
        const val AGAIN_MS = 3 * 60_000L
        const val NOTIFICATIONS = 1000   // a timer's notification id is this + its id (7 is PuckService's)
    }
}

/** The watch restarted, or Puck was updated: the alarms and the background readings, set up again, and Puck itself if
 *  it was on (its printer alerts). After an update that it put in itself, its screen is back too, as it was (Updates). */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        Timers(context).restore(rebooted = true)   // an update ends the buzzing too
        PuckService.cameBack(context)
        if (intent.action == Intent.ACTION_MY_PACKAGE_REPLACED) Updates.cameBack(context)
        val done = goAsync()   // Health Services answers in its own time: stay alive until it has
        Thread {
            runCatching { Body.register(context.applicationContext)?.get(8, java.util.concurrent.TimeUnit.SECONDS) }
                .onFailure { android.util.Log.w("PuckBoot", "background readings not set up: $it") }
            done.finish()
        }.start()
    }
}

/** A timer went off: vibrate, and put the alert on the screen (over the lock screen). */
class TimerReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getIntExtra("id", -1)
        val timers = Timers(context)
        val t = timers.ring(id) ?: return
        val lateMin = (System.currentTimeMillis() - t.endMs) / 60_000
        Alert.start(context)
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("timers", "Timers", NotificationManager.IMPORTANCE_HIGH))
        val open = PendingIntent.getActivity(context, id,
            Intent(context, AlarmActivity::class.java).putExtra("id", id).putExtra("label", t.label)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_USER_ACTION),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        // Stop from wherever the alert is seen: its own button, a swipe, or the full-screen alert.
        val stop = PendingIntent.getBroadcast(context, 10000 + id,
            Intent(context, TimerStopReceiver::class.java).putExtra("id", id),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(context, "timers")
            .setSmallIcon(R.drawable.ic_puck)
            .setContentTitle(t.done)
            .setContentText(if (t.rings > 0) "$lateMin min ago. Flick your wrist, or tap Stop"
                else if (lateMin >= 1) "$lateMin min ago, while the watch was off" else "Flick your wrist, or tap Stop")
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setFullScreenIntent(open, true)
            .setContentIntent(open)
            .addAction(0, "Stop", stop)
            .setDeleteIntent(stop)
            .build()
        nm.notify(Timers.NOTIFICATIONS + id, n)
        // With the screen on, Android shows a full-screen intent as a heads-up instead (the Stop button one tap
        // deeper): bring the alert up directly, over another app too, as the watch's own timers come. (Android lets it
        // while Puck is in front, and with the "display over other apps" permission always: tools/watch-install.)
        // Not over a question or an answer, which it ended: there a tap or a flick stops the buzzing, and the
        // timer is at the top of the screen. Nor over the red button's face, which says it too; nor over a call.
        if (!MainActivity.talking() && !MainActivity.red() && (MainActivity.inFront() || !onACall(context))) runCatching { context.startActivity(Intent(context, AlarmActivity::class.java).putExtra("id", id)
            .putExtra("label", t.label).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_USER_ACTION)) }
    }
}

/** Stop, from the notification's button or a swipe. */
class TimerStopReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        Timers(context).dismiss(intent.getIntExtra("id", -1))   // another may be ringing on
    }
}

/** The vibration of a timer that went off: until dismissed, or 90 seconds at most. */
object Alert {
    const val LASTS_MS = 95_000L

    /** When the last ringing was stopped: the flick that did it mustn't turn a protocol's page as well. */
    @Volatile var quietedAt = 0L; private set
    private var wrist: Wrist? = null   // while it rings, a flick of the wrist stops it: hands in gloves

    // Always through the application's context. Android only lets a vibration be cancelled by the
    // same context's vibrator that started it: the alarm (a receiver) started it, the screen's Stop
    // (an activity) cancelled it through its own, and the watch went on buzzing for 90 seconds.
    private fun vibrator(context: Context): Vibrator = context.applicationContext.let { app ->
        if (Build.VERSION.SDK_INT >= 31) app.getSystemService(VibratorManager::class.java).defaultVibrator
        else @Suppress("DEPRECATION") app.getSystemService(Vibrator::class.java)
    }

    fun start(context: Context) {
        val since = android.os.SystemClock.uptimeMillis()
        synchronized(this) {
            wrist?.stop()
            wrist = Wrist(context.applicationContext, "the timer", LASTS_MS) {
                // Not in the first moment: the arm may just then be doing what a flick looks like.
                if (android.os.SystemClock.uptimeMillis() - since > 1500) Timers(context.applicationContext).dismissRinging()
            }.also { it.start() }
        }
        // Three long pulses and a pause, 27 times over (~90 s), then it ends by itself: one finite
        // pattern handed to the system, not a loop the app must remember to stop. (The first build
        // repeated forever with its stop on a timer in the app: a killed app buzzed until cancelled.)
        val pattern = longArrayOf(0) + rings(CYCLES)
        ringsUntil = since + pattern.sum()
        // As an alarm: Android drops a vibration that doesn't say what it is for when the app isn't
        // on the screen, so a timer left running after Puck was stopped went off without a buzz.
        val effect = VibrationEffect.createWaveform(pattern, -1)
        if (Build.VERSION.SDK_INT >= 33) {
            vibrator(context).vibrate(effect, VibrationAttributes.createForUsage(VibrationAttributes.USAGE_ALARM))
        } else {
            @Suppress("DEPRECATION")
            vibrator(context).vibrate(effect, AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).build())
        }
    }

    /** One, hardly there: the microphone is on. */
    fun tick(context: Context) = vibrator(context).vibrate(VibrationEffect.createOneShot(25, 120))

    /** Two short ones: felt, but nothing moved. */
    fun nudge(context: Context) = vibrator(context).vibrate(VibrationEffect.createWaveform(longArrayOf(0, 40, 90, 40), -1))

    private const val RED_NOTE = 401   // (PrinterAlert.NOTIFICATION is the one before it)

    private val CYCLE = longArrayOf(500, 300, 500, 300, 500, 1200)
    private const val CYCLES = 27
    @Volatile private var ringsUntil = 0L   // (uptime) a timer's buzzing ends by itself then
    private fun rings(cycles: Int) = LongArray(cycles * CYCLE.size) { CYCLE[it % CYCLE.size] }

    /** The red button's knock, as a vibration is written down: off, on, off, on. With a timer that has [ringsMs] to go, the
     *  rest of that after it: there is one vibration at a time, and a new one ends the last. (The button kept quiet instead,
     *  for up to 95 s, and whoever pressed it felt nothing of what became of it: a review, 2026-12-25.) */
    internal fun knock(what: RedButton.Felt, ringsMs: Long): LongArray {
        val its = when (what) {
            RedButton.Felt.Pressed -> longArrayOf(0, 70)
            RedButton.Felt.Stands -> longArrayOf(0, 60, 110, 60)
            RedButton.Felt.Trouble -> longArrayOf(0, 350, 120, 350, 120, 350)
        }
        val left = (ringsMs / CYCLE.sum()).coerceIn(0, CYCLES.toLong()).toInt()
        return if (left == 0) its else its + 900L + rings(left)
    }

    /** The red button (RedButton): one hard knock, the touch was felt; two lighter ones, everything stands still; and a
     *  long, rough one: a machine has to be stopped by hand. As an alarm, so that it is felt with the wrist down too. What the
     *  trouble is ([words]) stands on Puck's screen; unless that is [seen], in a notification. */
    fun red(context: Context, what: RedButton.Felt, words: String, seen: Boolean) {
        val nm = context.getSystemService(NotificationManager::class.java)
        if (what != RedButton.Felt.Trouble) runCatching { nm.cancel(RED_NOTE) }
        else if (words.isNotEmpty() && !seen) runCatching {
            nm.createNotificationChannel(NotificationChannel("red_button", "The red button", NotificationManager.IMPORTANCE_HIGH))
            nm.notify(RED_NOTE, Notification.Builder(context, "red_button").setSmallIcon(R.drawable.ic_puck)
                .setContentTitle("The machines").setContentText(words).setStyle(Notification.BigTextStyle().bigText(words))
                .setCategory(Notification.CATEGORY_ALARM).setAutoCancel(true).setTimeoutAfter(10 * 60_000L)
                .setContentIntent(PendingIntent.getActivity(context, RED_NOTE, Intent(context, MainActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)).build())
        }.onFailure { android.util.Log.w("PuckRed", "no notification: $it") }
        val times = knock(what, if (Timers(context).ringing()) ringsUntil - android.os.SystemClock.uptimeMillis() else 0L)
        val strengths = IntArray(times.size) { if (it % 2 == 0) 0 else if (it == 1 && what == RedButton.Felt.Pressed) 255 else VibrationEffect.DEFAULT_AMPLITUDE }
        val effect = VibrationEffect.createWaveform(times, strengths, -1)
        if (Build.VERSION.SDK_INT >= 33) vibrator(context).vibrate(effect, VibrationAttributes.createForUsage(VibrationAttributes.USAGE_ALARM))
        else @Suppress("DEPRECATION")
            vibrator(context).vibrate(effect, AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).build())
    }

    fun stop(context: Context) {
        synchronized(this) { if (wrist != null) quietedAt = android.os.SystemClock.uptimeMillis(); wrist?.stop(); wrist = null }
        vibrator(context).cancel()
    }
}

/** Full screen when a timer is done: its name, big, and one button. A second timer going off while it
 *  is up joins it (there is one alert screen), and Stop stops everything that is ringing. */
class AlarmActivity : ComponentActivity() {
    private val names = mutableStateOf("")
    private val froze = mutableStateOf(false)   // the red button was pressed here, and Puck's own screen is on its way
    /** For the red button only: how to reach Puck. */
    private val puck by lazy { PuckClient(applicationContext) }

    private fun show() {
        val ringing = Timers(this).all().filter { it.ringing }.map { it.label }
        names.value = Timers.done(ringing.ifEmpty { listOf(intent.getStringExtra("label").orEmpty()) })
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        show()
    }

    // Swiped away: that is Stop. Left by the crown: quiet, as any alarm, but it isn't forgotten (this may also
    // be another app coming up by itself, the charger's) and goes off again. It buzzed on over the watch face.
    override fun onPause() {
        if (isFinishing) Timers(this).dismissRinging()
        super.onPause()
    }

    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        Alert.stop(this)
    }

    override fun onStart() { super.onStart(); up = true }
    override fun onStop() { up = false; super.onStop() }

    companion object {
        /** On the screen now, over whatever was: Puck, maybe, in the middle of a word (MainActivity.unseen). */
        @Volatile var up = false
            private set
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        show()
        // Blackout mode: a timer set in a room kept dark rings in it. Amber, at the watch's own brightness and
        // with the screen switched on for it, this was the brightest thing Puck ever did there (found in review,
        // 2026-12-19, before blackout mode went out). Red only and as dim as Puck's own screen, like the rest.
        val blackout = Device.blackoutOn(this)
        if (blackout) window.attributes = window.attributes.apply { screenBrightness = Device.darkLevel(this@AlarmActivity) / 100f }
        val freezes = RedButton.has(getSharedPreferences("puck", Context.MODE_PRIVATE))
        // (made before it is pressed, with a connection to Puck: that is what takes the time)
        if (freezes) kotlin.concurrent.thread { runCatching { puck.red.glance() } }
        setContent {
            androidx.compose.foundation.layout.Box(Modifier.fillMaxSize().redOnly(blackout), contentAlignment = Alignment.Center) {
            // (higher, and Stop a little narrower, beside the red button: a glove that means the one mustn't land on the other)
            Column(Modifier.fillMaxSize().padding(start = 16.dp, end = 16.dp, top = 16.dp, bottom = if (freezes) 52.dp else 16.dp),
                verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
                // (On a watch that was just waking up it took four seconds until that was there, and this stood as if nothing
                // had been pressed.)
                if (froze.value) {
                    Text("Freezing", color = Color.White, fontSize = 20.sp)
                    return@Column
                }
                Text(names.value, color = Color(0xFFFFB547), fontSize = 20.sp,
                    textAlign = TextAlign.Center, maxLines = if (freezes) 3 else 4)
                Text("or flick your wrist", color = Color(0xFF9DB0AA), fontSize = 12.sp)
                androidx.compose.runtime.LaunchedEffect(Unit) {   // a flick stopped it: nothing left to show
                    while (Timers(this@AlarmActivity).all().any { it.ringing }) kotlinx.coroutines.delay(400)
                    finish()
                }
                Button(onClick = {
                    val timers = Timers(this@AlarmActivity)
                    timers.dismissRinging()
                    timers.dismiss(intent.getIntExtra("id", -1))
                    finish()
                },
                    modifier = Modifier.padding(top = 12.dp).size(width = if (freezes) 112.dp else 120.dp, height = 52.dp),   // for a glove
                    colors = ButtonDefaults.buttonColors(backgroundColor = Color(0xFFFFB547))) {
                    Text("Stop", color = Color.Black)
                }
            }
            // The red button is here too, on every screen of Puck's. The stop goes out from here, at once; Puck's own screen
            // comes up for what becomes of it. (Its timer has been seen: it is on this screen.)
            if (freezes) RedSpotButton {
                val made = runCatching { puck.red.ahead() }.getOrDefault("")   // (then that one sends it)
                startActivity(Intent(this@AlarmActivity, MainActivity::class.java).putExtra(MainActivity.EXTRA_FREEZE, true)
                    .putExtra(MainActivity.EXTRA_PRESS, made).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP))
                froze.value = true
                Timers(this@AlarmActivity).dismissRinging()
                finish()
            }
            }
        }
    }
}
