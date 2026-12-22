package net.puck.watch

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.os.Build
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.util.Log

/**
 * A printer that needs you, or finished (the server's machines/alerts.py), found by the service's background check
 * (PuckService). Felt first, like an alarm; then up over whatever the watch shows (a full-screen notification, as a
 * timer's: where Android shows it as a heads-up instead, the text is in it), and said by Puck in a conversation
 * opened for it, so "pause the Prusa" can be the answer. With Puck's screen up already it goes straight there, and
 * with a conversation open, into that one (PuckClient.alerted).
 *
 * Asked for on 2026-12-21: an alert that interrupts whatever Puck is doing and says the warning out loud.
 */
object PrinterAlert {
    private const val TAG = "PrinterAlert"
    private const val CHANNEL = "printer_alerts"
    const val NOTIFICATION = 400
    /** How long an alert is worth saying: the server forgets one 10 minutes after making it (machines/alerts.py,
     *  KEEP_S), and its notification goes then too. */
    const val KEEP_MS = 10 * 60_000L
    private const val WAITING = "printer_alerts"   // (preferences: what waits outlives the app being stopped)
    /** The alerts a notification showed, in what Android sends when it is swiped away (PrinterAlertDismissed). */
    const val SHOWN = "shown"
    private val LOCK = Any()

    /** An alert raised and not yet said. [atMs]: when the server made it, by this watch's clock. */
    data class Waiting(val id: Int, val text: String, val atMs: Long)

    /** Never throws: it runs in the service's background check, where anything thrown took the whole app down (a
     *  notification the system refuses, a vibrator that isn't there: review, 2026-12-21). What goes wrong is logged.
     *
     *  Every alert not yet said is kept with these, and the notification shows them all: one notification, each new one
     *  in the place of the last, took the last one's alerts with it, unopened and never said (the server had given them
     *  to this watch already: review, 2026-12-21). */
    fun raise(context: Context, notes: List<ServerCheck.Note>, nowMs: Long = System.currentTimeMillis()) {
        if (notes.isEmpty()) return
        try {
            val app = context.applicationContext
            val all = synchronized(LOCK) {
                val got = notes.map { Waiting(it.id, it.text, madeAt(it.atS, nowMs)) }
                (waiting(app, nowMs).filter { w -> got.none { it.id == w.id } } + got).also { keep(app, it) }
            }
            if (!Timers(app).ringing()) buzz(app)   // (a timer ringing has the motor already: it keeps it)
            show(app, all, nowMs, new = true)
            // Puck's screen in front: a full-screen intent only shows as a heads-up there, so straight in (allowed while
            // the app is in front; otherwise this does nothing, and the notification does it).
            if (MainActivity.inFront()) runCatching { app.startActivity(toScreen(app, all.map { it.id }.toIntArray())) }
        } catch (e: Exception) {
            Log.w(TAG, "a printer alert couldn't be raised: $e")
        }
    }

    /** The alerts waiting to be said, oldest first: none said already, and none the server has forgotten. */
    fun waiting(context: Context, nowMs: Long = System.currentTimeMillis()): List<Waiting> {
        val kept = runCatching { org.json.JSONArray(prefs(context).getString("waiting", "[]")) }.getOrDefault(org.json.JSONArray())
        return (0 until kept.length()).mapNotNull { i ->
            kept.optJSONObject(i)?.let { Waiting(it.optInt("id"), it.optString("text"), it.optLong("at")) }
        }.filter { it.id > 0 && nowMs - it.atMs < KEEP_MS }
    }

    /** Puck has begun saying [ids]: they wait no more. The notification goes with the last of them, or shows the rest,
     *  without a sound (they are the server's to say: an id it doesn't know, it doesn't say). Never throws. */
    fun said(context: Context, ids: Collection<Int>, nowMs: Long = System.currentTimeMillis()) {
        try {
            val app = context.applicationContext
            val left = synchronized(LOCK) { waiting(app, nowMs).filter { it.id !in ids }.also { keep(app, it) } }
            if (left.isEmpty()) app.getSystemService(NotificationManager::class.java).cancel(NOTIFICATION)
            else show(app, left, nowMs, new = false)
        } catch (e: Exception) {
            Log.w(TAG, "a printer alert's notification couldn't be put away: $e")
        }
    }

    /** Their notification was swiped away (or cleared with the rest): a dismissal. Those alerts are forgotten, and not
     *  said with the next one, as they were (the decision, 2026-12-21). Never throws. */
    fun dismissed(context: Context, ids: Collection<Int>, nowMs: Long = System.currentTimeMillis()) {
        try {
            val app = context.applicationContext
            synchronized(LOCK) { waiting(app, nowMs).filter { it.id !in ids }.also { keep(app, it) } }
        } catch (e: Exception) {
            Log.w(TAG, "a printer alert dismissed couldn't be forgotten: $e")
        }
    }

    /** When an alert was made, by this watch's clock: the server's time for it, if that is a time it could be (the two
     *  clocks a minute apart at most); else now, when the watch had it. */
    private fun madeAt(atS: Long, nowMs: Long): Long = (atS * 1000).takeIf { it in nowMs - KEEP_MS..nowMs + 60_000 } ?: nowMs

    /** How long the notification stays: until the newest of [all] is as old as the server keeps an alert. */
    internal fun timeoutMs(all: List<Waiting>, nowMs: Long): Long =
        (KEEP_MS - (nowMs - (all.maxOfOrNull { it.atMs } ?: nowMs))).coerceIn(1_000L, KEEP_MS)

    private fun prefs(context: Context) = context.getSharedPreferences(WAITING, Context.MODE_PRIVATE)

    private fun keep(context: Context, all: List<Waiting>) {
        val out = org.json.JSONArray()
        all.forEach { out.put(org.json.JSONObject().put("id", it.id).put("text", it.text).put("at", it.atMs)) }
        prefs(context).edit().putString("waiting", out.toString()).commit()
    }

    /** [new]: a new alert among them: up over the screen (a full-screen intent comes only with a notification that is
     *  new), and felt. Otherwise the same one, quietly, with fewer. */
    private fun show(app: Context, all: List<Waiting>, nowMs: Long, new: Boolean) {
        val ids = all.map { it.id }.toIntArray()
        val text = all.joinToString(" ") { it.text }
        val nm = app.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Printer alerts", NotificationManager.IMPORTANCE_HIGH))
        val open = PendingIntent.getActivity(app, NOTIFICATION, toScreen(app, ids),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        // Android's own builder, set in turn (minSdk 30 has everything NotificationCompat would add; and the tests'
        // stand-in Android can build it, which NotificationCompat's chain can't). The channel's importance is the
        // priority.
        val n = Notification.Builder(app, CHANNEL).apply {
            setSmallIcon(R.drawable.ic_puck)
            setContentTitle("Printer")
            setContentText(text)
            setStyle(Notification.BigTextStyle().bigText(text))
            setCategory(Notification.CATEGORY_ALARM)
            setContentIntent(open)
            // Swiped away: forgotten (dismissed). Android sends this when the user dismisses it, and when it times out
            // (forgotten by then anyway); not when Puck takes it away itself (said, or a new one in its place).
            setDeleteIntent(PendingIntent.getBroadcast(app, NOTIFICATION, Intent(app, PrinterAlertDismissed::class.java)
                .putExtra(SHOWN, ids), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
            // Not taken away by a tap: it goes when Puck says them (said), or when the server forgets them. A tap on it
            // in the list (a heads-up, with the screen on) took it away as Puck's screen opened, and an alert that then
            // couldn't be said had nothing left to open it again by (second review, 2026-12-21).
            // Gone when the server forgets the newest of them: said after that, Puck would say nothing.
            setTimeoutAfter(timeoutMs(all, nowMs))
            if (new) setFullScreenIntent(open, true) else setOnlyAlertOnce(true)
        }.build()
        if (new) nm.cancel(NOTIFICATION)
        nm.notify(NOTIFICATION, n)
    }

    private fun toScreen(context: Context, ids: IntArray) = Intent(context, MainActivity::class.java)
        .putExtra(MainActivity.EXTRA_ALERT, ids)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_NO_USER_ACTION)

    /** Three hard pulses, as an alarm: Android drops a vibration that doesn't say what it is for when the app isn't on
     *  the screen (Timers.Alert). */
    private fun buzz(context: Context) {
        val vibrator = if (Build.VERSION.SDK_INT >= 31) context.getSystemService(VibratorManager::class.java).defaultVibrator
            else @Suppress("DEPRECATION") context.getSystemService(Vibrator::class.java)
        val effect = VibrationEffect.createWaveform(longArrayOf(0, 700, 250, 700, 250, 700), -1)
        if (Build.VERSION.SDK_INT >= 33) {
            vibrator.vibrate(effect, VibrationAttributes.createForUsage(VibrationAttributes.USAGE_ALARM))
        } else {
            @Suppress("DEPRECATION")
            vibrator.vibrate(effect, AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).build())
        }
    }
}

/** A printer alert's notification swiped away: its alerts are forgotten (PrinterAlert.dismissed). */
class PrinterAlertDismissed : android.content.BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        PrinterAlert.dismissed(context, intent.getIntArrayExtra(PrinterAlert.SHOWN)?.toList() ?: return)
    }
}
