package net.puck.watch

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.wear.ongoing.OngoingActivity
import androidx.wear.ongoing.Status
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.selects.onTimeout
import kotlinx.coroutines.selects.select

/**
 * The printer alerts' check, woken by an alarm (PuckService.watch). While a print is on, by an exact one that Android lets
 * through in doze ("allow while idle"; deep in doze it spaces them out, at most one every few minutes, and that is
 * accepted). Otherwise by a slow one that Android may run late, with others: it is set all night long. No wake lock is held
 * between checks: only from the alarm (PrinterCheck) until its check is done.
 */
class PrinterWake(private val context: Context) {
    private val alarms get() = context.getSystemService(android.app.AlarmManager::class.java)
    private fun pending() = PendingIntent.getBroadcast(context, CODE, Intent(context, PrinterCheck::class.java),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

    /** The next check in [inMs], by the clock that runs in sleep too (each call takes the last one's place). If not [exact], by
     *  then at the latest, when it suits the watch: Android puts such an alarm off for up to three quarters of the time it was
     *  set for (AlarmManagerService, maxTriggerTime), and with nothing else to wake up for it does. So it is set for sooner. */
    fun at(inMs: Long, exact: Boolean) {
        val at = android.os.SystemClock.elapsedRealtime() + if (exact) inMs else inMs * 4 / 7
        runCatching {
            val am = alarms
            if (exact && (Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms())) {
                am.setExactAndAllowWhileIdle(android.app.AlarmManager.ELAPSED_REALTIME_WAKEUP, at, pending())
            } else {
                am.setAndAllowWhileIdle(android.app.AlarmManager.ELAPSED_REALTIME_WAKEUP, at, pending())   // late beats never
            }
        }.onFailure { android.util.Log.w("PuckService", "no alarm for the printer check: $it") }
    }

    fun off() { runCatching { alarms.cancel(pending()) } }

    private companion object { const val CODE = 401 }
}

/** The printer check's alarm went off: the watch is kept awake (for WAKE_MS at most) until the check has been made. */
class PrinterCheck : android.content.BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val lock = context.getSystemService(android.os.PowerManager::class.java)
            .newWakeLock(android.os.PowerManager.PARTIAL_WAKE_LOCK, "puck:printer check")
        lock.acquire(WAKE_MS)
        PuckService.checkNow { runCatching { if (lock.isHeld) lock.release() } }
    }

    private companion object { const val WAKE_MS = 30_000L }   // the check's own limit is 10 s
}

/**
 * Puck stays on the watch until it is stopped: an "ongoing activity" (Puck's icon on the watch
 * face, one tap back) held by this foreground service, which does next to nothing while idle (no mic,
 * no Wi-Fi until a tap): the printer alerts' check (watchPrinters), over whatever network is up,
 * every 20 s while a print is on and every 5 minutes otherwise, as the server says (while the watch sleeps, about every
 * quarter of an hour); and the way to Puck for the next tap, as the wrist comes up ([Ready]).
 * Stop: the notification's Stop, or a long press on Puck's screen.
 */
class PuckService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopEverything(this)
            return START_NOT_STICKY
        }
        val asked = note
        if (asked != null && (intent?.action == ACTION_MIC_ON || intent?.action == ACTION_MIC_OFF)) {
            foreground(asked, microphone = intent.action == ACTION_MIC_ON)
            return START_STICKY
        }
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Puck", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, 1, Intent(this, PuckService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE)
        val builder = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_puck)
            .setContentTitle("Puck")
            .setContentText("Tap to talk")
            .setContentIntent(open)
            .addAction(0, "Stop", stop)
            .setOngoing(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
        OngoingActivity.Builder(applicationContext, NOTIFICATION_ID, builder)
            .setStaticIcon(R.drawable.ic_puck)
            .setTouchIntent(open)
            .setStatus(Status.Builder().addTemplate("Puck").build())
            .build()
            .apply(applicationContext)
        note = builder.build().also { foreground(it, microphone = false) }
        running = true
        if (watching?.isActive != true) takeOn(applicationContext)
        if (watching?.isActive != true) watching = scope.launch {
            PrinterAlert.again(applicationContext)
            val client = PuckClient(applicationContext, updates = Updates.of(applicationContext)).also { asks = it }
            try {
                watchPrinters(client, { PrinterAlert.raise(applicationContext, it) }, PrinterWake(applicationContext))
            } finally {
                if (asks === client) asks = null
            }
        }
        UpdateJob.plan(applicationContext)
        return START_STICKY
    }

    /** What the service runs (the printer alerts' check). Anything thrown in it is logged here: with no handler, a
     *  fault in the background took the whole app down, screen and all (review, 2026-12-21). (Internal: tests.) */
    internal val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default + CoroutineExceptionHandler { _, e ->
        android.util.Log.e("PuckService", "unexpected, in the background", e)
    })
    private var watching: Job? = null

    private var note: android.app.Notification? = null

    private fun foreground(n: android.app.Notification, microphone: Boolean) {
        if (Build.VERSION.SDK_INT < 34) return startForeground(NOTIFICATION_ID, n)
        val idle = ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
        try {
            startForeground(NOTIFICATION_ID, n, if (microphone) idle or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else idle)
        } catch (e: SecurityException) {   // Puck isn't on the screen any more
            android.util.Log.w("PuckService", "no microphone for the service: $e")
            startForeground(NOTIFICATION_ID, n, idle)
        }
    }

    override fun onDestroy() {
        running = false
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL = "puck"
        private const val NOTIFICATION_ID = 7
        const val ACTION_STOP = "net.puck.watch.STOP"
        const val ACTION_FINISH = "net.puck.watch.FINISH"
        private const val ACTION_MIC_ON = "net.puck.watch.MIC_ON"
        private const val ACTION_MIC_OFF = "net.puck.watch.MIC_OFF"
        @Volatile private var running = false
        /** What asks Puck in the background, while the service runs. */
        @Volatile private var asks: PuckClient? = null

        /** The way to Puck for the next tap ([Ready]): got ready by the service's client, taken by Puck's screen's. */
        internal val ready = Ready()

        /**
         * A tap to talk may come now: the wrist has come up (PuckTile), or Puck is there on the lit screen and nobody talks
         * (MainActivity). The way for it is got ready, if it is time for another ([Ready.look]). Not on a dark watch, or a locked
         * one (a tap then asks for the watch to be unlocked first), nor on one that saves its battery: each is up to 10 kB over
         * the phone. False: nobody is there yet who could do it (the service is only starting, or Puck is off).
         */
        internal fun tapMayCome(context: Context): Boolean {
            val app = context.applicationContext
            val by = asks ?: return false
            by.getReady(ready) {
                val power = app.getSystemService(android.os.PowerManager::class.java)
                asks === by && power.isInteractive && !savesBattery(app, power) && !MainActivity.engaged() &&
                    app.getSystemService(android.app.KeyguardManager::class.java)?.isKeyguardLocked != true
            }
            return true
        }

        /** Battery Saver is on: by hand, or by itself at 15 %. On Wear OS 7 that is a mode of the watch's own, which Android's
         *  isPowerSaveMode knows nothing of; an app may read it from the settings (tried on a virtual watch with 7.1,
         *  2026-12-27: 0 and 1). Where there is no such setting, or it may not be read, Android's word counts. */
        private fun savesBattery(context: Context, power: android.os.PowerManager) = power.isPowerSaveMode ||
            runCatching { android.provider.Settings.Global.getInt(context.contentResolver, "battery_saver_mode", 0) != 0 }.getOrDefault(false)

        /** Asked for by askSoon, taken by watchPrinters. (Internal: the tests see what was asked.) */
        internal val soon = kotlinx.coroutines.channels.Channel<Unit>(kotlinx.coroutines.channels.Channel.CONFLATED)

        /** The printer alerts' check (PrinterAlert), for as long as the service runs: asked of the server's way from away
         *  through [client] (PuckClient.alerts), as often as it says -- every 20 s while a print is on, every 5 minutes
         *  otherwise; with alerts off there, every half hour, in case they come on. What it says is [raise]d. [wake]:
         *  the alarm that keeps the pace while a print is on, in doze too, and a slow one otherwise. [secondMs]: how long a
         *  second is (less in a test). */
        internal suspend fun watchPrinters(client: PuckClient, raise: (List<ServerCheck.Note>) -> Unit, wake: PrinterWake? = null,
                                           secondMs: Long = 1000L) {
            try {
                watch({ client.alerts() }, raise, wake, secondMs)
            } finally {
                // Its client goes with it. Left open, it stayed registered with Android (it watches which speaker is
                // there), one more each time Puck was opened again after being stopped (review, 2026-12-21).
                client.close()
            }
        }

        /** The loop itself, with what it asks ([ask]: what to say, and when to ask again, in seconds) given to it. */
        @OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
        internal suspend fun watch(ask: suspend () -> Pair<List<ServerCheck.Note>, Int>, raise: (List<ServerCheck.Note>) -> Unit,
                                   wake: PrinterWake? = null, secondMs: Long = 1000L) {
            try {
                var waitS = 30
                var armed = false
                var failed = 0   // checks in a row that couldn't be made
                while (true) {
                    // The time comes; or soon after a conversation ends (a print may just have been started, and its
                    // first minutes are when it fails -- the server's answer then says 20 s, where the last one may have
                    // said 5 minutes); or the alarm goes off (PrinterCheck), which holds the watch awake until the check
                    // is done. (With the alarm set the wait is only in case it never comes.)
                    val woke: Any? = select {
                        soon.onReceive { SOON }
                        now.onReceive { it }
                        onTimeout((waitS + if (armed) 5 else 0) * secondMs) { null }
                    }
                    if (woke === SOON) delay(5 * secondMs)
                    @Suppress("UNCHECKED_CAST") val letGo = woke as? () -> Unit
                    try {
                        val (notes, every) = try {
                            ask()
                        } catch (e: Exception) {
                            // Only the service's own end ends this. A server that takes the connection and doesn't answer
                            // comes out of ServerCheck's time limit as a CancellationException, and passed on as one it
                            // ended the check for good, without a word: no printer alerts until Puck's screen was made
                            // again (review, 2026-12-21).
                            currentCoroutineContext().ensureActive()
                            android.util.Log.i("PuckService", "printer alerts: couldn't ask ($e)")
                            emptyList<ServerCheck.Note>() to -1
                        }
                        waitS = when {
                            every > 0 -> every.coerceIn(10, 3600)
                            every == 0 -> 1800
                            else -> 120   // (no network, or no answer: soon again)
                        }
                        // While a print is on, the next check comes by an alarm: a coroutine's wait stops while the
                        // watch sleeps, and the 20 s were minutes, or the next raise of the wrist (review, 2026-12-21).
                        // A check that couldn't be made (-1: the box restarting for a deploy or a fix, Funnel not
                        // answering in time, no network) says nothing of the print: one that was on is still taken to
                        // be, and the next check, in two minutes, comes by an alarm too. Cancelled at the first failure,
                        // the pace in doze was gone for the rest of the print (second review, 2026-12-21). But not for
                        // ever: after MOST_FAILED in a row (no network for the night, say) only the slow one, until a
                        // check is answered again (the decision, 2026-12-21; the slow one with it, 2026-12-22).
                        failed = if (every < 0) failed + 1 else 0
                        armed = wake != null && (every in 1..PRINTING_S || every < 0 && armed && failed < MOST_FAILED)
                        // With no print on, or the alerts off, a slow one: with none at all, a print started at the
                        // printer, which tells the watch nothing, or alerts switched on again, waited for whatever woke
                        // the watch next (2026-12-22). Never an exact one: it is there round the clock, and late does no
                        // harm (the server keeps an alert for as long as it is so).
                        if (armed) wake?.at(waitS * secondMs, exact = true) else wake?.at(maxOf(waitS, SLOW_S) * secondMs, exact = false)
                        if (notes.isNotEmpty()) raise(notes)
                    } finally {
                        letGo?.invoke()   // (the watch may sleep again)
                    }
                }
            } finally {
                wake?.off()
            }
        }

        /** The alarm went off (PrinterCheck): the check now. [letGo] lets the watch sleep again, once it is done. */
        internal fun checkNow(letGo: () -> Unit) { if (now.trySend(letGo).isFailure) letGo() }
        /** (Internal: the tests wake it as the alarm does.) */
        internal val now = kotlinx.coroutines.channels.Channel<() -> Unit>(kotlinx.coroutines.channels.Channel.CONFLATED)
        private val SOON = Any()
        /** The server's pace, in seconds, at or under which a print is on (machines/alerts.py: 20 then, 300 otherwise). */
        const val PRINTING_S = 60
        /** Checks in a row that couldn't be made, after which only the slow alarm is set (until one is answered). */
        const val MOST_FAILED = 5
        /** The slow alarm's pace, in seconds, but for the server's own when that is slower still (alerts off). */
        const val SLOW_S = 900

        /** A conversation ended: the printer alerts' check comes soon, not at its next turn. */
        fun askSoon() { soon.trySend(Unit) }

        /** While a question is being asked the service says it uses the microphone: without it Android hands an
         *  app silence as soon as the screen is off, and a lowered wrist is in the middle of many questions. And
         *  until its answer is over: the turn may be theirs again after it (PuckClient.stopMic). */
        fun microphone(context: Context, on: Boolean) {
            if (!running) return
            runCatching { context.startService(Intent(context, PuckService::class.java).setAction(if (on) ACTION_MIC_ON else ACTION_MIC_OFF)) }
                .onFailure { android.util.Log.w("PuckService", "$it") }
        }

        /** Puck on, until the user stops it: kept, so that it comes back after the watch restarts or Puck is updated. */
        fun start(context: Context) {
            on(context, true)
            context.startForegroundService(Intent(context, PuckService::class.java))
            // On its way: what is asked of it from now on (microphone) reaches it after this. Said only once it was up, the
            // question that opened Puck, from the tile, had no microphone with the wrist lowered: it begins in the same
            // moment, before Android has started the service (2026-12-22).
            running = true
        }

        /** Puck off: the service, its icon on the watch face, and the screen. Until it is opened again, also across a
         *  restart. */
        fun stopEverything(context: Context) {
            on(context, false)
            Updates.of(context).off()
            running = false   // (first: the screen, closing, could start it again to say the microphone is off)
            asks = null
            ready.drop()
            context.stopService(Intent(context, PuckService::class.java))
            context.sendBroadcast(Intent(ACTION_FINISH).setPackage(context.packageName))
        }

        /**
         * The watch restarted, or Puck was updated (BootReceiver): Puck comes back if it was on, as the user left it. Gone
         * until it was opened again, there were no printer alerts after every restart and every update (review,
         * 2026-12-21). Allowed from those two broadcasts (Android's exemptions from the limits on starting a foreground
         * service from the background); and Android 14/15 forbid only other types from BOOT_COMPLETED (camera, data sync,
         * media, phone call, microphone): this one starts as specialUse, and takes the microphone only from the screen.
         */
        fun cameBack(context: Context) {
            if (!isOn(context)) return
            runCatching { context.startForegroundService(Intent(context, PuckService::class.java)) }
                .onFailure { android.util.Log.w("PuckService", "not back after the restart: $it") }
        }

        /** The red button was pressed, and the app stopped before Puck had answered (RedButton.cutOff): the number of that press. */
        fun pressed(context: Context): String {
            val lives = android.os.SystemClock.elapsedRealtime() - android.os.Process.getStartElapsedRealtime()
            return RedButton.cutOff(context.getSharedPreferences(PREFS, Context.MODE_PRIVATE), before = System.currentTimeMillis() - lives)
        }
        /** ...and it goes out again at once, whatever comes up. What becomes of it is on Puck's screen, if that may come up by
         *  itself (Updates.cameBack); else it is felt, and stands in a notification. */
        private fun takeOn(context: Context) {
            val press = pressed(context)
            if (press.isEmpty()) return
            android.util.Log.w("PuckService", "the red button was pressed as the app was stopped: it goes out again")
            val red = PuckClient(context).red
            if (!android.provider.Settings.canDrawOverlays(context)) return red.press(press)
            red.ahead(press)
            runCatching {
                context.startActivity(Intent(context, MainActivity::class.java).putExtra(MainActivity.EXTRA_FREEZE, true).putExtra(MainActivity.EXTRA_PRESS, press)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_NO_USER_ACTION))
            }.onFailure { red.press(press) }
        }

        /** Puck was started, and not stopped by the user since. */
        fun isOn(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(ON, false)
        private fun on(context: Context, on: Boolean) =
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(ON, on).apply()
        private const val PREFS = "puck"
        private const val ON = "service_on"
    }
}
