package net.puck.watch

import android.os.SystemClock
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.waitForUpOrCancellation
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.input.pointer.AwaitPointerEventScope
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.wear.compose.material.Text
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlin.math.cos
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * The red button: where it is, and what it looks like. At four o'clock on the tile and on every screen of Puck's, always the
 * same place: below the crown, clear of the words and as far as it goes from a protocol's arrow to the next step. Dots, as
 * everything of Puck's is: a rim, and a round head in it.
 */
object RedSpot {
    /** Its middle, right of the screen's and below it, on a 240 dp screen (times TileFace.scale on another). */
    const val RIGHT = 80f
    const val DOWN = 54f
    /** Across, there. */
    const val SIZE = 30f
    /** What a finger may hit, across: no smaller than a finger on a smaller screen. */
    fun touch(k: Float) = (52f * k).coerceAtLeast(44f)
    /** Its upper edge, below the screen's middle: what else a finger is meant to hit ends there. A touch that was for something
     *  else would pause a print. */
    fun top(k: Float) = DOWN * k - touch(k) / 2

    private const val HEAD = 46
    private const val RIM = 22

    private fun glow(size: Int, red: Boolean): Portrait.Glow {
        val g = Portrait.Glow(size, red)
        val half = size / 2f
        for (i in 0 until HEAD) {   // evenly over the disc, as a sunflower's seeds; whiter towards the middle
            val r = 0.58f * sqrt((i + 0.5f) / HEAD); val th = i * 2.399963f
            val hot = (1f - r / 0.58f) * 0.3f
            g.dot(half + r * cos(th) * half, half + r * sin(th) * half, 0.18f * half, 0.95f, 0.14f + hot, 0.2f + hot)
        }
        for (i in 0 until RIM) {
            val th = i * 6.2831853f / RIM
            g.dot(half + 0.87f * cos(th) * half, half + 0.87f * sin(th) * half, 0.13f * half, 0.95f, 0.24f, 0.3f)
        }
        return g
    }

    /** [size] pixels square, each dot as the cloud's are (Portrait), see-through where there is none. [red]: blackout mode. */
    fun pixels(size: Int, red: Boolean = false): IntArray = glow(size, red).over()

    fun png(size: Int, red: Boolean = false): ByteArray = Portrait.encode(pixels(size, red), size, alpha = true)
}

private val RED = Color(0xFFFF4D5E)
private val TEAL = Color(0xFF5EF2D6)
private val AMBER = Color(0xFFFFB547)
private val BLUE = Color(0xFFA8F0FF)
private val SOFT = Color(0xFF9DB0AA)
private val DIM = Color(0xFF7A8088)
private val DIMMED = Color(0xFFA0A6AE)
/** Across, each of the two buttons that are held down, in dp on a 240 dp screen: always the same, whatever is written on it. */
private const val HELD_WIDE = 74

/** The rest of this touch is nobody else's: no talk, and nothing held down. */
private suspend fun AwaitPointerEventScope.untilUp() {
    do {
        val e = awaitPointerEvent()
        e.changes.forEach { it.consume() }
    } while (e.changes.any { it.pressed })
}

/** The button on Puck's screen. It acts as the finger comes down, and flares up. */
@Composable
internal fun RedSpotButton(modifier: Modifier = Modifier, press: () -> Unit) {
    val k = screenScale()
    val px = with(LocalDensity.current) { (RedSpot.SIZE * k).dp.roundToPx() }
    val image = remember(px) {
        android.graphics.Bitmap.createBitmap(RedSpot.pixels(px), px, px, android.graphics.Bitmap.Config.ARGB_8888).asImageBitmap()
    }
    val flare = remember { Animatable(0f) }
    val scope = rememberCoroutineScope()
    val act by rememberUpdatedState(press)
    Box(modifier.offset((RedSpot.RIGHT * k).dp, (RedSpot.DOWN * k).dp).size(RedSpot.touch(k).dp).clip(CircleShape)   // (its corners are a neighbour's)
        .semantics { contentDescription = "Freeze the machines"; role = Role.Button; onClick { act(); true } }
        .pointerInput(Unit) {
            awaitEachGesture {
                awaitFirstDown().consume()
                act()
                scope.launch { flare.snapTo(1f); flare.animateTo(0f, tween(450)) }
                untilUp()
            }
        }, contentAlignment = Alignment.Center) {
        Canvas(Modifier.size((RedSpot.SIZE * k).dp)) {
            val f = flare.value
            val grown = (size.width * (1f + 0.45f * f)).roundToInt()
            val at = IntOffset(((size.width - grown) / 2).roundToInt(), ((size.height - grown) / 2).roundToInt())
            drawImage(image, dstOffset = at, dstSize = IntSize(grown, grown))
            if (f > 0f) drawImage(image, dstOffset = at, dstSize = IntSize(grown, grown), alpha = f)
        }
    }
}

/**
 * What became of the red button: every machine and how it stands, Resume and Kill, which are held down for a moment (the dots
 * at the screen's edge fill up meanwhile, where no finger covers them), or, when Puck can't be reached, that and nothing
 * else. A machine that is tapped is the one they are for, and says so on them; tapped again, they are for all of them. A tap
 * beside it all puts the face away (PuckScreen). [locked]: a stop is anybody's, the rest needs the watch unlocked. [talk]: what
 * Puck is doing in a conversation that is open under it. [rings]: a timer that is done, whose own alert stays away from here.
 * Dimmed ([ambient]), nobody looks at the machines: it says as of when it was so, and nothing can be held down until Puck has
 * looked again.
 */
@Composable
internal fun RedFace(s: RedButton.State, locked: Boolean, ambient: Boolean, talk: String, rings: String, fill: (share: Float, colour: Int) -> Unit,
                     tooShort: () -> Unit, order: (what: String, only: List<String>, ticket: String) -> Unit) {
    val k = screenScale()
    val told = s.told
    val shown = told != null && told.shown && !told.none
    // What stands in the way of everything else: said alone, and big.
    if (s.press == RedButton.Press.Unreached || s.press == RedButton.Press.Never || s.words == RedButton.NONE_HERE || !shown) {
        val telling = s.press == RedButton.Press.Telling
        Column(Modifier.fillMaxSize().padding(horizontal = 32.dp * k), verticalArrangement = Arrangement.Center,
            horizontalAlignment = Alignment.CenterHorizontally) {
            Text((if (s.words == RedButton.STALE) RedButton.UNKNOWN else s.words).ifEmpty { if (telling) "Freezing" else "One moment" }, fontSize = (if (s.words.isEmpty()) 24.sp else 18.sp) * k,
                lineHeight = (if (s.words.isEmpty()) 28.sp else 22.sp) * k, fontWeight = FontWeight.Medium,
                color = if (ambient) DIMMED else Color.White, textAlign = TextAlign.Center)
            if (telling || s.press == RedButton.Press.Unreached) {
                Text(if (telling) "Telling Puck\u2026" else "Still trying\u2026", fontSize = 12.sp * k, lineHeight = 15.sp * k,
                    color = if (ambient) DIM else SOFT, modifier = Modifier.padding(top = 5.dp * k))
            }
        }
        return
    }
    told!!
    var only by remember(told.id) { mutableStateOf("") }
    var picked by remember(told.id) { mutableLongStateOf(0L) }   // (when they tapped a machine)
    val busy = told.machines.filter { !it.idle }
    val rows = busy.ifEmpty { told.machines }
    val past = ambient || s.old   // (how it was, and grey for it: nobody knows how it is)
    var shorts by remember { mutableIntStateOf(0) }   // a touch that was too short: what to do instead is said
    LaunchedEffect(shorts) { if (shorts > 0) { delay(2500); shorts = 0 } }
    Column(Modifier.fillMaxSize().padding(top = 14.dp * k), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(told.title, fontSize = 15.sp * k, lineHeight = 18.sp * k, fontWeight = FontWeight.Medium, maxLines = 1,
            color = if (past) DIMMED else if (told.trouble) RED else Color.White)
        Column(Modifier.padding(top = 3.dp * k, start = 27.dp * k, end = 23.dp * k).heightIn(max = 90.dp * k).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(1.dp * k)) {
            for (m in rows) MachineRow(m, chosen = m.id == only && rows.size > 1, ambient = past, k = k) {
                if (rows.size > 1 || only.isNotEmpty()) { only = if (m.id == only || !m.choosable) "" else m.id; picked = SystemClock.uptimeMillis() }
            }
        }
    }
    val asOf = "as of " + android.text.format.DateFormat.getTimeFormat(LocalContext.current).format(s.asOf)
    if (ambient || s.old && s.words.isEmpty()) {   // (nothing to hold down on what may be over: with the next answer it is back)
        Box(Modifier.fillMaxSize().padding(top = 146.dp * k), contentAlignment = Alignment.TopCenter) {
            Text(if (ambient) asOf else "$asOf. Looking\u2026", fontSize = 12.sp * k, lineHeight = 15.sp * k, color = if (ambient) DIM else SOFT)
        }
        return
    }
    val b = if (locked || s.words.isNotEmpty()) RedButton.Buttons() else told.buttons(only)   // (words: Puck isn't answering, and wouldn't take it)
    // Three bands under the machines, each its own: what to know, the two buttons, and how they are used.
    Column(Modifier.fillMaxSize().padding(top = 123.dp * k), horizontalAlignment = Alignment.CenterHorizontally) {
        fun those(quiet: Boolean, what: String) = told.machines.filter { it.idle && it.quiet == quiet }.joinToString(", ") { it.called }.let { if (it.isEmpty()) "" else "$it: $what" }
        val idle = if (busy.isEmpty()) "" else listOf(those(false, "nothing running"), those(true, "no answer, was idle")).filter { it.isNotEmpty() }.joinToString(". ")
        val warning = if (b.kill.isNotEmpty()) told.warning(b.ends) else told.hands
        val urgent = s.note.ifEmpty { s.words }
        Box(Modifier.height((if (b.any) 25.dp else 60.dp) * k).fillMaxWidth().padding(start = (if (b.any) 16.dp else 28.dp) * k, end = (if (b.any) 16.dp else 58.dp) * k),
            contentAlignment = Alignment.Center) {
            Text(urgent.ifEmpty { warning }.ifEmpty { idle }, fontSize = (if (urgent.isEmpty()) 10.sp else 11.sp) * k, lineHeight = 12.5.sp * k,
                textAlign = TextAlign.Center, maxLines = if (b.any) 2 else 4, overflow = TextOverflow.Ellipsis,
                color = if (urgent.isNotEmpty()) RED else if (warning.isNotEmpty()) AMBER else DIM)
        }
        // Each in its own place, whichever of them there are: Resume, or Done (never both), and right of it Kill. They took
        // the middle in turns, and a finger on its way to Done came down on a Resume that had just come up there.
        if (b.any) Row(Modifier.height(32.dp * k).padding(end = 52.dp * k), horizontalArrangement = Arrangement.spacedBy(6.dp * k), verticalAlignment = Alignment.CenterVertically) {
            val waits = s.ordering.isNotEmpty() || s.rests
            val short = { shorts++; tooShort() }
            Box(Modifier.width(HELD_WIDE.dp * k)) {
                if (b.resume.isNotEmpty()) HeldDown("Resume", b.resume, b.goes, TEAL, s.ordering == "resume", waits, picked, fill, short) { order("resume", b.goes, told.ticket) }
                if (b.done) HeldDown("Done", "", emptyList(), SOFT, s.ordering == "release", waits, picked, fill, short) { order("release", emptyList(), told.ticket) }
            }
            Box(Modifier.width(HELD_WIDE.dp * k)) {
                if (b.kill.isNotEmpty()) HeldDown("Kill", b.kill, b.ends, RED, s.ordering == "kill", waits, picked, fill, short) { order("kill", b.ends, told.ticket) }
            }
        }
        val hint = when {
            rings.isNotEmpty() -> "$rings: done. A flick stops it"
            talk.isNotEmpty() -> talk
            shorts > 0 -> "Hold it down for a moment"
            s.words.isNotEmpty() -> asOf
            locked && told.on -> "Unlock the watch to let them go on"
            !told.own && told.on -> "Pair this watch to let them go on"
            only.isNotEmpty() && b.resume.isEmpty() && b.kill.isEmpty() && (told.goesOn || told.ends) -> "Tap a machine for its buttons"
            b.any -> "hold down"
            else -> ""
        }
        Text(hint, fontSize = 10.sp * k, lineHeight = 12.5.sp * k, color = if (rings.isNotEmpty()) AMBER else if (talk.isNotEmpty()) BLUE else if (shorts > 0) Color.White else DIM,
            textAlign = TextAlign.Center, maxLines = 2, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 4.dp * k).offset(x = -(if (b.any) 26.dp else 0.dp) * k).width(118.dp * k))
    }
}

@Composable
private fun MachineRow(m: RedButton.Machine, chosen: Boolean, ambient: Boolean, k: Float, choose: () -> Unit) {
    val dot = if (ambient) DIM else if (m.trouble) RED else if (m.stands) TEAL else AMBER
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(9.dp * k)).background(if (chosen) Color(0xFF16302C) else Color.Transparent)
        .clickable(remember { MutableInteractionSource() }, indication = null, onClick = choose).padding(horizontal = 9.dp * k, vertical = 1.dp * k)) {
        Canvas(Modifier.padding(top = 4.5.dp * k, end = 6.dp * k).size(6.dp * k)) {
            drawCircle(dot.copy(alpha = 0.35f), radius = size.width * 0.85f)
            drawCircle(dot, radius = size.width * 0.42f)
        }
        Column {
            Text(m.called, fontSize = 13.sp * k, lineHeight = 15.sp * k, maxLines = 1, overflow = TextOverflow.Ellipsis, fontWeight = FontWeight.Medium,
                color = if (ambient) DIMMED else Color.White)
            Text(m.says, fontSize = 10.5.sp * k, lineHeight = 12.5.sp * k,
                maxLines = if (m.trouble) 2 else 1, overflow = TextOverflow.Ellipsis, color = if (ambient) DIM else if (m.trouble) RED else SOFT)
        }
    }
}

/**
 * Held down for RedButton.HOLD_MS it does what it says, to [whom] it says; let go sooner, nothing, and it says so. It fills up
 * meanwhile, and so do the dots at the edge ([fill]). The finger has to come down on it: one that is still down from the red
 * button isn't on this. What it does ([act]: to which machines, with which ticket) is what they saw as the finger came down,
 * whatever has come since. [waits]: another one is on its way, or only just was, and nothing is taken: it is faint. So it is
 * for a moment (RedButton.NEW_MS) when it has just come up, or is for others ([its]) than before; not if that is their own
 * doing, who have just tapped a machine ([picked]).
 */
@Composable
private fun HeldDown(words: String, whom: String, its: List<String>, colour: Color, sending: Boolean, waits: Boolean, picked: Long, fill: (Float, Int) -> Unit, tooShort: () -> Unit, act: () -> Unit) {
    val k = screenScale()
    var ready by remember(its) { mutableStateOf(SystemClock.uptimeMillis() - picked < 400) }
    LaunchedEffect(its) { delay(RedButton.NEW_MS); ready = true }
    val faint = !sending && (waits || !ready)
    val held = remember { Animatable(0f) }
    val scope = rememberCoroutineScope()
    val does by rememberUpdatedState(act)
    val short by rememberUpdatedState(tooShort)
    val shows by rememberUpdatedState(fill)
    val blocked by rememberUpdatedState(waits || !ready)
    Box(Modifier.fillMaxWidth().height(32.dp * k).clip(RoundedCornerShape(16.dp * k)).background(colour.copy(alpha = if (sending) 0.6f else if (faint) 0.1f else 0.26f))
        .drawBehind { if (held.value > 0f) drawRect(colour, Offset.Zero, Size(size.width * held.value, size.height), alpha = 0.75f) }
        .semantics { contentDescription = "$words $whom".trim() + ": hold down"; role = Role.Button }
        .pointerInput(Unit) {
            awaitEachGesture {
                awaitFirstDown().consume()
                if (blocked) return@awaitEachGesture
                val what = does
                val filling = scope.launch {
                    held.snapTo(0f)
                    held.animateTo(1f, tween(RedButton.HOLD_MS.toInt(), easing = LinearEasing)) { shows(value, colour.toArgb()) }
                }
                var early = true
                try {
                    // Nothing within that time: it is still down. Else it was let go, slid off, or was taken by somebody else.
                    early = withTimeoutOrNull(RedButton.HOLD_MS) { waitForUpOrCancellation(); true } == true
                } finally {   // (also when the button goes away under the finger: then nothing is done)
                    filling.cancel()
                    scope.launch { held.snapTo(0f) }
                    shows(-1f, 0)
                }
                if (early) short() else { what(); untilUp() }
            }
        }.padding(horizontal = 9.dp * k), contentAlignment = Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            val colours = if (faint) DIM else Color.White
            Text(words, fontSize = 13.5.sp * k, lineHeight = (if (whom.isEmpty()) 17.sp else 15.sp) * k, fontWeight = FontWeight.Medium, maxLines = 1, color = colours)
            if (whom.isNotEmpty()) Text(whom, fontSize = 9.sp * k, lineHeight = 10.5.sp * k, maxLines = 1, overflow = TextOverflow.Ellipsis, color = colours)
        }
    }
}
