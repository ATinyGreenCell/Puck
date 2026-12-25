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
 * The server gives one until this watch names it among those it has had ([had]), and then never again: from there on only
 * the watch can still show it. So it waits here until it was said, swiped away, or is over ([given]).
 *
 * Asked for on 2026-12-21: an alert that interrupts whatever Puck is doing and says the warning out loud.
 *
 * A reminder comes the same way (the server's reminders.py, 2026-12-24), but for this: it is called one, it feels softer than
 * an alarm, and over the lock screen its words aren't shown (nor said: the server keeps them back).
 */
object PrinterAlert {
    private const val TAG = "PrinterAlert"
    private const val CHANNEL = "printer_alerts"
    private const val REMINDERS = "reminders"   // (a channel of their own: with the printers' silenced, they still come)
    const val NOTIFICATION = 400
    /** How long an alert waits here after the server's last word that it is still so ([given]): so long with no network. */
    const val STILL_MS = 60 * 60_000L
    /** ...and one from a server that says nothing of that (1.28.1 and before): it forgets an alert 10 minutes after making it
     *  (machines/alerts.py, KEEP_S), and its notification goes then too. */
    const val KEEP_MS = 10 * 60_000L
    private const val MOST_HAD = 30
    private const val WAITING = "printer_alerts"   // (preferences: what waits outlives the app being stopped)
    /** The alerts a notification showed, in what Android sends when it is swiped away (PrinterAlertDismissed). */
    const val SHOWN = "shown"
    private val LOCK = Any()

    /** An alert raised and not yet said. [atMs]: when the server made it; [untilMs]: when it goes unsaid, by this watch's
     *  clock. */
    data class Waiting(val id: Int, val text: String, val atMs: Long, val untilMs: Long, val reminder: Boolean = false)

    /** Whether these are reminders, all of them (as far as they wait here still). */
    fun reminders(context: Context, ids: Collection<Int>) = waiting(context).filter { it.id in ids }.let { all -> all.isNotEmpty() && all.all { it.reminder } }

    /** The last alerts this watch was given (their ids), oldest first, whatever became of them: shown, said, swiped away,
     *  over. Each background check names them. (None written down yet: the ones that wait here, from 1.7.5 or before.) */
    fun had(context: Context, nowMs: Long = System.currentTimeMillis()): List<Int> {
        val kept = prefs(context).getString("had", null) ?: return waiting(context, nowMs).map { it.id }
        return runCatching { org.json.JSONArray(kept).let { a -> List(a.length()) { a.getInt(it) } } }.getOrDefault(emptyList())
    }

    /** Paired anew, maybe with another server: its alerts are its own, whatever their numbers. */
    fun forgetHad(context: Context) { synchronized(LOCK) { prefs(context).edit().remove("had").commit() } }

    /**
     * The answer to a background check that named the alerts in [named] ([had]). Returns the ones that are new here, to be
     * [raise]d. They are written down before anything buzzes: an alert is given again until it is named, and one that couldn't
     * be shown, or took the app down, would have buzzed every 20 seconds.
     *
     * [still]: those of the named that are still so; null from a server that doesn't say (KEEP_MS). One that waits here and
     * isn't among them is over: its notification goes, without a sound. The others get their hour again (STILL_MS), once half
     * of it is gone: their notification has to be posted anew for that.
     */
    fun given(context: Context, named: List<Int>, notes: List<ServerCheck.Note>, still: List<Int>?,
              nowMs: Long = System.currentTimeMillis()): List<ServerCheck.Note> {
        val app = context.applicationContext
        val (fresh, before, left) = synchronized(LOCK) {
            val had = had(app, nowMs)
            val fresh = notes.distinctBy { it.id }.filter { it.id !in had }
            val before = waiting(app, nowMs)
            val so = still?.let { it + notes.map { n -> n.id } }
            val left = if (so == null) before else before.filter { it.id in so || it.id !in named }
                .map { if (it.id in so && it.untilMs - nowMs < STILL_MS / 2) it.copy(untilMs = nowMs + STILL_MS) else it }
            if (fresh.isNotEmpty() || left != before) keep(app, left + fresh.map { it.asWaiting(nowMs) }, (had + fresh.map { it.id }).takeLast(MOST_HAD))
            Triple(fresh, before, left)
        }
        if (fresh.isEmpty() && left != before) quietly(app, left, nowMs)   // (else they come up with the fresh ones: raise)
        return fresh
    }

    /** The service has started: after a restart of the watch, or an update of Puck, Android has taken the notification of
     *  what waits here with all the others, and nothing else says that it does. */
    fun again(context: Context, nowMs: Long = System.currentTimeMillis()) {
        val app = context.applicationContext
        val all = synchronized(LOCK) { waiting(app, nowMs) }
        if (all.isNotEmpty()) quietly(app, all, nowMs)
    }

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
                val got = notes.map { it.asWaiting(nowMs) }
                (waiting(app, nowMs).filter { w -> got.none { it.id == w.id } } + got).also { keep(app, it) }
            }
            if (!Timers(app).ringing()) buzz(app, notes.all { it.reminder })   // (a timer ringing has the motor already: it keeps it)
            show(app, all, nowMs, new = true)
            // Puck's screen in front: a full-screen intent only shows as a heads-up there, so straight in (allowed while
            // the app is in front; otherwise this does nothing, and the notification does it).
            if (MainActivity.inFront()) runCatching { app.startActivity(toScreen(app, all.map { it.id }.toIntArray())) }
        } catch (e: Exception) {
            Log.w(TAG, "a printer alert couldn't be raised: $e")
        }
    }

    /** The alerts waiting to be said, oldest first: none said already, and none whose time is up. */
    fun waiting(context: Context, nowMs: Long = System.currentTimeMillis()): List<Waiting> {
        val kept = runCatching { org.json.JSONArray(prefs(context).getString("waiting", "[]")) }.getOrDefault(org.json.JSONArray())
        return (0 until kept.length()).mapNotNull { i ->
            kept.optJSONObject(i)?.let { Waiting(it.optInt("id"), it.optString("text"), it.optLong("at"), it.optLong("until", it.optLong("at") + KEEP_MS),
                it.optBoolean("reminder")) }
        }.filter { it.id > 0 && nowMs < it.untilMs }
    }

    /** Puck has said [ids]: they wait no more. The notification goes with the last of them, or shows the rest, without a
     *  sound (they are the server's to say: an id it doesn't know, it doesn't say). Never throws. */
    fun said(context: Context, ids: Collection<Int>, nowMs: Long = System.currentTimeMillis()) {
        val app = context.applicationContext
        val left = synchronized(LOCK) { waiting(app, nowMs).filter { it.id !in ids }.also { keep(app, it) } }
        quietly(app, left, nowMs)
    }

    /** Its notification shows [left] now, or goes with the last of them; no sound either way. Never throws. */
    private fun quietly(app: Context, left: List<Waiting>, nowMs: Long) {
        try {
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

    /** As it waits here from now on. When it was made, by this watch's clock: the server's time for it, if that is a time it
     *  could be (the two clocks a minute apart at most); else now, when the watch had it. It can be hours ago: the watch was
     *  out of reach, and the printer waits still. */
    private fun ServerCheck.Note.asWaiting(nowMs: Long): Waiting {
        val at = (atS * 1000).takeIf { it in 1..nowMs + 60_000 } ?: nowMs
        return Waiting(id, text, at, if (kept) nowMs + STILL_MS else (if (at > nowMs - KEEP_MS) at else nowMs) + KEEP_MS, reminder)
    }

    /** How long the notification stays: until the last of [all] goes. */
    internal fun timeoutMs(all: List<Waiting>, nowMs: Long): Long =
        ((all.maxOfOrNull { it.untilMs } ?: nowMs) - nowMs).coerceIn(1_000L, STILL_MS)

    private fun prefs(context: Context) = context.getSharedPreferences(WAITING, Context.MODE_PRIVATE)

    private fun keep(context: Context, all: List<Waiting>, had: List<Int>? = null) {
        val out = org.json.JSONArray()
        all.forEach { out.put(org.json.JSONObject().put("id", it.id).put("text", it.text).put("at", it.atMs).put("until", it.untilMs).put("reminder", it.reminder)) }
        val edit = prefs(context).edit().putString("waiting", out.toString())
        had?.let { edit.putString("had", org.json.JSONArray(it).toString()) }
        edit.commit()
    }

    /** [new]: a new alert among them: up over the screen (a full-screen intent comes only with a notification that is
     *  new), and felt. Otherwise the same one, quietly, with fewer. */
    private fun show(app: Context, all: List<Waiting>, nowMs: Long, new: Boolean) {
        val ids = all.map { it.id }.toIntArray()
        val text = all.joinToString(" ") { it.text }
        val nm = app.getSystemService(NotificationManager::class.java)
        val (reminders, printers) = all.partition { it.reminder }
        val channel = if (printers.isEmpty()) REMINDERS else CHANNEL
        val title = if (printers.isEmpty()) "Reminder" else if (reminders.isEmpty()) "Printer" else "Printer, and a reminder"
        nm.createNotificationChannel(NotificationChannel(channel, if (printers.isEmpty()) "Reminders" else "Printer alerts", NotificationManager.IMPORTANCE_HIGH))
        val open = PendingIntent.getActivity(app, NOTIFICATION, toScreen(app, ids),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        // Android's own builder, set in turn (minSdk 30 has everything NotificationCompat would add; and the tests'
        // stand-in Android can build it, which NotificationCompat's chain can't). The channel's importance is the
        // priority.
        val n = Notification.Builder(app, channel).apply {
            setSmallIcon(R.drawable.ic_puck)
            setContentTitle(title)
            setContentText(text)
            setStyle(Notification.BigTextStyle().bigText(text))
            setCategory(if (printers.isEmpty()) Notification.CATEGORY_REMINDER else Notification.CATEGORY_ALARM)
            if (reminders.isNotEmpty()) {   // (locked, the watch may lie anywhere: what it is about is theirs)
                setVisibility(Notification.VISIBILITY_PRIVATE)
                setPublicVersion(Notification.Builder(app, channel).setSmallIcon(R.drawable.ic_puck).setContentTitle(title)
                    .setContentText((printers.map { it.text } + "Unlock your watch for the reminder.").joinToString(" ")).build())
            }
            setContentIntent(open)
            // Swiped away: forgotten (dismissed). Android sends this when the user dismisses it, and when it times out
            // (forgotten by then anyway); not when Puck takes it away itself (said, or a new one in its place).
            setDeleteIntent(PendingIntent.getBroadcast(app, NOTIFICATION, Intent(app, PrinterAlertDismissed::class.java)
                .putExtra(SHOWN, ids), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
            // Not taken away by a tap: it goes when Puck has said them (said), or when their time is up. A tap on it in the
            // list (a heads-up, with the screen on) took it away as Puck's screen opened, and an alert that then couldn't
            // be said had nothing left to open it again by (second review, 2026-12-21).
            setTimeoutAfter(timeoutMs(all, nowMs))
            setWhen(all.maxOf { it.atMs }); setShowWhen(true)   // (when it was, not when it was last posted)
            if (new) setFullScreenIntent(open, true)
            else { setOnlyAlertOnce(true); setGroup("quiet"); setGroupAlertBehavior(Notification.GROUP_ALERT_SUMMARY) }   // (no sound even if it wasn't up any more: again)
        }.build()
        if (new) nm.cancel(NOTIFICATION)
        nm.notify(NOTIFICATION, n)
    }

    private fun toScreen(context: Context, ids: IntArray) = Intent(context, MainActivity::class.java)
        .putExtra(MainActivity.EXTRA_ALERT, ids)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_NO_USER_ACTION)

    /** Three hard pulses, as an alarm: Android drops a vibration that doesn't say what it is for when the app isn't on
     *  the screen (Timers.Alert). A reminder: two shorter ones. */
    private fun buzz(context: Context, reminder: Boolean) {
        val vibrator = if (Build.VERSION.SDK_INT >= 31) context.getSystemService(VibratorManager::class.java).defaultVibrator
            else @Suppress("DEPRECATION") context.getSystemService(Vibrator::class.java)
        val effect = VibrationEffect.createWaveform(if (reminder) longArrayOf(0, 350, 200, 350) else longArrayOf(0, 700, 250, 700, 250, 700), -1)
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
