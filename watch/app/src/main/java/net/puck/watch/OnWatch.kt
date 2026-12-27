package net.puck.watch

import android.app.PendingIntent
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.media.AudioManager
import android.net.ConnectivityManager
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import android.util.Log
import androidx.core.content.IntentCompat
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

private const val TAG = "PuckUpdate"

/** The app's own update (Updater has how it goes), one of it for the whole app: it goes on whatever becomes of the screen. */
object Updates {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO + CoroutineExceptionHandler { _, e -> Log.e(TAG, "unexpected", e) })
    @Volatile private var made: Updater? = null
    fun of(context: Context): Updater = made ?: synchronized(this) { made ?: Updater(OnWatch(context.applicationContext), scope).also { made = it } }

    /**
     * The app was replaced (BootReceiver): Puck is back on the screen if it was there, and listens if they had tapped to talk --
     * unless the wrist is down by now: nobody would know that the microphone is on. An alert that had just come up is said. Never
     * over a call, nor when Puck was stopped meanwhile, or the red button pressed (its own face comes: PuckService.takeOn). Coming
     * up by itself takes the "display over other apps" permission, which only a computer can give on a watch
     * (tools/watch-install); without it the wrist is nudged, and Puck's icon is on the watch face.
     */
    fun cameBack(context: Context) {
        val how = of(context).cameBack()
        if (how == Updater.Back.Not || !PuckService.isOn(context) || onACall(context) || PuckService.pressed(context).isNotEmpty()) return
        val lit = context.getSystemService(PowerManager::class.java).isInteractive
        if (!Settings.canDrawOverlays(context)) {
            Log.i(TAG, "Puck may not come up by itself")
            if (lit) Alert.nudge(context)
            return
        }
        val open = Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_NO_USER_ACTION)
        if (how == Updater.Back.Talk) open.putExtra(MainActivity.EXTRA_TALK, lit)
        if (how == Updater.Back.Alert) open.putExtra(MainActivity.EXTRA_ALERT, PrinterAlert.waiting(context).map { it.id }.toIntArray())
        runCatching { context.startActivity(open) }.onFailure { Log.w(TAG, "Puck couldn't come up again: $it") }
    }
}

/** What of an update is Android's. [job]: the rescue's that this is for, in the process of that (UpdateJob); 0: the app's own. */
class OnWatch(private val context: Context, private val job: Int = 0) : Ground {
    override val code = BuildConfig.VERSION_CODE.toLong()
    override val version: String = BuildConfig.VERSION_NAME
    override val dir: File get() = File(context.filesDir, "update")
    override fun now() = System.currentTimeMillis()
    override fun up() = SystemClock.elapsedRealtime()
    private fun lit() = context.getSystemService(PowerManager::class.java).isInteractive
    override fun idle() = !lit() && context.getSystemService(AudioManager::class.java)
        .let { it.activeRecordingConfigurations.isEmpty() && it.activePlaybackConfigurations.isEmpty() }

    private val http by lazy { OkHttpClient.Builder().connectTimeout(6, TimeUnit.SECONDS).followRedirects(false).build() }
    /** Whose signature this app carries: SHA-256 of the certificate, as the server reads it out of the one it has. */
    private val signer by lazy {
        runCatching { signers(context.packageManager.getPackageInfo(context.packageName, PackageManager.GET_SIGNING_CERTIFICATES))!!.first() }.getOrDefault("")
    }

    private fun signers(p: android.content.pm.PackageInfo) = p.signingInfo?.apkContentsSigners?.map { hex(MessageDigest.getInstance("SHA-256").digest(it.toByteArray())) }
    private fun hex(b: ByteArray) = b.joinToString("") { "%02x".format(it) }

    /** Android lets an app put its own update in without a question from Android 12 on, once it has been told that it may put in
     *  apps at all: on a watch, by a computer (tools/watch-install). */
    override fun about(): JSONObject = JSONObject()
        .put("can", Build.VERSION.SDK_INT >= 31 && runCatching { context.packageManager.canRequestPackageInstalls() }.getOrDefault(false))
        .put("android", Build.VERSION.SDK_INT).put("signer", signer)

    /** Over whatever network is up already, the way from away, which works at home too: as the printer alerts' check. */
    override suspend fun check(): Found? {
        val prefs = context.getSharedPreferences("puck", Context.MODE_PRIVATE)
        val away = prefs.getString(Setup.AWAY, null) ?: BuildConfig.PUCK_AWAY
        val net = context.getSystemService(ConnectivityManager::class.java).activeNetwork
        if (!prefs.getBoolean("paired", false) || away.isEmpty() || net == null) return null
        val over = http.on(net)
        val who = object : ServerCheck.Who {
            override val deviceId = prefs.getString("device_id", "").orEmpty()
            override val clientId = prefs.getString("client_id", "").orEmpty()
            override val key = prefs.getString("key", "").orEmpty()
            override var paired: Boolean   // (whether it still is, a conversation finds out)
                get() = true
                set(_) = Unit
        }
        return try {
            Found(ServerCheck({ "" }, { away }, who, version, Updates.of(context)::application).away(over, update = true).app, over, alone = true)
        } catch (e: Exception) {
            currentCoroutineContext().ensureActive()   // (a time limit inside is only a failure)
            Log.i(TAG, "couldn't ask about an update: $e")
            null
        }
    }

    override fun wrong(apk: File, o: Offer): String {
        val it = runCatching { context.packageManager.getPackageArchiveInfo(apk.path, PackageManager.GET_SIGNING_CERTIFICATES or PackageManager.GET_META_DATA) }.getOrNull()
            ?: return "it isn't an app that this watch can read"
        val by = signers(it)
        return when {
            it.packageName != context.packageName -> "it is ${it.packageName}, another app"
            it.longVersionCode != o.code -> "it is number ${it.longVersionCode}, not ${o.code} as offered"
            by != null && signer.isNotEmpty() && signer !in by -> "it is signed with another key than this app"
            (it.applicationInfo?.minSdkVersion ?: 0) > Build.VERSION.SDK_INT -> "it is for a newer Android than this watch has"
            else -> it.applicationInfo?.metaData.let { new -> Setup.astray(context.getSharedPreferences("puck", Context.MODE_PRIVATE),
                new?.getString("net.puck.watch.HOME").orEmpty(), new?.getString("net.puck.watch.AWAY").orEmpty()) }
        }
    }

    override fun busy(why: Updater.Why): String {
        val now = System.currentTimeMillis()
        val timers = Timers(context).all()
        val since = now - runCatching { context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime }.getOrDefault(0L)
        val battery = context.getSystemService(BatteryManager::class.java)
        return when {
            AlarmActivity.up || timers.any { it.ringing && now - it.rangMs < Timers.RINGS * Timers.AGAIN_MS } -> "a timer"
            timers.any { !it.ringing && it.endMs - now < TIMER_SOON_MS } -> "a timer that is about to go off"
            onACall(context) -> "a call"
            since in 0 until TWICE_MS -> "the last one to settle"   // (sooner, Android asks whether it may)
            // (while Android is at it the watch face is there, and then the app's icon: neither is dark)
            Device.blackoutOn(context) && (lit() || MainActivity.inFront()) -> "blackout mode to end"
            why != Updater.Why.Asked && battery != null && !battery.isCharging &&
                battery.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) in 1..LOW -> "the charger"
            else -> ""
        }
    }

    override fun written() {
        // (a commit waits for what others have only applied)
        for (name in KEPT) runCatching { context.getSharedPreferences(name, Context.MODE_PRIVATE).edit().commit() }
    }

    override fun awake(mostMs: Long): () -> Unit {
        val lock = context.getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "puck:update")
        lock.acquire(mostMs)
        return { runCatching { if (lock.isHeld) lock.release() } }
    }

    override suspend fun install(apk: File, o: Offer, quick: Boolean, waits: () -> String): String = withContext(Dispatchers.IO) {
        val installer = context.packageManager.packageInstaller
        runCatching { installer.mySessions.forEach { installer.abandonSession(it.sessionId) } }   // (left over from one that broke off)
        UpdateJob.soon(context, after = job)   // (looks whether the new one is well)
        var id = 0
        try {
            val asked = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
            asked.setAppPackageName(context.packageName)
            asked.setSize(o.size)
            if (Build.VERSION.SDK_INT >= 31) asked.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
            // Android compiles an app after it has stopped the old one, and Puck is gone for that long: half of the time on a
            // virtual watch, and a watch is several times slower. With somebody waiting that is left for the night.
            if (quick && Build.VERSION.SDK_INT >= 31) asked.setInstallScenario(PackageManager.INSTALL_SCENARIO_FAST)
            id = installer.createSession(asked)
            val said = Channel<Intent>(Channel.UNLIMITED)
            answers[id] = said
            installer.openSession(id).use { session ->
                // What Android gets is what was looked over: summed up as it goes.
                val sum = MessageDigest.getInstance("SHA-256")
                session.openWrite("base.apk", 0, o.size).use { to ->
                    apk.inputStream().use { from ->
                        val piece = ByteArray(64 * 1024)
                        while (true) { val n = from.read(piece); if (n < 0) break; sum.update(piece, 0, n); to.write(piece, 0, n) }
                    }
                    session.fsync(to)
                }
                if (hex(sum.digest()) != o.sha256) { apk.delete(); return@withContext "the file isn't what it was" }
                waits().let { if (it.isNotEmpty()) return@withContext it }
                session.commit(PendingIntent.getBroadcast(context, id, Intent(context, if (job == 0) UpdateStatus::class.java else UpdateStatusThere::class.java),
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE).intentSender)   // (Android writes its answer into it)
            }
            var answer = ""
            while (answer.isEmpty()) {
                val i = said.receive()
                val status = i.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
                val words = i.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE).orEmpty()
                Log.i(TAG, "Android says $status $words")
                answer = when (status) {
                    PackageInstaller.STATUS_SUCCESS -> { delay(GONE_MS); "it is in, and this app still runs" }   // (stopped any moment now)
                    PackageInstaller.STATUS_PENDING_USER_ACTION -> if (ask(i)) "" else "Android wants to ask first"
                    else -> "Android says no ($status): $words"
                }
            }
            answer
        } catch (e: Exception) {
            currentCoroutineContext().ensureActive()
            "$e"
        } finally {
            answers.remove(id)
            if (id != 0) runCatching { installer.abandonSession(id) }   // (over already, as a rule)
        }
    }

    /** Android's own question, if it has one after all, is for somebody who is looking at Puck's screen; and never in
     *  blackout mode, where it would light up the room. */
    private fun ask(i: Intent): Boolean {
        val question = IntentCompat.getParcelableExtra(i, Intent.EXTRA_INTENT, Intent::class.java)
        if (question == null || !MainActivity.inFront() || !lit() || Device.blackoutOn(context)) return false
        // (...without taking that for their leaving Puck, which then wouldn't come back: MainActivity.onUserLeaveHint)
        return runCatching { context.startActivity(question.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_USER_ACTION)) }.isSuccess
    }

    companion object {
        /** Android's answers on their way to who waits for them, by the session's number (UpdateStatus). */
        internal val answers = ConcurrentHashMap<Int, Channel<Intent>>()
        private val KEPT = listOf("puck", "timers", "protocol", "body", "printer_alerts", Device.SCREEN)
        /** What the app has written down since this process began counts here too: the rescue's may have been there for hours. */
        @Suppress("DEPRECATION") fun afresh(context: Context) = KEPT.forEach { context.getSharedPreferences(it, Context.MODE_MULTI_PROCESS) }
        private const val TIMER_SOON_MS = 90_000L
        private const val TWICE_MS = 35_000L
        private const val LOW = 10   // %
        private const val GONE_MS = 20_000L
    }
}

/** Android's answer about an update. (After one that went in it reaches the new app, where nobody waits for it: BootReceiver.) */
open class UpdateStatus : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        OnWatch.answers[intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, 0)]?.trySend(intent)
    }
}
/** ...about one that the rescue put in: in the rescue's process, which waits for it there. */
class UpdateStatusThere : UpdateStatus()

/**
 * The way out of a version of this app that can't start any more: every few hours, and a while after each update, in a process of
 * its own that shares nothing with it but a few files, it looks whether the app still asks Puck's server for updates. If it doesn't,
 * it does so itself, and puts in what there is (Updater.rescue). Not while Puck was stopped by the user, nor on a watch that isn't
 * paired (any more): that one gets none.
 */
class UpdateJob : JobService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO + CoroutineExceptionHandler { _, e -> Log.e(TAG, "unexpected, in the rescue", e) })
    private var work: Job? = null

    override fun onStartJob(p: JobParameters): Boolean {
        OnWatch.afresh(this)
        if (!PuckService.isOn(this) || !getSharedPreferences("puck", Context.MODE_PRIVATE).getBoolean("paired", false)) return false
        work = scope.launch {
            try {
                // (one made afresh: what the app has written down since the last time counts)
                if (!Updater(OnWatch(applicationContext, p.jobId), scope).rescue() && p.jobId != ROUND) soon(applicationContext, AGAIN_MS, after = p.jobId)
            } finally {
                jobFinished(p, false)
            }
        }
        return true
    }

    override fun onStopJob(p: JobParameters): Boolean { work?.cancel(); return false }

    companion object {
        private const val ROUND = 1201
        private const val SOON = 1202
        private const val SOON_TOO = 1203
        private const val EVERY_MS = 3 * 3_600_000L
        private const val SOON_MS = 10 * 60_000L
        private const val AGAIN_MS = 30 * 60_000L

        /** Every few hours from now on, over restarts and updates. */
        fun plan(context: Context) {
            runCatching {
                val jobs = context.getSystemService(JobScheduler::class.java)
                if (jobs.getPendingJob(ROUND) == null) jobs.schedule(job(context, ROUND).setPeriodic(EVERY_MS).build())
            }.onFailure { Log.w(TAG, "no rescue planned: $it") }
        }

        /** And once, a while after an update. [after]: from this one, which Android would stop to plan it anew. */
        fun soon(context: Context, inMs: Long = SOON_MS, after: Int = 0) {
            val next = if (after == SOON) SOON_TOO else SOON
            runCatching { context.getSystemService(JobScheduler::class.java).schedule(job(context, next).setMinimumLatency(inMs).build()) }
                .onFailure { Log.w(TAG, "no look after the update planned: $it") }
        }

        private fun job(context: Context, id: Int) = JobInfo.Builder(id, ComponentName(context, UpdateJob::class.java))
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true)
    }
}
