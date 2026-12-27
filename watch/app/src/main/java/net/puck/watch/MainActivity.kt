package net.puck.watch

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.wear.compose.material.MaterialTheme
import androidx.wear.compose.material.Text
import kotlinx.coroutines.delay
import net.puck.watch.PuckClient.Phase

class MainActivity : ComponentActivity() {
    private lateinit var client: PuckClient

    private var talkOnceAllowed = false   // they tapped before the microphone was allowed
    private val askMic = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        Body.register(applicationContext)   // heart rate and steps in the background, once allowed
        if (talkOnceAllowed) {
            talkOnceAllowed = false
            client.tap()   // talks, or says the microphone is still not allowed
        }
    }

    private fun mayListen() = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
        PackageManager.PERMISSION_GRANTED

    private fun locked() = getSystemService(android.app.KeyguardManager::class.java)?.isKeyguardLocked == true
    private fun askToUnlock() { getSystemService(android.app.KeyguardManager::class.java)?.requestDismissKeyguard(this, null) }

    private fun tap() {
        // On a locked watch, only a printer alert's own conversation: a tap that would start another asks for the watch
        // to be unlocked instead. (Over the lock screen, taps chained one conversation after another: review, 2026-12-21.)
        if (!OverLock.mayTalk(locked(), client.phase.value)) return askToUnlock()
        if (mayListen()) {
            client.tap()
        } else {
            talkOnceAllowed = true
            askMic.launch(arrayOf(Manifest.permission.RECORD_AUDIO))
        }
    }

    // Wrist down: Puck stays on the screen, dimmed (ambient), instead of the watch face coming back.
    private val ambient = androidx.compose.runtime.mutableStateOf(false)
    private val ambientCallback = object : androidx.wear.ambient.AmbientLifecycleObserver.AmbientLifecycleCallback {
        override fun onEnterAmbient(ambientDetails: androidx.wear.ambient.AmbientLifecycleObserver.AmbientDetails) {
            ambient.value = true
            placed()
        }
        override fun onExitAmbient() {
            ambient.value = false
            placed()
        }
        override fun onUpdateAmbient() {}
    }
    private val inFront = androidx.compose.runtime.mutableStateOf(false)
    override fun onResume() { super.onResume(); inFront.value = true; front = client; client.seen(); placed() }
    override fun onPause() { inFront.value = false; front = null; if (isFinishing) updates.left(); placed(); super.onPause() }   // (swiped away)

    /** Where this screen is now, for the app's own update: it comes first at a wake, and never in front of anything else. With the
     *  screen gone dark on it, Puck is still what is there when the wrist comes up. */
    private fun placed(away: Boolean = false) = updates.at(when {
        away -> Updater.Place.Away
        !screenLit() || ambient.value -> Updater.Place.Dark
        inFront.value -> Updater.Place.Seen
        else -> Updater.Place.Away
    })
    private val updates by lazy { Updates.of(applicationContext) }
    override fun onUserInteraction() { super.onUserInteraction(); updates.used() }

    // The screen lit up and it isn't Puck that is on it: the watch face had taken its place with the wrist down,
    // and nothing (onStop came with the screen off) ended the conversation behind it.
    private val lit = object : android.content.BroadcastReceiver() {
        override fun onReceive(context: android.content.Context, intent: android.content.Intent) {
            window.decorView.postDelayed({ outOfSight("behind the watch face") }, 1000)
        }
    }

    /** Puck isn't on the lit screen, and nobody left it by hand (onUserLeaveHint): quiet, unless ([unseen]) it is to go on. */
    private fun outOfSight(why: String, onScreen: Boolean = lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.STARTED)) {
        when (unseen(onScreen, client.outlivesScreen, AlarmActivity.up)) {
            Unseen.GoesOn -> {}
            Unseen.LookAgain -> window.decorView.postDelayed({ if (screenLit()) outOfSight(why) }, 1000)   // (dark: lit looks again)
            Unseen.Quiet -> client.hush(why, finish = true)
        }
        if (!onScreen) placed(away = true)   // (the watch face has taken its place)
    }
    private fun screenLit() = getSystemService(android.os.PowerManager::class.java).isInteractive

    private val finish = object : android.content.BroadcastReceiver() {
        override fun onReceive(context: android.content.Context, intent: android.content.Intent) = finishAndRemoveTask()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        client = PuckClient(applicationContext, updates = updates, ready = PuckService.ready)
        made = client
        updates.front(client)
        // (An alert's own conversation tells the server whether the watch is locked: PuckClient.lockedNow. The app's
        // KeyguardManager: asked from the conversation's own thread, and nothing of this screen held by it.)
        val keyguard = applicationContext.getSystemService(android.app.KeyguardManager::class.java)
        client.lockedNow = { keyguard?.isKeyguardLocked == true }
        // Not when Android only makes this screen again, or shows it from the recent apps: the old intent still says what
        // it was first opened for.
        val fresh = savedInstanceState == null && intent.flags and android.content.Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0
        val freezes = fresh && freezeIfAsked(intent)   // (before anything else: no other line here is as urgent)
        lifecycle.addObserver(androidx.wear.ambient.AmbientLifecycleObserver(this, ambientCallback))
        ContextCompat.registerReceiver(this, finish, android.content.IntentFilter(PuckService.ACTION_FINISH),
            ContextCompat.RECEIVER_NOT_EXPORTED)
        ContextCompat.registerReceiver(this, lit, android.content.IntentFilter(android.content.Intent.ACTION_SCREEN_ON),
            ContextCompat.RECEIVER_NOT_EXPORTED)
        PuckService.start(applicationContext)
        Timers(applicationContext).restore(rebooted = false)   // alarms lost to a force-stop
        client.opened()
        volumeControlStream = PuckClient.OUTPUTS[client.outputIndex].stream   // the crown sets Puck's voice
        val wanted = buildList {
            add(Manifest.permission.RECORD_AUDIO)
            if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
            add(Manifest.permission.ACTIVITY_RECOGNITION)
            if (Build.VERSION.SDK_INT >= 37) add(Manifest.permission.ACCESS_LOCAL_NETWORK)   // Puck at home, over the Wi-Fi
            if (Build.VERSION.SDK_INT >= 36) {
                add("android.permission.health.READ_HEART_RATE")
                add("android.permission.health.READ_HEALTH_DATA_IN_BACKGROUND")
                // Asked for on the user's word, 2026-12-18 ("port out ALL the sensors available").
                // Declined, the watch simply doesn't offer the reading (Gauges.askableOn) and Puck
                // says it hasn't got that sensor, rather than failing to read one it claimed.
                add("android.permission.health.READ_SKIN_TEMPERATURE")
            } else {
                add(Manifest.permission.BODY_SENSORS)
            }
        }.filter { ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED }
        // Only when [fresh]: the old intent said "talk", and the microphone came on by itself. With something still to
        // allow, after that (its question covers the screen, which counts as leaving). A printer alert, at once
        // (opening()), and nothing asked over the red button's face.
        val opening = opening(wanted = wanted.isNotEmpty(), alert = freezes || fresh && intent.getIntArrayExtra(EXTRA_ALERT) != null)
        if (fresh) {
            if (opening.now) talkIfAsked(intent) else talkOnceAllowed = intent.getBooleanExtra(EXTRA_TALK, false)
        }
        if (opening.ask) askMic.launch(wanted.toTypedArray()) else if (wanted.isEmpty()) Body.register(applicationContext)
        setContent {
            MaterialTheme {
                val phase by client.phase.collectAsState()
                // The screen stays fully on only while a conversation is open; otherwise it may
                // dim to ambient like any watch screen (it was kept on whenever the app was open).
                val torch by client.device.torch.collectAsState()
                val brightness by client.device.brightness.collectAsState()
                val blackout by client.device.blackout.collectAsState()
                val dark by client.device.dark.collectAsState()
                val gauge by client.gauges.gauge.collectAsState()
                val red by client.red.state.collectAsState()
                val updating = updates.face.collectAsState().value != null
                // Over the lock screen: an instrument (it may be off the wrist, and locked: a tap then only closes it), a
                // printer alert's own conversation until it ends, then the lock screen at once (OverLock), and the red
                // button's face until it is put away.
                LaunchedEffect(gauge != null, phase, red.open) {
                    overLock.moved(phase)
                    showOverLock()
                }
                // Only the alert's conversation while the watch is locked (OverLock.only): looked at again while it lasts,
                // twice a second, for a watch taken off the wrist in the middle of it, or unlocked to answer it.
                LaunchedEffect(overLockOn.value) {
                    while (overLockOn.value) {
                        delay(500)
                        onlyTheAlert.value = overLock.only(locked(), client.red.state.value.open)
                    }
                }
                LaunchedEffect(phase, torch, gauge != null, red.busy, updating) {
                    if ((phase == Phase.Idle || phase == Phase.Error) && torch.isEmpty() && gauge == null && !red.busy && !updating) {
                        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    } else {
                        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    }
                }
                LaunchedEffect(torch, brightness, blackout, dark) {
                    window.attributes = window.attributes.apply {
                        screenBrightness = Device.screenBrightness(torch, blackout, dark, brightness)
                    }
                    if (torch.isNotEmpty()) {
                        delay(TORCH_MS)   // forgotten, it would empty the battery
                        client.device.torch.value = ""
                    }
                }
                LaunchedEffect(ambient.value) { if (ambient.value) client.device.torch.value = "" }
                // Puck on the lit screen, and nobody talks: a tap may come, and the way for it is got ready (Ready).
                val tapMayCome = inFront.value && !ambient.value && (phase == Phase.Idle || phase == Phase.Error)
                // (Asked every so often: when it is time for another, Ready says. After an answer the conversation stays open for a
                // while, and a tap goes on in it: once that has ended.)
                LaunchedEffect(tapMayCome) { while (tapMayCome) { PuckService.tapMayCome(applicationContext); delay(2000) } }
                PuckScreen(client, ambient.value, inFront.value, ::tap, alertOnly = onlyTheAlert.value) { PuckService.stopEverything(applicationContext) }
            }
        }
    }

    // Opened from the tile or the complication: already listening, as a tap on the orb would.
    override fun onNewIntent(intent: android.content.Intent) {
        super.onNewIntent(intent)
        if (!freezeIfAsked(intent)) talkIfAsked(intent)
    }

    /** The red button on the tile, or on a timer's alert: pressed there, so it is done, and what became of it is up, over the
     *  lock screen too. */
    private fun freezeIfAsked(intent: android.content.Intent?): Boolean {
        if (intent?.getBooleanExtra(EXTRA_FREEZE, false) != true) return false
        intent.removeExtra(EXTRA_FREEZE)
        client.freeze(intent.getStringExtra(EXTRA_PRESS).orEmpty())
        showOverLock()
        return true
    }

    private fun talkIfAsked(intent: android.content.Intent?) {
        val alert = intent?.getIntArrayExtra(EXTRA_ALERT)
        if (alert != null) {   // a printer alert (PrinterAlert): over the lock screen, and said in a conversation of its own
            intent.removeExtra(EXTRA_ALERT)
            // Every alert still waiting, not only this notification's: one before it that wasn't opened is said too. Its
            // notification stays until Puck says them (PuckClient -> PrinterAlert.said): put away here, an alert that
            // couldn't be said was gone, text and all.
            val ids = PrinterAlert.waiting(this).map { it.id }
            if (ids.isEmpty()) return   // (said already, or the server has forgotten it)
            client.alerted(ids)
            overLock.alerted(client.phase.value)   // (its conversation is on its way: over the lock screen while it lasts)
            showOverLock()
            return
        }
        if (intent?.getBooleanExtra(EXTRA_TALK, false) != true) return
        intent.removeExtra(EXTRA_TALK)
        if (!OverLock.mayTalk(locked(), client.phase.value)) return askToUnlock()
        if (!mayListen()) {
            talkOnceAllowed = true   // the question is on its way to the screen (onCreate)
            return
        }
        if (client.phase.value == Phase.Idle || client.phase.value == Phase.Error) client.tap()
    }

    private val overLock = OverLock()
    private val overLockOn = androidx.compose.runtime.mutableStateOf(false)   // (overLock.on, for the screen to watch)
    /** Puck's screen shows only the alert's own conversation (Screen.kt, alertOnly): over the lock screen, nothing else. */
    private val onlyTheAlert = androidx.compose.runtime.mutableStateOf(false)

    private fun showOverLock() {
        val red = client.red.state.value.open
        overLockOn.value = overLock.on || red
        onlyTheAlert.value = overLock.only(locked(), red)
        setShowWhenLocked(overLock.on || red || client.gauges.gauge.value != null)
        setTurnScreenOn(overLock.on)
    }

    companion object {
        const val EXTRA_TALK = "talk"
        const val EXTRA_FREEZE = "freeze"
        const val EXTRA_PRESS = "press"    // ...that has been sent already, by this number (AlarmActivity)
        const val EXTRA_ALERT = "alert"
        /** Puck's screen is in front (a printer alert goes straight to it: PrinterAlert). */
        fun inFront() = front != null
        /** ...and it is this one's: another, made since Puck was closed, knows nothing of what became of that one's press. */
        fun shows(client: PuckClient) = front === client
        /** The red button's face is up on it: no timer's alert goes over that (TimerReceiver). */
        fun red() = front?.red?.state?.value?.open == true
        @Volatile private var front: PuckClient? = null
        @Volatile private var made: PuckClient? = null   // (this one's, in front or not)

        /** A conversation is open on Puck's screen, or on its way. */
        fun engaged() = made?.engaged == true

        /** Puck is on the screen, in the middle of a conversation. */
        fun talking() = front?.phase?.value.let { it != null && it != Phase.Idle && it != Phase.Error }
        private const val TORCH_MS = 10 * 60_000L

        /** A screen made afresh, with permissions still [wanted], opened for a printer [alert] or not: whether what it
         *  was opened for is done [Opening.now], and whether the permissions are asked for now. Their question covers
         *  the screen (and counts as leaving), so otherwise what it was opened for waits for the answers. A printer alert
         *  can't wait: at once, and that opening asks for nothing (asked the next time). It was dropped: with any
         *  permission declined for good, every alert that had to make the screen was lost (review, 2026-12-21). */
        internal fun opening(wanted: Boolean, alert: Boolean) = Opening(now = !wanted || alert, ask = wanted && !alert)

        /** A lit screen without Puck on it, though they didn't leave: what becomes of the conversation. A [recording] they
         *  started goes on (PuckClient.outlivesScreen), also when they raise the wrist to look: that ended a lab entry
         *  dictated behind the watch face, and nothing was felt. Under a timer's alert ([ownAlarm]) it is looked at again once
         *  that is gone: Puck was cut off in the middle of an answer by its own timer (2026-12-22). */
        internal fun unseen(onScreen: Boolean, recording: Boolean, ownAlarm: Boolean) = when {
            onScreen || recording -> Unseen.GoesOn
            ownAlarm -> Unseen.LookAgain
            else -> Unseen.Quiet
        }
    }

    internal data class Opening(val now: Boolean, val ask: Boolean)
    internal enum class Unseen { GoesOn, LookAgain, Quiet }

    // Puck left for something else (the crown, another app): it goes quiet. It used to talk on from
    // behind the watch face, where no tap could reach it, about something it had overheard
    // (2026-12-15). A lowered wrist isn't leaving: an answer asked for still comes.
    // Part way through a recording too: that only outlives the watch face taking over by itself (onStop),
    // which is what ended a session on the way to the hood (2026-12-18). Leaving is something they do.
    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        updates.left()
        client.gauges.close()   // the sensors ran on for five minutes behind the watch face
        client.hush("left", finish = true, byHand = true)
    }

    override fun onStop() {
        super.onStop()
        client.device.torch.value = ""
        // A recording they started on purpose outlives the screen. The watch face takes over while
        // they walk, with the display still lit, and that used to end a wake-word session: told to say
        // it "with your gloves on and your hands in the hood", they walked to the hood and the session
        // died on the way (2026-12-18). Going to another app is still leaving; recording is not. (outOfSight)
        if (screenLit() && !isChangingConfigurations) outOfSight("out of sight", onScreen = false)
    }

    override fun onDestroy() {
        runCatching { unregisterReceiver(finish) }
        runCatching { unregisterReceiver(lit) }
        updates.gone(client)
        if (made === client) made = null
        client.close()
        super.onDestroy()
    }
}

/**
 * Over the lock screen, Puck shows only a printer alert's own conversation: from the moment the alert opens it until
 * it first ends (idle, or an error), and then the lock screen is back at once. Said and answered ("pause the Prusa") is
 * one conversation; anything after it needs the watch unlocked. It ended 1.5 s after going idle, and a tap within that
 * started another, which kept it over the lock screen in turn: one after another, without unlocking (review,
 * 2026-12-21). Only a new alert turns it on again.
 */
internal class OverLock {
    var on = false
        private set

    /** An alert has opened its conversation (or sent itself into one): over the lock screen while that lasts. */
    fun alerted(phase: Phase) { on = live(phase) }

    /** Where the conversation is now: once it is over, so is this, and nothing brings it back. */
    fun moved(phase: Phase) { if (!live(phase)) on = false }

    /** What the screen shows of Puck: only the alert's own conversation while it is on and the watch is [locked]. On an
     *  unlocked watch, the screen as ever: an alert in the middle of a protocol hid it, its flicks too, until that
     *  exchange was over (the decision, 2026-12-21). With the red button's face up ([red]) it is as little as that. */
    fun only(locked: Boolean, red: Boolean = false) = (on || red) && locked

    companion object {
        fun live(phase: Phase) = phase != Phase.Idle && phase != Phase.Error

        /** A tap that would talk, on a locked watch: only within the conversation that is on (the alert's: it stops
         *  Puck, or says that was all); a new one asks for the watch to be unlocked. */
        fun mayTalk(locked: Boolean, phase: Phase) = !locked || live(phase)
    }
}

/** The running timers, counting down, at the top of the screen. */
@Composable
fun TimerLine(ambient: Boolean) {
    val context = androidx.compose.ui.platform.LocalContext.current
    val now = remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(ambient) {
        while (!ambient) {   // dimmed, it says when instead of how long: nothing to redraw each second
            now.longValue = System.currentTimeMillis()
            delay(1000)
        }
    }
    val at = now.longValue   // read here, or a timer set while there was none never appeared
    val timers = Timers(context).all()
    if (timers.isEmpty()) return
    val text = timers.sortedBy { it.endMs }.take(1).joinToString("") {
        val left = ((it.endMs - at) / 1000).coerceAtLeast(0)
        val shown = if (it.ringing) "done" else if (ambient) "at " + android.text.format.DateFormat.getTimeFormat(context).format(it.endMs)
        else TileFace.clock(left, it.durationS)   // as the tile counts it: hours and minutes for a long one
        if (it.ringing && it.label.isNotEmpty()) it.done else (if (it.label.isNotEmpty()) it.label + " " else "") + shown
    } + if (timers.size > 1) "  +${timers.size - 1}" else ""   // the round top is narrow: ask for the others
    Text(text, fontSize = 13.sp * screenScale(), color = Color(0xFFFFB547), maxLines = 1, overflow = TextOverflow.Ellipsis)
}
