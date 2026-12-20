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

    private fun tap() {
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
        }
        override fun onExitAmbient() {
            ambient.value = false
        }
        override fun onUpdateAmbient() {}
    }
    private val inFront = androidx.compose.runtime.mutableStateOf(false)
    override fun onResume() { super.onResume(); inFront.value = true; front = client; client.seen() }
    override fun onPause() { inFront.value = false; front = null; super.onPause() }

    // The screen lit up and it isn't Puck that is on it: the watch face had taken its place with the wrist down,
    // and nothing (onStop came with the screen off) ended the conversation behind it.
    private val lit = object : android.content.BroadcastReceiver() {
        override fun onReceive(context: android.content.Context, intent: android.content.Intent) {
            window.decorView.postDelayed({
                if (!lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.STARTED)) client.hush("behind the watch face", finish = true)
            }, 1000)
        }
    }

    private val finish = object : android.content.BroadcastReceiver() {
        override fun onReceive(context: android.content.Context, intent: android.content.Intent) = finishAndRemoveTask()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        client = PuckClient(applicationContext)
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
        // Not when Android only makes this screen again, or shows it from the recent apps: the old intent still says
        // "talk", and the microphone came on by itself. With something still to allow, after that (its question
        // covers the screen, which counts as leaving).
        if (savedInstanceState == null && intent.flags and android.content.Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0) {
            if (wanted.isEmpty()) talkIfAsked(intent) else talkOnceAllowed = intent.getBooleanExtra(EXTRA_TALK, false)
        }
        if (wanted.isNotEmpty()) askMic.launch(wanted.toTypedArray()) else Body.register(applicationContext)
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
                // An instrument may be off the wrist, and locked: it shows all the same (a tap then only closes it).
                LaunchedEffect(gauge != null) { setShowWhenLocked(gauge != null) }
                LaunchedEffect(phase, torch, gauge != null) {
                    if ((phase == Phase.Idle || phase == Phase.Error) && torch.isEmpty() && gauge == null) {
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
                PuckScreen(client, ambient.value, inFront.value, ::tap) { PuckService.stopEverything(applicationContext) }
            }
        }
    }

    // Opened from the tile or the complication: already listening, as a tap on the orb would.
    override fun onNewIntent(intent: android.content.Intent) {
        super.onNewIntent(intent)
        talkIfAsked(intent)
    }

    private fun talkIfAsked(intent: android.content.Intent?) {
        if (intent?.getBooleanExtra(EXTRA_TALK, false) != true) return
        intent.removeExtra(EXTRA_TALK)
        if (!mayListen()) {
            talkOnceAllowed = true   // the question is on its way to the screen (onCreate)
            return
        }
        if (client.phase.value == Phase.Idle || client.phase.value == Phase.Error) client.tap()
    }

    companion object {
        const val EXTRA_TALK = "talk"
        @Volatile private var front: PuckClient? = null

        /** Puck is on the screen, in the middle of a conversation. */
        fun talking() = front?.phase?.value.let { it != null && it != Phase.Idle && it != Phase.Error }
        private const val TORCH_MS = 10 * 60_000L
    }

    // Puck left for something else (the crown, another app): it goes quiet. It used to talk on from
    // behind the watch face, where no tap could reach it, about something it had overheard
    // (2026-12-15). A lowered wrist isn't leaving: an answer asked for still comes.
    // Part way through a recording too: that only outlives the watch face taking over by itself (onStop),
    // which is what ended a session on the way to the hood (2026-12-18). Leaving is something they do.
    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        client.gauges.close()   // the sensors ran on for five minutes behind the watch face
        client.hush("left", finish = true)
    }

    override fun onStop() {
        super.onStop()
        client.device.torch.value = ""
        // A recording they started on purpose outlives the screen. The watch face takes over while
        // they walk, with the display still lit, and that used to end a wake-word session: told to say
        // it "with your gloves on and your hands in the hood", they walked to the hood and the session
        // died on the way (2026-12-18). Going to another app is still leaving; recording is not.
        if (client.capturing) return
        if (getSystemService(android.os.PowerManager::class.java).isInteractive && !isChangingConfigurations) client.hush("out of sight", finish = true)
    }

    override fun onDestroy() {
        runCatching { unregisterReceiver(finish) }
        runCatching { unregisterReceiver(lit) }
        client.close()
        super.onDestroy()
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
        (if (it.label.isNotEmpty()) it.label + " " else "") + shown
    } + if (timers.size > 1) "  +${timers.size - 1}" else ""   // the round top is narrow: ask for the others
    Text(text, fontSize = 13.sp * screenScale(), color = Color(0xFFFFB547), maxLines = 1, overflow = TextOverflow.Ellipsis)
}
