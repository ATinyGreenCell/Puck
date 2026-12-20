package net.puck.watch

import android.os.SystemClock
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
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
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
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

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun PuckScreen(client: PuckClient, ambient: Boolean, inFront: Boolean, tap: () -> Unit, stop: () -> Unit) {
    val phase by client.phase.collectAsState()
    val note by client.note.collectAsState()
    val heard by client.heard.collectAsState()
    val said by client.said.collectAsState()
    val code by client.pairCode.collectAsState()
    val torch by client.device.torch.collectAsState()
    val blackout by client.device.blackout.collectAsState()
    val red = Device.red(torch, blackout)
    val topic by client.topic.collectAsState()
    val open by client.protocol.open.collectAsState()
    val gauge by client.gauges.gauge.collectAsState()

    val context = LocalContext.current
    val haptic = LocalHapticFeedback.current
    var flash by remember { mutableStateOf("") }
    var cloud by remember { mutableStateOf<CloudView?>(null) }
    val opening = remember { java.util.concurrent.atomic.AtomicBoolean(true) }   // the first cloud since Puck opened, not one back from dimmed
    LaunchedEffect(flash) { if (flash.isNotEmpty()) { delay(2500); flash = "" } }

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

    // A flick of the wrist is the next step: only with a protocol up, in front, and the wrist raised.
    val flicks = open != null && inFront && !ambient && gauge == null && torch.isEmpty()
    DisposableEffect(flicks) {
        val wrist = if (!flicks) null else Wrist(context.applicationContext, "the next step") {
            if (Timers(context).dismissRinging() || SystemClock.uptimeMillis() - Alert.quietedAt < 1500) Unit   // it was for the timer
            else turned(client.turn(1))
        }.also { it.start() }
        onDispose { wrist?.stop() }
    }

    val taps = remember { Taps() }
    Box(Modifier.fillMaxSize().combinedClickable(
            interactionSource = remember { androidx.compose.foundation.interaction.MutableInteractionSource() },
            indication = null,   // the cloud answers a touch, not a grey square over it
            onClick = {
                when (taps.tap(SystemClock.uptimeMillis())) {
                    Taps.Means.Act -> when {
                        Timers(context).dismissRinging() -> Unit
                        torch.isNotEmpty() -> client.device.torch.value = ""
                        client.gauges.close() -> Unit
                        else -> { cloud?.kick(1f); tap() }
                    }
                    Taps.Means.Nothing -> Unit
                    Taps.Means.Quiet -> {
                        client.hush("three taps")
                        Timers(context).dismissRinging()
                        client.device.torch.value = ""
                        client.gauges.close()
                        flash = QUIET
                        haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                    }
                }
            },
            onLongClick = {   // Puck off: until it is opened again
                flash = "Puck stopped"
                stop()
            }),
        contentAlignment = Alignment.Center) {

        val scene = Looks.scene(phase, topic, open, gauge, left, flash == QUIET, SystemClock.uptimeMillis(), note)
        if (ambient) Box(Modifier.fillMaxSize().redOnly(red)) {
            StillCloud(if (open != null || gauge != null) null else scene.copy(shape = Shape.Phage, ring = -1f))
        }
        else AndroidView(factory = { CloudView(it, opening = opening.getAndSet(false)).also { v -> cloud = v } }, modifier = Modifier.fillMaxSize(), onRelease = { it.run(false); cloud = null }, update = {
            it.scene = scene
            it.red = red   // its own surface: the red is in its shader, not in the layer the words are drawn through
            it.lively = phase != Phase.Idle && phase != Phase.Error || gauge != null || flash.isNotEmpty() || topic != null
            it.run(inFront && torch.isEmpty())
        })
        LaunchedEffect(cloud) { client.level.collect { cloud?.level = it } }   // not through the screen's state: 16 times a second

        // Everything written on the screen, in one place, so that in blackout mode nothing written later can be
        // forgotten and come out white in a dark room.
        Box(Modifier.fillMaxSize().redOnly(red), contentAlignment = Alignment.Center) {
            val g = gauge; val o = open
            // The theme's line spacing is a fixed 20 sp: with the words made smaller for a smaller screen and their lines
            // as far apart as before, a step of four lines stood twice as tall as its words. It goes with them.
            val spacing = LocalTextStyle.current.lineHeight
            ProvideTextStyle(if (spacing.isSpecified) TextStyle(lineHeight = spacing * screenScale()) else TextStyle()) {
                when {
                    g != null -> GaugeFace(g, ambient)
                    o != null -> ProtocolFace(o, phase, note, heard, said, flash, ambient, client, ::turned)
                    else -> Words(phase, note, heard, said, flash, code, rgb(scene.colour), ambient) { cloud?.kick(1f); client.goOn() }
                }
            }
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
                  goOn: () -> Unit) {
    val k = screenScale()
    Column(Modifier.fillMaxSize().padding(horizontal = 38.dp * k, vertical = 18.dp * k), horizontalAlignment = Alignment.CenterHorizontally) {
        TimerLine(ambient)
        if (code.isNotEmpty() && (phase == Phase.Idle || phase == Phase.Error)) {
            Text("puck-net pair $code", fontSize = 12.sp * k, color = if (ambient) DIM else Color(0xFFFFB547))
        }
        if (heard.isNotEmpty()) {
            Text(heard, fontSize = 11.sp * k, color = if (ambient) DIM else Color(0xFF9DB0AA), maxLines = 2,
                overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
        }
    }
    val cutOff = note == Note.Left && flash.isEmpty() && (phase == Phase.Idle || phase == Phase.Error)
    val words = flash.ifEmpty { said.ifEmpty { if (cutOff) "Pick up the lab note?" else "" } }
    Column(Modifier.fillMaxSize().padding(start = 40.dp * k, end = 40.dp * k, bottom = 24.dp * k), verticalArrangement = Arrangement.Bottom,
        horizontalAlignment = Alignment.CenterHorizontally) {
        Text(words.ifEmpty { labelFor(phase, note) }, fontSize = (if (words.isNotEmpty()) 12.sp else 13.sp) * k,
            color = if (ambient) DIM else if (words.isNotEmpty()) Color.White else colour, maxLines = if (cutOff) 2 else 3,
            overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center)
        if (cutOff && !ambient) Button("Go on", Modifier.padding(top = 4.dp * k), goOn)
    }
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
private fun Button(words: String, modifier: Modifier = Modifier, act: () -> Unit) {
    val k = screenScale()
    Text(words, fontSize = 14.sp * k, color = Color.Black, modifier = modifier.background(Color(0xFFFFB547), RoundedCornerShape(14.dp * k))
        .clickable(onClick = act).padding(horizontal = 12.dp * k, vertical = 6.dp * k))
}

/** A protocol's step, big enough for an arm's length, its timer, and an arrow each way for a bare finger. */
@Composable
private fun ProtocolFace(o: Protocol.Open, phase: Phase, note: Note, heard: String, said: String, flash: String, ambient: Boolean, client: PuckClient,
                         turned: (Protocol.Moved) -> Unit) {
    // Puck saying something other than the step takes its place for as long as it lasts.
    val other = said.takeIf { it.isNotEmpty() && (phase == Phase.Speaking || phase == Phase.Error) && !it.contains(o.now.cue.take(24), ignoreCase = true) }
    val middle = other ?: o.now.cue.ifEmpty { "Step ${o.step}" }
    val k = screenScale()
    Column(Modifier.fillMaxSize().padding(horizontal = 34.dp * k, vertical = 20.dp * k), horizontalAlignment = Alignment.CenterHorizontally) {
        Text("${o.step} of ${o.steps.size}", fontSize = 13.sp * k, color = if (ambient) DIM else Color(0xFFFFB547))
        TimerLine(ambient)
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
            !ambient && note == Note.Left -> Button("Go on with the note") { client.goOn() }
            !ambient && seconds > 0 && o.timerAt != o.step -> Button("Start " + length(seconds)) { client.startStepTimer() }
            !ambient -> Text("Flick, or say next", fontSize = 11.sp * k, color = DIM)
        }
    }
    if (!ambient && (phase == Phase.Idle || phase == Phase.Error)) {   // while it talks, a tap anywhere means: stop
        Box(Modifier.fillMaxSize()) {
            for ((by, mark, side) in listOf(Triple(-1, "‹", Alignment.CenterStart), Triple(1, "›", Alignment.CenterEnd))) {
                // The arrow goes with the screen, the place a finger lands on doesn't: fingers stay the size they are.
                Box(Modifier.align(side).size(width = 34.dp, height = 72.dp).clickable { turned(client.turn(by)) }, contentAlignment = Alignment.Center) {
                    Text(mark, fontSize = 26.sp * k, color = if (by < 0 && o.step == 1) Color(0xFF3A3F46) else Color(0xFF9DB0AA))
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

/** Dimmed: the cloud holds still, few dots, all grey (AMOLED: only lit pixels cost anything). */
@Composable
private fun StillCloud(scene: Scene?) {
    if (scene == null) return
    val still = remember(scene.shape) { Cloud(500).apply { step(0f, scene, 0f) } }
    Canvas(Modifier.fillMaxSize()) {
        for (i in 0 until still.count) {
            val k = i * Cloud.FLOATS
            drawCircle(Color(0xFF5A5F66), radius = 1.2f, center = Offset((still.dots[k] + 1) * size.width / 2, (1 - still.dots[k + 1]) * size.height / 2))
        }
    }
}
