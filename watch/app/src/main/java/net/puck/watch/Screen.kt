package net.puck.watch

import android.os.SystemClock
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.isSpecified
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.wear.compose.material.LocalTextStyle
import androidx.wear.compose.material.ProvideTextStyle
import androidx.wear.compose.material.Text
import kotlinx.coroutines.delay
import net.puck.watch.PuckClient.Note
import net.puck.watch.PuckClient.Phase

/** What the cloud is, for what Puck is doing. The colours say it too, from the corner of an eye. */
object Looks {
    private const val TEAL = 0x5EF2D6; private const val CYAN = 0x4DD9FF; private const val BLUE = 0x3F9BFF
    private const val VIOLET = 0x9A5CFF; private const val PINK = 0xFF6BD0; private const val MINT = 0x6BFFB8
    const val AMBER = 0xFFB547; private const val RED = 0xFF4D5E; private const val GREY = 0x8A8F98; private const val WHITE = 0xFFFFFF
    const val TOPIC_MS = 5000L
    /** A fix to Puck's code on the screen: the dots make way for its words, a ring at the edge, as for a protocol's steps. */
    val FIX = Scene(Shape.Ring, TEAL, WHITE, ring = 1f, edge = TEAL)
    /** The app's own update: the same, and as much of the ring as there is of it here. */
    fun update(u: Updater.Face): Scene = FIX.copy(ring = u.share)

    /** The red button's face: the dots go to the edge, in red, a piece of it for each machine, lit when that one stands, and
     *  none of it when that isn't known any more. All of it, on and off ([blink]), while Puck can't be reached. */
    fun red(s: RedButton.State, blink: Boolean): Scene {
        val its = s.told?.takeIf { it.shown && s.press == RedButton.Press.None }?.machines?.let { all -> all.filter { !it.idle }.ifEmpty { all } }.orEmpty()
        val lit = when {
            s.press == RedButton.Press.Unreached || s.press == RedButton.Press.Never -> if (blink) 1f else 0f
            its.isEmpty() || s.old -> 0f
            else -> its.count { it.stands }.toFloat() / its.size
        }
        return Scene(Shape.Ring, RED, RED, ring = lit, parts = its.size, edge = RED)
    }
    private const val PEAK = 0xD6FFF4

    /** A machine's reading on the screen: the dots become its curve, whiter the higher they are; with no curve sent they
     *  make way at the edge, as for a fix, and the number has the middle. */
    fun reading(card: Readings.Card): Scene = card.path?.let { Scene(Shape.Curve, TEAL, PEAK, path = it) } ?: FIX

    /** [left]: the share of the first timer still to run, or below 0. [now]: uptime. */
    fun scene(phase: Phase, topic: PuckClient.Topic?, open: Protocol.Open?, gauge: Gauges.Gauge?, left: Float, hushed: Boolean, now: Long,
              note: Note = Note.None): Scene {
        if (hushed) return Scene(Shape.Dot, GREY, GREY)
        gauge?.let {
            val pace = (it.value ?: 0).toFloat()
            return when (it.kind) {
                Gauges.Kind.Shaker -> Scene(Shape.Flask, CYAN, if (it.steady) MINT else AMBER, pace = pace, under = true)
                Gauges.Kind.Stir -> Scene(Shape.Vortex, BLUE, if (it.steady) MINT else AMBER, pace = pace, under = true)
                // From a dim room to full sun is a factor of ten thousand: by its logarithm, as eyes do.
                Gauges.Kind.Light -> Scene(Shape.Sun, AMBER, 0xFFF3C0, fill = (kotlin.math.log10(pace + 1f) / 5f).coerceIn(0f, 1f), under = true)
            }
        }
        val (colour, accent) = when (phase) {
            Phase.Idle -> TEAL to WHITE
            Phase.Connecting -> CYAN to WHITE
            Phase.Listening -> BLUE to 0xA8F0FF
            Phase.Thinking -> VIOLET to PINK
            Phase.Speaking -> MINT to WHITE
            Phase.Error -> GREY to RED
        }
        if (open != null) return Scene(Shape.Ring, colour, AMBER, ring = open.step.toFloat() / open.steps.size, parts = open.steps.size)
        val ring = if (left >= 0f) left else -1f
        // Writing a lab entry: the notebook instead of the listening ball, and its pages move with the voice.
        if (note == Note.Open && (phase == Phase.Listening || phase == Phase.Thinking || phase == Phase.Connecting) ||
            note == Note.Left && phase == Phase.Idle && topic == null)
            return Scene(Shape.Book, if (note == Note.Left) AMBER else BLUE, if (note == Note.Left) WHITE else 0xA8F0FF, ring = ring, edge = AMBER)
        // While it is being told, and a moment longer.
        val about = topic?.takeIf { phase == Phase.Thinking || phase == Phase.Speaking || (phase == Phase.Idle && now - it.atMs < TOPIC_MS) }
        if (about != null) return when (about.shape) {
            Shape.Heart -> Scene(Shape.Heart, RED, PINK, pace = about.value, ring = ring, edge = AMBER)
            Shape.Hourglass -> Scene(Shape.Hourglass, TEAL, AMBER, fill = if (left >= 0f) left else 1f, ring = ring)
            Shape.Globe -> Scene(Shape.Globe, BLUE, MINT, ring = ring, edge = AMBER)      // it is searching online...
            Shape.Book -> Scene(Shape.Book, AMBER, WHITE, ring = ring, edge = AMBER)      // ...or in what is ours
            Shape.Battery -> Scene(Shape.Battery, TEAL, if (about.value < 0.2f) RED else MINT, fill = about.value, ring = ring, edge = AMBER)
            else -> Scene(about.shape, CYAN, WHITE, fill = about.value, ring = ring, edge = AMBER)
        }
        return Scene(when (phase) {
            Phase.Idle -> Shape.Phage; Phase.Connecting -> Shape.Swirl; Phase.Listening -> Shape.Sphere
            Phase.Thinking -> Shape.Helix; Phase.Speaking -> Shape.Wave; Phase.Error -> Shape.Dust
        }, colour, accent, ring = ring, edge = AMBER)
    }

    /** 8,400 lux means little to most: what it is like. */
    fun likeness(lux: Int) = when {
        lux < 20 -> "dark"; lux < 150 -> "dim room"; lux < 400 -> "living room"; lux < 1000 -> "office, bench"
        lux < 5000 -> "by a window"; lux < 20_000 -> "shade outdoors"; else -> "sunlight"
    }
}

private fun labelFor(phase: Phase, note: Note = Note.None) = when (phase) {
    Phase.Idle -> "Tap to talk"
    Phase.Connecting -> "Go ahead"   // the microphone is on, the server almost there
    Phase.Listening -> if (note == Note.Open) "Writing. Tap when done" else "Listening"
    Phase.Thinking -> if (note == Note.Open) "One moment" else "Thinking"
    Phase.Speaking -> "Tap to stop"
    Phase.Error -> "Tap to retry"
}

private val DIM = Color(0xFF7A8088)
private fun rgb(c: Int) = Color(0xFF000000L or c.toLong())

/** [alertOnly]: a printer alert's own conversation, over the lock screen (MainActivity, OverLock): that conversation and
 *  nothing else of Puck -- no fix, reading, protocol, lab note or pairing code, and no stopping Puck. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun PuckScreen(client: PuckClient, ambient: Boolean, inFront: Boolean, tap: () -> Unit, alertOnly: Boolean = false, stop: () -> Unit) {
    val phase by client.phase.collectAsState()
    val note by client.note.collectAsState()
    val heard by client.heard.collectAsState()
    val said by client.said.collectAsState()
    val code by client.pairCode.collectAsState()
    val torch by client.device.torch.collectAsState()
    val blackout by client.device.blackout.collectAsState()
    val red = Device.red(torch, blackout)
    val topic by client.topic.collectAsState()
    val protocolOpen by client.protocol.open.collectAsState()
    val open = protocolOpen.takeIf { !alertOnly }
    val gauge by client.gauges.gauge.collectAsState()
    val fixes by client.fixes.waiting.collectAsState()
    val sending by client.fixes.sending.collectAsState()
    val fixAnswer by client.fixes.answer.collectAsState()
    var fixOpen by remember { mutableStateOf(false) }   // opened from its line at the top, or when Puck says one waits
    val openWanted by client.fixes.openWanted.collectAsState()   // Puck said one is on this screen: open it once it's quiet
    val updates = client.updates
    val update = updates?.face?.collectAsState()?.value   // the app's own update, first thing at a wake (Updater)
    val updateSays = updates?.words?.collectAsState()?.value.orEmpty()
    val reading by client.readings.shown.collectAsState()
    var putAway by remember { mutableStateOf(0L) }   // the reading a tap is putting away (its id), while its words fade

    val context = LocalContext.current
    val haptic = LocalHapticFeedback.current
    var flash by remember { mutableStateOf("") }
    var cloud by remember { mutableStateOf<CloudView?>(null) }
    val opening = remember { java.util.concurrent.atomic.AtomicBoolean(true) }   // the first cloud since Puck opened, not one back from dimmed
    // Long enough to read: "The fix is in: I understand ... now." went by in 2.5 s like "Quiet" does.
    LaunchedEffect(flash) { if (flash.isNotEmpty()) { delay(flashMs(flash)); flash = "" } }
    LaunchedEffect(updateSays) { if (updateSays.isNotEmpty()) { flash = updateSays; updates?.said() } }
    val answered by client.fixes.answered.collectAsState()
    // Puck's answer, each time: once nobody is talking ("The fix is in" came over a connection they had just opened to
    // ask something, and covered "Listening": a review, 2026-12-21).
    var answersShown by remember { mutableIntStateOf(client.fixes.answered.value) }
    LaunchedEffect(answered, phase) {
        if (answered > answersShown && (phase == Phase.Idle || phase == Phase.Error)) {
            if (fixAnswer.isNotEmpty()) flash = fixAnswer
            answersShown = answered
        }
    }
    LaunchedEffect(fixOpen) { client.fixView(fixOpen) }   // (Puck holds the conversation open while it is up: with none open, one is made)
    LaunchedEffect(sending) { if (sending != null) { delay(Fixes.ANSWER_MS); client.fixes.unanswered() } }
    // Closed by a conversation, a protocol or a gauge coming up (each has the screen, and the taps, of its own).
    LaunchedEffect(fixes, phase, open, gauge) {
        if (fixes.isEmpty() || (phase != Phase.Idle && phase != Phase.Error) || open != null || gauge != null) fixOpen = false
    }
    // "It's waiting for you on your watch's screen": there it is, as soon as Puck has said so (session._fixes_to_watch).
    // Not over a question they have started asking meanwhile, nor a protocol or a gauge: then the line at the top waits,
    // and Puck needn't hold the conversation open for it.
    LaunchedEffect(openWanted, phase, fixes, open, gauge) {
        if (!openWanted) return@LaunchedEffect
        if (phase == Phase.Listening || phase == Phase.Connecting || open != null || gauge != null) {
            client.fixes.dropOpen()
            if (!fixOpen) client.fixView(false)
        } else if (fixes.isNotEmpty() && (phase == Phase.Idle || phase == Phase.Error)) {
            fixOpen = true
            client.fixes.dropOpen()
        }
    }

    // A reading is for the moment: its time running out puts it away, and so does a new question (the dots go back to
    // Puck to listen). Only that one: a newer reading that came meanwhile stays.
    LaunchedEffect(reading) {
        val r = reading ?: return@LaunchedEffect
        delay((r.untilMs - System.currentTimeMillis()).coerceAtLeast(0L))
        client.readings.dismiss(r.id)
    }
    LaunchedEffect(phase, reading) {
        val r = reading ?: return@LaunchedEffect
        if (phase == Phase.Listening || phase == Phase.Connecting) client.readings.dismiss(r.id)
    }
    // Tapped: the dots scatter and the words fade at once, then it goes and the dots fly back into Puck (gone in the
    // same frame as the tap, it would read as the tap not having been felt).
    LaunchedEffect(putAway) {
        val id = putAway
        if (id == 0L) return@LaunchedEffect
        delay(PUT_AWAY_MS)
        client.readings.dismiss(id)
        putAway = 0L
    }

    // The share of the first timer still to run, for the cloud; once a second is plenty.
    var left by remember { mutableFloatStateOf(-1f) }
    LaunchedEffect(ambient, inFront, phase) {
        while (!ambient && inFront) {
            val now = System.currentTimeMillis()
            left = Timers(context).all().filter { !it.ringing && it.endMs > now }.minByOrNull { it.endMs }
                ?.let { ((it.endMs - now) / (it.durationS * 1000f)).coerceIn(0f, 1f) } ?: -1f
            delay(1000)
        }
    }

    // Remembered for good, it kept the cloud at full speed until Puck was closed.
    LaunchedEffect(topic, phase) {
        val about = topic ?: return@LaunchedEffect
        if (phase == Phase.Idle || phase == Phase.Error) { delay(Looks.TOPIC_MS); client.forget(about) }
    }

    fun turned(what: Protocol.Moved) {
        when (what) {
            Protocol.Moved.Yes -> { haptic.performHapticFeedback(HapticFeedbackType.LongPress); cloud?.kick(1.6f) }
            else -> {
                Alert.nudge(context)
                flash = when (what) {
                    Protocol.Moved.Last -> "The last step. Say next to finish."
                    Protocol.Moved.First -> "The first step."
                    Protocol.Moved.Stale -> "You left it here. Again to go on."
                    else -> "Ask me for that one."
                }
            }
        }
    }

    // A flick of the wrist is the next step: only with a protocol up, in front, and the wrist raised. Not under the red
    // button's face: whoever has just stopped the machines shakes more than their wrist.
    val redState by client.red.state.collectAsState()
    val flicks = open != null && inFront && !ambient && gauge == null && torch.isEmpty() && !redState.open
    DisposableEffect(flicks) {
        val wrist = if (!flicks) null else Wrist(context.applicationContext, "the next step") {
            if (Timers(context).dismissRinging() || SystemClock.uptimeMillis() - Alert.quietedAt < 1500) Unit   // it was for the timer
            else turned(client.turn(1))
        }.also { it.start() }
        onDispose { wrist?.stop() }
    }

    // The fix's face: shown only while nothing else is going on -- never over a conversation, a protocol, a gauge, the
    // flashlight, a dimmed screen or a message. Over an error it is (the line that opens it is shown with one), and
    // reaching Puck for it ends the error (PuckClient.connectQuietly).
    val fix = fixes.firstOrNull()
    val fixShown = fix != null && fixOpen && !ambient && torch.isEmpty() && flash.isEmpty() &&
        (phase == Phase.Idle || phase == Phase.Error) && open == null && gauge == null && !alertOnly
    // A machine's reading (self.screen.reading): over Puck's answer about it, dimmed or not, but never over a fix
    // that was opened, a protocol, a gauge or the flashlight, nor while they are asking something new.
    val card = reading
    val readingShown = card != null && !fixShown && open == null && gauge == null && torch.isEmpty() &&
        phase != Phase.Listening && phase != Phase.Connecting && !alertOnly
    // The red button (RedButton): its spot is on every face of Puck's that a hand isn't on for something else, the lock
    // screen's own too; and what became of it is over everything but a light and a gauge, which that closes (freeze).
    val hasRed by client.red.has.collectAsState()
    val redShown = redState.open && gauge == null && torch.isEmpty()
    val redSpot = (hasRed || redState.open) && !ambient && gauge == null && torch.isEmpty()
    // (No timer's alert comes up over that face: what rings is said on it. TimerReceiver)
    var rings by remember { mutableStateOf("") }
    LaunchedEffect(redShown, ambient, inFront) {
        while (redShown && !ambient && inFront) {
            rings = Timers(context).all().filter { it.ringing }.map { it.label }.let { if (it.isEmpty()) "" else Timers.done(it) }
            delay(500)
        }
        rings = ""
    }
    LaunchedEffect(inFront, ambient) { if (inFront && !ambient) client.red.glance() }
    // The app's own update: over everything that it may come up in front of at all (Front.busy), and never over the red button's.
    val updateShown = update != null && !ambient && torch.isEmpty() && gauge == null && open == null && !redShown && !alertOnly
    val redAlarm = redShown && (redState.press == RedButton.Press.Unreached || redState.press == RedButton.Press.Never)
    var blink by remember { mutableStateOf(true) }
    LaunchedEffect(redAlarm) { blink = true; while (redAlarm) { delay(450); blink = !blink } }
    val talking = phase == Phase.Listening || phase == Phase.Thinking || phase == Phase.Speaking || phase == Phase.Connecting
    val redWatch = redState.watched(inFront, ambient, talking, hasRed)
    LaunchedEffect(redWatch) { client.red.watch(redWatch) }

    val taps = remember { Taps() }
    Box(Modifier.fillMaxSize().combinedClickable(
            interactionSource = remember { androidx.compose.foundation.interaction.MutableInteractionSource() },
            indication = null,   // the cloud answers a touch, not a grey square over it
            onClick = {
                when (taps.tap(SystemClock.uptimeMillis())) {
                    Taps.Means.Act -> when {
                        Timers(context).dismissRinging() -> Unit
                        // Beside the red button's face: it goes, and a line says that they are frozen. Not a finger that
                        // meant the button and missed, nor while an order is on its way (what comes of it may be "keep
                        // clear"); and while Puck talks or listens, a tap is for that, as ever.
                        redShown && (client.red.fresh || redState.press == RedButton.Press.Telling || redState.ordering.isNotEmpty()) -> cloud?.kick(0.6f)
                        redShown && !talking -> { client.red.putAway(); cloud?.kick(1f) }
                        // Beside "Not now": they want Puck. (Once it goes in, there is nothing left to tap for.)
                        updateShown -> if (update?.step == Updater.Step.GoingIn) cloud?.kick(0.6f) else {
                            cloud?.kick(1f); updates?.notNow(); if (!talking) tap() }
                        fixShown -> { fixOpen = false; cloud?.kick(0.6f) }   // a tap beside a fix's buttons: later, not talk
                        torch.isNotEmpty() -> client.device.torch.value = ""
                        client.gauges.close() -> Unit
                        // A reading up: the tap puts it away (and, while Puck is still telling it, stops it, as a tap
                        // then always does), never starts a new question.
                        readingShown && card != null -> {
                            if (putAway != card.id) { cloud?.kick(1.5f); putAway = card.id }
                            if (phase == Phase.Speaking || phase == Phase.Thinking) tap()
                        }
                        else -> { cloud?.kick(1f); tap() }
                    }
                    Taps.Means.Nothing -> Unit
                    Taps.Means.Quiet -> {
                        fixOpen = false
                        updates?.notNow()
                        client.hush("three taps")
                        Timers(context).dismissRinging()
                        client.device.torch.value = ""
                        client.gauges.close()
                        client.readings.clear()
                        flash = QUIET
                        haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                    }
                }
            },
            onLongClick = {   // Puck off: until it is opened again (not from over the lock screen, nor beside "Resume")
                if (!alertOnly && !redShown) {
                    flash = "Puck stopped"
                    stop()
                }
            }),
        contentAlignment = Alignment.Center) {

        val scene = when {
            redShown -> Looks.red(redState, blink)
            updateShown && update != null -> Looks.update(update)
            fixShown -> Looks.FIX
            readingShown && card != null -> Looks.reading(card)
            else -> Looks.scene(phase, topic, open, gauge, left, flash == QUIET, SystemClock.uptimeMillis(), if (alertOnly) Note.None else note)
        }
        if (ambient) Box(Modifier.fillMaxSize().redOnly(red)) {
            StillCloud(when {
                open != null || gauge != null || redShown -> null
                readingShown -> scene   // the curve, held still in grey: a glance at the wrist still reads it
                else -> scene.copy(shape = Shape.Phage, ring = -1f)
            })
        }
        else AndroidView(factory = { CloudView(it, opening = opening.getAndSet(false)).also { v -> cloud = v } }, modifier = Modifier.fillMaxSize(), onRelease = { it.run(false); cloud = null }, update = {
            it.scene = scene
            it.red = red   // its own surface: the red is in its shader, not in the layer the words are drawn through
            it.lively = phase != Phase.Idle && phase != Phase.Error || gauge != null || flash.isNotEmpty() || topic != null || redShown || updateShown
            it.run(inFront && torch.isEmpty())
        })
        LaunchedEffect(cloud) { client.level.collect { cloud?.level = it } }   // not through the screen's state: 16 times a second

        // Everything written on the screen, in one place, so that in blackout mode nothing written later can be
        // forgotten and come out white in a dark room.
        Box(Modifier.fillMaxSize().redOnly(red), contentAlignment = Alignment.Center) {
            val g = gauge; val o = open
            val frozen = if (redState.away && !ambient && !alertOnly) FrozenLine(
                redState.line(android.text.format.DateFormat.getTimeFormat(context).format(redState.asOf)),
                Color(if (redState.bad) 0xFFFF4D5E else if (redState.old) 0xFF9DB0AA else if (redState.told?.on == true) 0xFFFF4D5E else 0xFFFFB547)) {
                cloud?.kick(1f); client.red.bringBack() } else null
            // The theme's line spacing is a fixed 20 sp: with the words made smaller for a smaller screen and their lines
            // as far apart as before, a step of four lines stood twice as tall as its words. It goes with them.
            val spacing = LocalTextStyle.current.lineHeight
            ProvideTextStyle(if (spacing.isSpecified) TextStyle(lineHeight = spacing * screenScale()) else TextStyle()) {
                when {
                    g != null -> GaugeFace(g, ambient)
                    redShown -> RedFace(redState, locked = remember(redState) { client.lockedNow() }, ambient = ambient, talk = if (talking) labelFor(phase, note) else "", rings = rings,
                        fill = { share, colour -> cloud?.fill(share, colour) }, tooShort = { haptic.performHapticFeedback(HapticFeedbackType.LongPress) }) { what, only, ticket ->
                        haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                        cloud?.kick(1.6f)
                        client.red.order(what, only, ticket)
                    }
                    updateShown && update != null -> UpdateFace(update, listening = talking, spot = redSpot) {
                        haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                        cloud?.kick(1f)
                        updates?.notNow()
                    }
                    o != null -> ProtocolFace(o, phase, note, heard, said, flash, ambient, client, frozen, redSpot, ::turned)
                    fixShown && fix != null -> FixFace(fix, fixes.size, sending == fix.id, redSpot, armed = { cloud?.kick(1f) }) { approve ->
                        haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                        cloud?.kick(1.6f)
                        client.decideFix(fix.id, approve).let { if (it.isNotEmpty()) flash = it }
                    }
                    readingShown && card != null -> ReadingFace(card, ambient, leaving = putAway == card.id)
                    else -> Words(phase, if (alertOnly) Note.None else note, heard, said, flash, if (alertOnly) "" else code, rgb(scene.colour), ambient,
                        fixesWaiting = if (torch.isEmpty() && !alertOnly) fixes.size else 0, openFix = { cloud?.kick(1f); fixOpen = true },
                        frozen = frozen, spot = redSpot) {
                        cloud?.kick(1f); client.goOn()
                    }
                }
            }
            if (redSpot) RedSpotButton { client.freeze(); cloud?.kick(2f) }
        }
        if (torch.isNotEmpty()) {   // over everything; the taps still go to the box
            Canvas(Modifier.fillMaxSize()) { drawRect(if (torch == "red") Color.Red else Color.White) }
        }
    }
}

private const val QUIET = "Quiet"

private val RED_PAINT = androidx.compose.ui.graphics.Paint().apply {
    colorFilter = androidx.compose.ui.graphics.ColorFilter.colorMatrix(androidx.compose.ui.graphics.ColorMatrix(Device.RED_ONLY))
}

/** Blackout mode: what is drawn here comes out in red only (Device.RED_ONLY). What is see-through stays so.
 *  The timer alert is drawn through it too (Timers.kt): it is the screen most likely to light a dark room. */
internal fun Modifier.redOnly(on: Boolean): Modifier = if (!on) this else drawWithContent {
    drawIntoCanvas { canvas ->
        canvas.saveLayer(androidx.compose.ui.geometry.Rect(Offset.Zero, size), RED_PAINT)
        drawContent()
        canvas.restore()
    }
}

/** Puck's own words and the ones it heard, above and below the cloud. */
@Composable
private fun Words(phase: Phase, note: Note, heard: String, said: String, flash: String, code: String, colour: Color, ambient: Boolean,
                  fixesWaiting: Int = 0, openFix: () -> Unit = {}, frozen: FrozenLine? = null, spot: Boolean = false, goOn: () -> Unit) {
    val k = screenScale()
    Column(Modifier.fillMaxSize().padding(horizontal = 38.dp * k, vertical = 18.dp * k), horizontalAlignment = Alignment.CenterHorizontally) {
        TimerLine(ambient)
        if (frozen != null) Frozen(frozen)
        else if (code.isNotEmpty() && (phase == Phase.Idle || phase == Phase.Error)) {
            Text("puck-net pair $code", fontSize = 12.sp * k, color = if (ambient) DIM else Color(0xFFFFB547))
        } else if (fixesWaiting > 0 && !ambient && (phase == Phase.Idle || phase == Phase.Error)) {
            // At the top, away from "Tap to talk": opening it is a tap of its own, never a stray one.
            Text(if (fixesWaiting > 1) "$fixesWaiting fixes are waiting \u203a" else "A fix is waiting \u203a", fontSize = 12.sp * k,
                color = Color(0xFFFFB547), modifier = Modifier.clickable(onClick = openFix).padding(horizontal = 8.dp * k, vertical = 4.dp * k))
        }
        if (heard.isNotEmpty()) {
            Text(heard, fontSize = 11.sp * k, color = if (ambient) DIM else Color(0xFF9DB0AA), maxLines = 2,   // (as wide as the round screen is up there)
                overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp * k))
        }
    }
    val cutOff = note == Note.Left && flash.isEmpty() && (phase == Phase.Idle || phase == Phase.Error)
    val words = flash.ifEmpty { said.ifEmpty { if (cutOff) "Pick up the lab note?" else "" } }
    // Beside the red button ([spot]) the lines are shorter, and closer together, so that there is one more in the same room.
    val side = if (spot) 55.dp else 40.dp
    Column(Modifier.fillMaxSize().padding(start = side * k, end = side * k, bottom = 24.dp * k), verticalArrangement = Arrangement.Bottom,
        horizontalAlignment = Alignment.CenterHorizontally) {
        Text(words.ifEmpty { labelFor(phase, note) }, fontSize = (if (words.isNotEmpty()) 12.sp else 13.sp) * k,
            lineHeight = if (spot) 15.sp * k else TextUnit.Unspecified,
            color = if (ambient) DIM else if (words.isNotEmpty()) Color.White else colour, maxLines = (if (cutOff) 2 else 3) + if (spot) 1 else 0,
            overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center)
        if (cutOff && !ambient) Button("Go on", Modifier.padding(top = 4.dp * k), act = goOn)
    }
}

/** The red button's face, put away while there is still something to say of it: at the top, where a tap opens it again. */
private class FrozenLine(val words: String, val colour: Color, val open: () -> Unit)

@Composable
private fun Frozen(line: FrozenLine) {
    val k = screenScale()
    Text(line.words + " \u203a", fontSize = 12.sp * k, color = line.colour, maxLines = 1, overflow = TextOverflow.Ellipsis,
        modifier = Modifier.clickable(onClick = line.open).padding(horizontal = 8.dp * k, vertical = 4.dp * k))
}

/**
 * How much smaller or bigger Puck's words and the room round them are than on the 240 dp screen they were laid out on
 * (the Pixel Watch 4): the same as the tile's (TileFace.scale), 0.825 on a 40 mm Galaxy Watch. The cloud fills any
 * screen by itself; with the words and their gaps going with it, the screen is the same picture, only smaller, and
 * nothing written lands on something else that didn't at 240 dp (a long step ran into its own heading and button there).
 */
@Composable
internal fun screenScale(): Float = TileFace.scale(LocalConfiguration.current.screenWidthDp.toFloat())

@Composable
private fun Button(words: String, modifier: Modifier = Modifier, colour: Color = Color(0xFFFFB547), small: Boolean = false, act: () -> Unit) {
    val k = screenScale()
    Text(words, fontSize = (if (small) 13.sp else 14.sp) * k, color = Color.Black, modifier = modifier.background(colour, RoundedCornerShape(14.dp * k))
        .clickable(onClick = act).padding(horizontal = (if (small) 9.dp else 12.dp) * k, vertical = 6.dp * k))
}

/**
 * A fix to Puck's own code, waiting for a yes or no: the words it will understand, what it will do for them, and how it
 * was checked. Opened from its line at the top, or by itself when Puck says one is waiting; a tap anywhere else closes
 * it. Approve and Decline each ask for a second tap at the top, half a second later at the earliest: a tap meant to talk,
 * or a double tap, must never ship code, and now that the face can open by itself, never set a good fix aside either.
 * The cloud makes way, as a ring at the edge (Looks.FIX), and each part keeps to a band of its own, one under the other:
 * laid over each other, the words ran through the cloud and their last line sat on the buttons (a photo, 2026-12-21).
 * Puck's words, what it will do and the tests are what matters; which file changed is in the fix's own record. Beside the
 * red button ([spot]) the two are further left: a finger on the right of "Approve" would have paused a print.
 */
@Composable
private fun FixFace(f: Fixes.Fix, of: Int, sending: Boolean, spot: Boolean, armed: () -> Unit, decide: (Boolean) -> Unit) {
    val k = screenScale()
    var sureAt by remember(f.id) { mutableStateOf(0L) }
    var approving by remember(f.id) { mutableStateOf(true) }   // which of the two the tap at the top is for
    LaunchedEffect(sureAt) { if (sureAt > 0) { delay(3000); sureAt = 0 } }
    // (the buttons well above the bottom edge, where the round screen is wide enough for both, and away from "Tap to talk")
    Column(Modifier.fillMaxSize().padding(top = 16.dp * k, bottom = 40.dp * k), horizontalAlignment = Alignment.CenterHorizontally) {
        Box(Modifier.height(34.dp * k), contentAlignment = Alignment.Center) {   // the same height either way: nothing below moves
            if (sureAt > 0 && !sending) {
                Button(if (approving) "Tap to approve" else "Tap to decline", colour = if (approving) Color.White else Color(0xFF9DB0AA)) {
                    val at = sureAt   // (0: its three seconds are over, whatever the screen still shows)
                    if (at > 0 && SystemClock.uptimeMillis() - at >= SURE_AFTER_MS) { sureAt = 0; decide(approving) }
                    else if (at > 0) armed()   // (too soon after the first tap: it answers, and waits for a deliberate one)
                }
            } else {
                Text(if (of > 1) "A fix to my code \u00b7 1 of $of" else "A fix to my code", fontSize = 12.sp * k, color = Color(0xFFFFB547))
            }
        }
        // (the theme's 20 sp between lines stood the small words twice as far apart as they are tall)
        Column(Modifier.weight(1f).padding(horizontal = 30.dp * k), verticalArrangement = Arrangement.Center,
            horizontalAlignment = Alignment.CenterHorizontally) {
            Text("\u201c${f.heard}\u201d", fontSize = 13.sp * k, lineHeight = 16.sp * k, color = Color.White, textAlign = TextAlign.Center,
                maxLines = 3, overflow = TextOverflow.Ellipsis)
            Text("I'll ${f.does}", fontSize = 11.sp * k, lineHeight = 14.sp * k, color = Color(0xFF5EF2D6), textAlign = TextAlign.Center,
                maxLines = 3, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 6.dp * k))
            if (f.checked.isNotEmpty()) {
                Text(f.checked, fontSize = 9.sp * k, lineHeight = 12.sp * k, color = DIM, textAlign = TextAlign.Center, maxLines = 2,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 6.dp * k))
            }
        }
        Box(Modifier.height(30.dp * k), contentAlignment = Alignment.Center) {
            if (sending) Text("Sending\u2026", fontSize = 12.sp * k, color = DIM)
            else Row(Modifier.padding(end = (if (spot) 36.dp else 0.dp) * k), horizontalArrangement = Arrangement.spacedBy(6.dp * k)) {
                Button("Decline", colour = Color(0xFF9DB0AA), small = true) { approving = false; sureAt = SystemClock.uptimeMillis(); armed() }
                Button("Approve", colour = Color(0xFF5EF2D6), small = true) { approving = true; sureAt = SystemClock.uptimeMillis(); armed() }
            }
        }
    }
}

/**
 * The app's own update, on the screen before it goes in and until it does (Updater): the ring at the edge is as much of it as is
 * here. Whoever needs Puck now has two ways out of it, and with the microphone on ([listening]) the first is only to talk. A tap
 * that was still for Puck, before this came up, isn't one for the button.
 */
@Composable
private fun UpdateFace(u: Updater.Face, listening: Boolean, spot: Boolean, notNow: () -> Unit) {
    val k = screenScale()
    val since = remember { SystemClock.uptimeMillis() }
    val going = u.step == Updater.Step.GoingIn
    Column(Modifier.fillMaxSize().padding(start = 30.dp * k, end = 30.dp * k, bottom = 20.dp * k), verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally) {
        Text("Updating to ${u.version}", fontSize = 17.sp * k, lineHeight = 21.sp * k, fontWeight = FontWeight.Medium, color = Color.White, textAlign = TextAlign.Center)
        Text(if (listening && !going) "Need me now? Just talk." else "Back in a few seconds", fontSize = 12.sp * k, lineHeight = 16.sp * k,
            color = Color(0xFF5EF2D6), textAlign = TextAlign.Center, modifier = Modifier.padding(top = 6.dp * k))
    }
    if (!going) Box(Modifier.fillMaxSize().padding(bottom = 38.dp * k, end = (if (spot) 36.dp else 0.dp) * k), contentAlignment = Alignment.BottomCenter) {
        Button("Not now", colour = Color(0xFF9DB0AA)) { if (SystemClock.uptimeMillis() - since >= SURE_AFTER_MS) notNow() }
    }
}

private const val SURE_AFTER_MS = 500L
private const val ARROW = 72f   // dp: how high the place is that a finger turns a protocol's step with

/** How long a message stays on the screen: 2.5 s, and a moment more for each word past the first few. */
internal fun flashMs(words: String): Long = (2500L + 55L * (words.length - 40).coerceAtLeast(0)).coerceAtMost(7000L)

/** A protocol's step, big enough for an arm's length, its timer, and an arrow each way for a bare finger. */
@Composable
private fun ProtocolFace(o: Protocol.Open, phase: Phase, note: Note, heard: String, said: String, flash: String, ambient: Boolean, client: PuckClient,
                         frozen: FrozenLine? = null, spot: Boolean = false, turned: (Protocol.Moved) -> Unit) {
    // Puck saying something other than the step takes its place for as long as it lasts.
    val other = said.takeIf { it.isNotEmpty() && (phase == Phase.Speaking || phase == Phase.Error) && !it.contains(o.now.cue.take(24), ignoreCase = true) }
    val middle = other ?: o.now.cue.ifEmpty { "Step ${o.step}" }
    val k = screenScale()
    // Whether the step's timer runs, looked at again each second as TimerLine does: it ends without a word to this screen.
    val look = remember { mutableIntStateOf(0) }
    LaunchedEffect(ambient) { while (!ambient) { delay(1000); look.intValue++ } }
    val timerWaits = o.now.seconds > 0 && look.intValue.let { !client.stepTimerRuns(o) }
    Column(Modifier.fillMaxSize().padding(horizontal = 34.dp * k, vertical = 20.dp * k), horizontalAlignment = Alignment.CenterHorizontally) {
        Text("${o.step} of ${o.steps.size}", fontSize = 13.sp * k, color = if (ambient) DIM else Color(0xFFFFB547))
        if (frozen != null) Frozen(frozen) else TimerLine(ambient)
    }
    Text(middle, fontSize = (when { middle.length < 40 -> 19.sp; middle.length < 75 -> 16.sp; else -> 14.sp }) * k, fontWeight = FontWeight.Medium,
        color = if (ambient) Color(0xFFA0A6AE) else Color.White, textAlign = TextAlign.Center, maxLines = 6, overflow = TextOverflow.Ellipsis,
        modifier = Modifier.padding(horizontal = 36.dp * k))
    Column(Modifier.fillMaxSize().padding(horizontal = 46.dp * k, vertical = 18.dp * k), verticalArrangement = Arrangement.Bottom, horizontalAlignment = Alignment.CenterHorizontally) {
        val seconds = o.now.seconds
        when {
            flash.isNotEmpty() -> Text(flash, fontSize = 12.sp * k, color = Color.White, textAlign = TextAlign.Center, maxLines = 2)
            phase == Phase.Thinking && heard.isNotEmpty() -> Text(heard, fontSize = 11.sp * k, color = Color(0xFF9DB0AA), maxLines = 1, overflow = TextOverflow.Ellipsis)
            phase != Phase.Idle -> Text(labelFor(phase, note), fontSize = 12.sp * k, color = Color(0xFF9DB0AA))
            // (short beside the red button: its right end was under that)
            !ambient && note == Note.Left -> Button(if (spot) "Note: go on" else "Go on with the note") { client.goOn() }
            !ambient && timerWaits -> Button("Start " + length(seconds)) { client.startStepTimer(); look.intValue++ }
            !ambient -> Text("Flick, or say next", fontSize = 11.sp * k, color = DIM)
        }
    }
    if (!ambient && (phase == Phase.Idle || phase == Phase.Error)) {   // while it talks, a tap anywhere means: stop
        Box(Modifier.fillMaxSize()) {
            for ((by, mark, side) in listOf(Triple(-1, "‹", Alignment.CenterStart), Triple(1, "›", Alignment.CenterEnd))) {
                // The arrow goes with the screen, the place a finger lands on doesn't: fingers stay the size they are. It
                // ends above the red button ([spot]): the arrow stays where it is, and there is more of the place over it.
                val up = if (by > 0 && spot) (ARROW / 2 + 2f - RedSpot.top(k)).coerceAtLeast(0f).dp else 0.dp
                Box(Modifier.align(side).offset(y = -up).size(width = 34.dp, height = ARROW.dp).clickable { turned(client.turn(by)) }, contentAlignment = Alignment.Center) {
                    Text(mark, fontSize = 26.sp * k, color = if (by < 0 && o.step == 1) Color(0xFF3A3F46) else Color(0xFF9DB0AA), modifier = Modifier.offset(y = up))
                }
            }
        }
    }
}

private fun length(s: Int) = when {
    s % 3600 == 0 -> "${s / 3600} h"; s >= 3600 -> "${s / 3600} h ${s % 3600 / 60} min"
    s % 60 == 0 -> "${s / 60} min"; s > 60 -> "${s / 60}:%02d".format(s % 60); else -> "$s s"
}

@Composable
private fun GaugeFace(g: Gauges.Gauge, ambient: Boolean) {
    val k = screenScale()
    Column(Modifier.fillMaxSize().padding(top = 20.dp * k), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(when (g.kind) { Gauges.Kind.Shaker -> "Shaker"; Gauges.Kind.Stir -> "Stir plate"; Gauges.Kind.Light -> "Light" }, fontSize = 12.sp * k, color = DIM)
        Text(g.value?.let { "%,d".format(it) } ?: "–", fontSize = 34.sp * k, fontWeight = FontWeight.Medium,
            color = if (ambient || !g.steady) Color(0xFF9DB0AA) else Color.White)
    }
    Column(Modifier.fillMaxSize().padding(start = 46.dp * k, end = 46.dp * k, bottom = 20.dp * k), verticalArrangement = Arrangement.Bottom, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(when {
            g.kind == Gauges.Kind.Light -> "lux" + (g.value?.let { ": " + Looks.likeness(it) } ?: "")
            g.value == null -> if (g.kind == Gauges.Kind.Shaker) "Strap me to the platform" else "Hold me a hand's width from it"
            g.steady -> "rpm" + (g.orbitMm?.let { ", $it mm circle" } ?: "")
            else -> "rpm, the last steady speed"
        }, fontSize = 12.sp * k, color = if (ambient) DIM else Color.White, textAlign = TextAlign.Center, maxLines = 2)
    }
}

private const val PUT_AWAY_MS = 220L

/**
 * A machine's reading: what was measured and the number, above the curve the cloud's dots have become (Looks.reading,
 * where Readings.LEFT..TOP puts it), its marks' labels under the curve's foot, then the short lines and, in amber, a
 * warning. Each in a band of its own on the round screen, nothing written over the dots. With no curve the number has
 * the middle. Put away by a tap, the words fade while the dots scatter ([leaving]).
 */
@Composable
private fun ReadingFace(card: Readings.Card, ambient: Boolean, leaving: Boolean) {
    val k = screenScale()
    val fade by animateFloatAsState(if (leaving) 0f else 1f, tween(PUT_AWAY_MS.toInt()), label = "reading")
    val teal = if (ambient) DIM else Color(0xFF5EF2D6)
    val curved = card.path != null
    Box(Modifier.fillMaxSize().graphicsLayer { alpha = fade }) {
        Column(Modifier.fillMaxSize().padding(top = (if (curved) 17.dp else 0.dp) * k, start = 36.dp * k, end = 36.dp * k),
            verticalArrangement = if (curved) Arrangement.Top else Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
            if (card.title.isNotEmpty()) {
                Text(card.title, fontSize = 11.sp * k, lineHeight = 14.sp * k, color = if (ambient) DIM else Color(0xFF9DB0AA),
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (card.value.isNotEmpty()) Row(verticalAlignment = Alignment.Bottom) {
                Text(card.value, fontSize = (if (curved) 30.sp else 36.sp) * k, fontWeight = FontWeight.Medium, maxLines = 1,
                    color = if (ambient) Color(0xFFA0A6AE) else Color.White, modifier = Modifier.alignByBaseline())
                if (card.unit.isNotEmpty()) {
                    Text(" " + card.unit, fontSize = 12.sp * k, color = teal, maxLines = 1, modifier = Modifier.alignByBaseline())
                }
            }
        }
        if (curved && card.marks.isNotEmpty()) {
            val density = LocalDensity.current
            val paint = remember(k, ambient, density) {
                android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
                    textAlign = android.graphics.Paint.Align.CENTER
                    textSize = with(density) { (8.5f * k).sp.toPx() }
                    color = (if (ambient) 0xFF5A5F66 else 0xFF7A8088).toInt()
                }
            }
            Canvas(Modifier.fillMaxSize()) {   // the cloud's space on this screen: x right, y up, -1..1 edge to edge
                val y = (1f - (Readings.BOTTOM - MARKS_BELOW)) / 2f * size.height
                for (m in card.marks) drawContext.canvas.nativeCanvas.drawText(m.label, (m.x + 1f) / 2f * size.width, y, paint)
            }
        }
        Column(Modifier.fillMaxSize().padding(start = 44.dp * k, end = 44.dp * k, bottom = 20.dp * k), verticalArrangement = Arrangement.Bottom,
            horizontalAlignment = Alignment.CenterHorizontally) {
            for (line in card.lines) {
                Text(line, fontSize = 12.sp * k, lineHeight = 15.sp * k, color = teal, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (card.note.isNotEmpty()) {
                Text(card.note, fontSize = 10.sp * k, lineHeight = 13.sp * k, color = if (ambient) DIM else Color(0xFFFFB547),
                    maxLines = if (card.lines.size < 3) 2 else 1, overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center,
                    modifier = Modifier.padding(top = 2.dp * k))
            }
        }
    }
}

/** How far under the curve's foot its marks' labels stand, in the cloud's space (the dotted marks end just below the foot). */
private const val MARKS_BELOW = 0.085f

/** Dimmed: the cloud holds still, few dots, all grey (AMOLED: only lit pixels cost anything). */
@Composable
private fun StillCloud(scene: Scene?) {
    if (scene == null) return
    val still = remember(scene.shape, scene.path) { Cloud(500).apply { step(0f, scene, 0f) } }
    Canvas(Modifier.fillMaxSize()) {
        for (i in 0 until still.count) {
            val k = i * Cloud.FLOATS
            drawCircle(Color(0xFF5A5F66), radius = 1.2f, center = Offset((still.dots[k] + 1) * size.width / 2, (1 - still.dots[k + 1]) * size.height / 2))
        }
    }
}
