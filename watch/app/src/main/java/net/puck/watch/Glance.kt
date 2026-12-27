package net.puck.watch

import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.drawable.Icon
import androidx.wear.protolayout.ActionBuilders
import androidx.wear.protolayout.ColorBuilders
import androidx.wear.protolayout.ColorBuilders.argb
import androidx.wear.protolayout.DimensionBuilders
import androidx.wear.protolayout.DimensionBuilders.degrees
import androidx.wear.protolayout.DimensionBuilders.dp
import androidx.wear.protolayout.DimensionBuilders.expand
import androidx.wear.protolayout.DimensionBuilders.sp
import androidx.wear.protolayout.LayoutElementBuilders
import androidx.wear.protolayout.ModifiersBuilders
import androidx.wear.protolayout.ResourceBuilders
import androidx.wear.protolayout.TimelineBuilders
import androidx.wear.protolayout.TypeBuilders
import androidx.wear.protolayout.expression.AnimationParameterBuilders
import androidx.wear.protolayout.expression.DynamicBuilders
import androidx.wear.tiles.RequestBuilders
import androidx.wear.tiles.TileBuilders
import androidx.wear.tiles.TileService
import androidx.wear.watchface.complications.data.ComplicationData
import androidx.wear.watchface.complications.data.ComplicationType
import androidx.wear.watchface.complications.data.CountDownTimeReference
import androidx.wear.watchface.complications.data.MonochromaticImage
import androidx.wear.watchface.complications.data.PlainComplicationText
import androidx.wear.watchface.complications.data.ShortTextComplicationData
import androidx.wear.watchface.complications.data.TimeDifferenceComplicationText
import androidx.wear.watchface.complications.data.TimeDifferenceStyle
import androidx.wear.watchface.complications.datasource.ComplicationDataSourceUpdateRequester
import androidx.wear.watchface.complications.datasource.ComplicationRequest
import androidx.wear.watchface.complications.datasource.SuspendingComplicationDataSourceService
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import java.time.Instant
import kotlin.math.ceil
import kotlin.math.roundToInt

/** Puck at a glance, off the app: the watch face's complication and the tile. */
object Glance {
    /** Opening Puck already listening, as a tap on the orb would. */
    fun talkIntent(context: Context): PendingIntent = PendingIntent.getActivity(
        context, 20, Intent(context, MainActivity::class.java).putExtra(MainActivity.EXTRA_TALK, true)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    /** Timers changed: the complication and the tile show the new state. */
    fun refresh(context: Context) {
        runCatching {
            ComplicationDataSourceUpdateRequester.create(context, ComponentName(context, TimerComplication::class.java))
                .requestUpdateAll()
        }
        runCatching { TileService.getUpdater(context).requestUpdate(PuckTile::class.java) }
    }
}

/**
 * The next timer, counting down on the watch face; Puck's icon when there is none. The countdown
 * is the system's own time-difference text: the watch face ticks it, Puck never wakes to.
 */
class TimerComplication : SuspendingComplicationDataSourceService() {
    override fun getPreviewData(type: ComplicationType): ComplicationData =
        build(Timers.Timer(0, "pcr", System.currentTimeMillis() + 754_000, 900, false))

    override suspend fun onComplicationRequest(request: ComplicationRequest): ComplicationData =
        build(Timers(this).all().filter { !it.ringing }.minByOrNull { it.endMs }
            ?: Timers(this).all().firstOrNull())

    private fun build(timer: Timers.Timer?): ComplicationData {
        val icon = MonochromaticImage.Builder(Icon.createWithResource(this, R.drawable.ic_puck)).build()
        val tap = Glance.talkIntent(this)
        if (timer == null) {
            return ShortTextComplicationData.Builder(PlainComplicationText.Builder("Puck").build(),
                PlainComplicationText.Builder("Talk to Puck").build())
                .setMonochromaticImage(icon).setTapAction(tap).build()
        }
        val text = if (timer.ringing) PlainComplicationText.Builder("done").build()
        else TimeDifferenceComplicationText.Builder(TimeDifferenceStyle.SHORT_DUAL_UNIT,
            CountDownTimeReference(Instant.ofEpochMilli(timer.endMs))).build()
        return ShortTextComplicationData.Builder(text, PlainComplicationText.Builder(
            if (timer.ringing) timer.done else timer.label.ifEmpty { "Timer" } + " timer").build())
            .setTitle(PlainComplicationText.Builder(TileFace.cut(timer.label, 8).ifEmpty { "timer" }).build())
            .setMonochromaticImage(icon).setTapAction(tap).build()
    }
}

/**
 * Swipe from the watch face: Puck itself (TileFace). In blackout mode red only, as Puck's own screen is
 * (Device.RED_ONLY): it is Puck's to draw (Device asks for it again when the mode changes). How bright it
 * is stays the watch's.
 */
class PuckTile : TileService() {
    override fun onTileRequest(requestParams: RequestBuilders.TileRequest): ListenableFuture<TileBuilders.Tile> {
        PuckService.tapMayCome(this)   // (asked for afresh as the wrist comes up, and once a minute while the watch is looked at)
        val red = Device.blackoutOn(this)
        val screen = requestParams.deviceConfiguration
        val body = Body.latest(this)
        val wrist = TileFace.Wrist(
            heartRate = body.takeIf { it.has("heart_rate") && it.optLong("heart_rate_age_s") < 1800 }?.getInt("heart_rate"),
            steps = body.takeIf { it.has("steps_today") }?.getInt("steps_today"))
        val renderer = screen.rendererSchemaVersion
        // Which renderer and screen this watch has, once per change (adb logcat -s PuckTile): on a watch nobody here has
        // seen, the first thing to know about what the tile looks like on it.
        val drawnBy = "renderer ${renderer.major}.${renderer.minor}, ${screen.screenWidthDp} x ${screen.screenHeightDp} dp at ${screen.screenDensity}"
        if (drawnBy != told) { told = drawnBy; android.util.Log.i("PuckTile", drawnBy) }
        val face = TileFace.layout(packageName, screen.screenWidthDp.toFloat(), screen.screenHeightDp.toFloat(),
            Timers(this).all(), wrist, System.currentTimeMillis(), red, TileFace.lively(renderer.major, renderer.minor),
            TileFace.ticking(renderer.major, renderer.minor, android.os.Build.VERSION.SDK_INT),
            RedButton.has(getSharedPreferences("puck", Context.MODE_PRIVATE)),
            TileFace.endsAt(android.text.format.DateFormat.is24HourFormat(this)))
        val tile = TileBuilders.Tile.Builder()
            .setResourcesVersion(TileFace.version(red))
            // The countdown runs on the screen by itself; a minute is plenty for the wrist, and timer changes push
            // an update (Glance.refresh).
            .setFreshnessIntervalMillis(60_000)
            .setTileTimeline(TimelineBuilders.Timeline.fromLayoutElement(face))
            .build()
        return Futures.immediateFuture(tile)
    }

    private companion object { @Volatile var told = "" }

    @Deprecated("Deprecated in the tiles API, still what this version calls")
    override fun onTileResourcesRequest(requestParams: RequestBuilders.ResourcesRequest): ListenableFuture<ResourceBuilders.Resources> {
        val screen = requestParams.deviceConfiguration
        val size = (screen.screenWidthDp * screen.screenDensity).roundToInt().coerceIn(160, 640)
        return Futures.immediateFuture(TileFace.resources(requestParams.version, size))
    }
}

/**
 * The tile: Puck at rest, the very picture the app opens on (Portrait), and a tap anywhere talks, as a tap on
 * the app does. The next timer is a ring of dots round the edge, lit for the share still to run as the app's
 * ring is, with its countdown at the top: the tile's renderer keeps both going by the second, with none of
 * Puck's code awake. The wrist below. Built from plain values, so it can be looked at on this machine (TileTest).
 */
object TileFace {
    const val PUCK = "puck"
    const val PUCK_SHUT = "puck-shut"
    const val FREEZE = "freeze"
    /** Puck a little smaller than in the app: room for a timer above and the wrist below. */
    const val SCALE = 0.74f
    const val LIFT = 0f
    const val DOTS = 60

    private const val AMBER = 0xFFFFB547.toInt()
    private const val UNLIT = 0xFF1E4A43.toInt()     // Puck's teal, a fifth as bright: the app's unlit ring
    private const val NUMBER = 0xFFE3ECE9.toInt()
    private const val UNIT = 0xFF7A8088.toInt()

    class Wrist(val heartRate: Int?, val steps: Int?)

    /** The pictures for each mode under a version of their own: a change of mode is a change of version, and the
     *  renderer asks for them again. A change to the pictures themselves needs a new number. */
    fun version(red: Boolean) = if (red) "puck-3-red" else "puck-3"

    private val made = HashMap<String, ByteArray>()

    fun resources(version: String, size: Int): ResourceBuilders.Resources {
        val red = version.endsWith("-red")
        val out = ResourceBuilders.Resources.Builder().setVersion(version)
        fun add(id: String, px: Int, make: () -> ByteArray) {
            val png = synchronized(made) { made.getOrPut("$px $red $id", make) }
            out.addIdToImageMapping(id, ResourceBuilders.ImageResource.Builder().setInlineResource(
                ResourceBuilders.InlineImageResource.Builder().setData(png).setWidthPx(px).setHeightPx(px)
                    .setFormat(ResourceBuilders.IMAGE_FORMAT_UNDEFINED).build()).build())
        }
        for ((id, shut) in listOf(PUCK to false, PUCK_SHUT to true)) add(id, size) { Portrait.png(size, SCALE, LIFT, red, shut) }
        val spot = (size * RedSpot.SIZE / 240f).roundToInt()
        add(FREEZE, spot) { RedSpot.png(spot, red) }
        return out.build()
    }

    /**
     * Whether the watch's tile renderer can make Puck breathe and blink: opacity and transformations came with its
     * version 1.400. An older one drops what it doesn't know without a word, and would have shown the picture with the
     * eyes shut, for good, over the open one. The Wear OS 6 emulator's renderer is 1.500; Wear OS 5's says 1.300, and
     * Puck sits still there, eyes open (2026-12-20).
     */
    fun lively(major: Int, minor: Int) = major > 1 || major == 1 && minor >= 400

    /**
     * Whether the renderer runs live values, so that the countdown and the ring go on by the second, and draws the square
     * line ends the ring's dots are cut with: both came with its version 1.200, and Wear OS 4 (Android 13, [sdk] 33) has
     * them. Its emulator's renderer says it is 1.0 all the same, and counts and cuts as well as Wear OS 6's: so the
     * version, or Wear OS 4 and later. The Wear OS 3 emulator's (Android 11) is 1.0 and means it: it shows a live value as
     * it was when the tile was asked for, and gives every arc round ends, and the black cuts between the dots, rounded,
     * covered every dot: there was no ring at all.
     */
    fun ticking(major: Int, minor: Int, sdk: Int) = major > 1 || major == 1 && minor >= 200 || sdk >= 33

    /**
     * How much smaller or bigger the words, the gaps and the ring are than on the 240 dp screen the tile was laid out on
     * (the Pixel Watch 4: 480 px at 320 dpi): 0.825 on a 40 mm Galaxy Watch (396 px), 0.8 on the first Pixel Watches
     * (384 px). Puck's picture is the screen's own size already, so with everything else going with it nothing comes
     * nearer Puck or the round edge than it does at 240 dp. Not past a fifth either way: smaller, the words get too
     * small to read on the wrist; bigger, there is room to spare.
     */
    fun scale(widthDp: Float) = (widthDp / 240f).coerceIn(0.8f, 1.2f)

    /** [ticking]: see ticking(); without it, [endsAt] says when the timer ends ("pcr at 14:32"), which can't go stale.
     *  [freeze]: there are machines that Puck can stop, and the red button is on it (RedSpot). */
    fun layout(app: String, widthDp: Float, heightDp: Float, timers: List<Timers.Timer>, wrist: Wrist, now: Long,
               red: Boolean, lively: Boolean = true, ticking: Boolean = true, freeze: Boolean = false,
               endsAt: (Long) -> String = { "%tR".format(it) }): LayoutElementBuilders.LayoutElement {
        fun c(argb: Int) = if (red) Device.redOnly(argb) else argb
        val k = scale(widthDp)
        fun opens(what: String) = ModifiersBuilders.Clickable.Builder().setId(what).setOnClick(
            ActionBuilders.LaunchAction.Builder().setAndroidActivity(
                ActionBuilders.AndroidActivity.Builder().setPackageName(app).setClassName(MainActivity::class.java.name)
                    .addKeyToExtraMapping(what, ActionBuilders.booleanExtra(true)).build()).build()).build()
        val talk = opens(MainActivity.EXTRA_TALK)
        val face = LayoutElementBuilders.Box.Builder().setWidth(expand()).setHeight(expand())
            .setModifiers(ModifiersBuilders.Modifiers.Builder()
                .setClickable(talk)
                .setSemantics(ModifiersBuilders.Semantics.Builder().setContentDescription("Talk to Puck")
                    .setRole(ModifiersBuilders.SEMANTICS_ROLE_BUTTON).build())
                // Round, so the ripple a touch sets off is the screen's own shape.
                .setBackground(ModifiersBuilders.Background.Builder().setColor(argb(0xFF000000.toInt()))
                    .setCorner(ModifiersBuilders.Corner.Builder().setRadius(dp(widthDp / 2)).build()).build())
                .build())
            .addContent(if (lively) alive(widthDp, heightDp) else picture(PUCK, widthDp, heightDp))
        val first = timers.sortedBy { it.endMs }.firstOrNull()
        if (first != null) {
            face.addContent(if (ticking) ring(first, now, c(AMBER), c(UNLIT), widthDp, k) else stillRing(share(first, now), c(AMBER), c(UNLIT), k))
            face.addContent(LayoutElementBuilders.Box.Builder().setWidth(expand()).setHeight(expand())
                .setVerticalAlignment(LayoutElementBuilders.VERTICAL_ALIGN_TOP)
                .setModifiers(ModifiersBuilders.Modifiers.Builder().setPadding(ModifiersBuilders.Padding.Builder().setTop(dp(25f * k)).build()).build())
                .addContent(countdown(first, timers.size - 1, now, c(AMBER), c(0xB3FFB547.toInt()), k, if (ticking) null else endsAt)).build())
        }
        if (wrist.heartRate != null || wrist.steps != null) {
            face.addContent(LayoutElementBuilders.Box.Builder().setWidth(expand()).setHeight(expand())
                .setVerticalAlignment(LayoutElementBuilders.VERTICAL_ALIGN_BOTTOM)
                .setModifiers(ModifiersBuilders.Modifiers.Builder().setPadding(ModifiersBuilders.Padding.Builder().setBottom(dp(25f * k)).build()).build())
                .addContent(wristLine(wrist, c(NUMBER), c(UNIT), k)).build())
        }
        if (freeze) face.addContent(spot(opens(MainActivity.EXTRA_FREEZE), k))
        return face.build()
    }

    /** The red button, where it is in the app too: over all the rest, and what is under it isn't tapped with it. */
    private fun spot(press: ModifiersBuilders.Clickable, k: Float): LayoutElementBuilders.LayoutElement {
        val touch = RedSpot.touch(k)
        val button = LayoutElementBuilders.Box.Builder().setWidth(dp(touch)).setHeight(dp(touch))
            .setModifiers(ModifiersBuilders.Modifiers.Builder().setClickable(press)
                .setSemantics(ModifiersBuilders.Semantics.Builder().setContentDescription("Freeze the machines")
                    .setRole(ModifiersBuilders.SEMANTICS_ROLE_BUTTON).build())
                .setBackground(ModifiersBuilders.Background.Builder().setColor(argb(0x00000000))
                    .setCorner(ModifiersBuilders.Corner.Builder().setRadius(dp(touch / 2)).build()).build())
                .build())
            .addContent(picture(FREEZE, RedSpot.SIZE * k, RedSpot.SIZE * k)).build()
        // In the middle of what is left of the screen: that far right of its own middle, and that far down.
        return LayoutElementBuilders.Box.Builder().setWidth(expand()).setHeight(expand())
            .setModifiers(ModifiersBuilders.Modifiers.Builder().setPadding(ModifiersBuilders.Padding.Builder()
                .setStart(dp(2 * RedSpot.RIGHT * k)).setTop(dp(2 * RedSpot.DOWN * k)).build()).build())
            .addContent(button).build()
    }

    /**
     * Puck, breathing, and blinking every few seconds as it does in the app: the picture with its eyes shut
     * (Portrait), the same in every other dot, shown over it for a moment. The renderer runs both, and only
     * while the tile is on the screen; one that can't shows Puck still, eyes open.
     */
    private fun picture(id: String, widthDp: Float, heightDp: Float, modifiers: ModifiersBuilders.Modifiers? = null) =
        LayoutElementBuilders.Image.Builder().setResourceId(id)
            .setWidth(dp(widthDp)).setHeight(dp(heightDp)).setContentScaleMode(LayoutElementBuilders.CONTENT_SCALE_MODE_FIT)
            .apply { modifiers?.let { setModifiers(it) } }.build()

    private fun alive(widthDp: Float, heightDp: Float): LayoutElementBuilders.LayoutElement {
        fun timing(ms: Long, delay: Long = 0, easing: AnimationParameterBuilders.Easing? = null) = AnimationParameterBuilders.AnimationParameters.Builder()
            .setDurationMillis(ms).setDelayMillis(delay).apply { easing?.let { setEasing(it) } }.build()
        // A blink: a few seconds open, then the shut picture comes up and goes again, 0 to 1 and back to 0 in one
        // pass of 0 to 2. Not as a pass there and a pass back: the watch's renderer gave the way back the same few
        // seconds' wait, and Puck sat with its eyes shut half the time.
        // The first one at once, as the tile comes up: waiting for it, the renderer showed the eyes shut.
        val x = DynamicBuilders.DynamicFloat.animate(0f, 2f, AnimationParameterBuilders.AnimationSpec.Builder()
            .setAnimationParameters(timing(BLINK_PASS_MS))
            .setRepeatable(AnimationParameterBuilders.Repeatable.Builder().setRepeatMode(AnimationParameterBuilders.REPEAT_MODE_RESTART)
                .setForwardRepeatOverride(timing(BLINK_PASS_MS, BLINK_MS)).build()).build())
        val shut = DynamicBuilders.DynamicFloat.onCondition(x.lt(1f)).use(x).elseUse(DynamicBuilders.DynamicFloat.constant(2f).minus(x))
        val breath = DynamicBuilders.DynamicFloat.animate(1f, 1f + BREATH, AnimationParameterBuilders.AnimationSpec.Builder()
            .setAnimationParameters(timing(1650, easing = AnimationParameterBuilders.Easing.cubicBezier(0.45f, 0f, 0.55f, 1f)))
            .setRepeatable(AnimationParameterBuilders.Repeatable.INFINITE_REPEATABLE_WITH_REVERSE).build())
        val size = TypeBuilders.FloatProp.Builder(1f).setDynamicValue(breath).build()
        return LayoutElementBuilders.Box.Builder().setWidth(dp(widthDp)).setHeight(dp(heightDp))
            .setModifiers(ModifiersBuilders.Modifiers.Builder()
                .setTransformation(ModifiersBuilders.Transformation.Builder().setScaleX(size).setScaleY(size).build()).build())
            .addContent(picture(PUCK, widthDp, heightDp))
            .addContent(picture(PUCK_SHUT, widthDp, heightDp, ModifiersBuilders.Modifiers.Builder()
                .setOpacity(TypeBuilders.FloatProp.Builder(0f).setDynamicValue(shut).build()).build()))
            .build()
    }
    const val BLINK_MS = 4000L   // the app's Puck blinks every 4.3 s (Cloud.phage)
    const val BLINK_PASS_MS = 180L
    const val BREATH = 0.015f

    /** The timer's own seconds, as the renderer counts them: what it has left, to the second. */
    private fun secondsLeft(t: Timers.Timer) = DynamicBuilders.DynamicInstant.platformTimeWithSecondsPrecision()
        .durationUntil(DynamicBuilders.DynamicInstant.withSecondsPrecision(Instant.ofEpochMilli(t.endMs))).toIntSeconds()

    /**
     * A dot every sixth of a minute round the clock, lit from the top for the share still to run. The renderer
     * allows only so many live values (sixty dots each with its own was over its limit, and nothing moved), so
     * the lit part is one live arc, cut into dots by black between them: the unlit dots under it, the cuts over.
     */
    private fun ring(t: Timers.Timer, now: Long, lit: Int, unlit: Int, widthDp: Float, k: Float): LayoutElementBuilders.LayoutElement {
        val step = 360f / DOTS
        val thick = RING * k
        fun dots(colour: Int, length: Float, offset: Float, thickness: Float): LayoutElementBuilders.LayoutElement {
            val arc = LayoutElementBuilders.Arc.Builder().setAnchorAngle(degrees(offset)).setAnchorType(LayoutElementBuilders.ARC_ANCHOR_START)
            for (i in 0 until DOTS) {
                arc.addContent(LayoutElementBuilders.ArcLine.Builder().setLength(degrees(length)).setThickness(dp(thickness))
                    .setStrokeCap(LayoutElementBuilders.STROKE_CAP_BUTT).setColor(argb(colour)).build())
                arc.addContent(LayoutElementBuilders.ArcSpacer.Builder().setLength(degrees(step - length)).setThickness(dp(thickness)).build())
            }
            return arc.build()
        }
        val length = DimensionBuilders.DegreesProp.Builder(360f * share(t, now))
        if (!t.ringing) {
            val degrees = secondsLeft(t).asFloat().times(360f / t.durationS.coerceAtLeast(1))
            length.setDynamicValue(DynamicBuilders.DynamicFloat.onCondition(degrees.gt(0f)).use(degrees).elseUse(0f))
        }
        val litArc = LayoutElementBuilders.Arc.Builder().setAnchorAngle(degrees(0f)).setAnchorType(LayoutElementBuilders.ARC_ANCHOR_START)
            .addContent(LayoutElementBuilders.ArcLine.Builder().setLength(length.build()).setThickness(dp(thick))
                .setLayoutConstraintsForDynamicLength(DimensionBuilders.AngularLayoutConstraint.Builder(360f)
                    .setAngularAlignment(LayoutElementBuilders.ANGULAR_ALIGNMENT_START).build())
                .setStrokeCap(LayoutElementBuilders.STROKE_CAP_BUTT).setColor(argb(lit)).build())
            .build()
        // As long round the ring as it is thick: square. The ring runs as far in from this screen's edge, scaled, as it
        // does on a 240 dp one: the same share of the way round at every size the scale follows the screen.
        val radius = widthDp / 2 - (120f - RADIUS_DP) * k
        val dot = DOT_DP * k / radius * 57.29578f
        return LayoutElementBuilders.Box.Builder().setWidth(expand()).setHeight(expand())
            .addContent(around(dots(unlit, dot, (step - dot) / 2, thick), INSET * k))
            .addContent(around(litArc, INSET * k))
            // The cuts, a little wider on both sides than the arc they cut: edge to edge, the arc's smoothed outer
            // edge showed through as a thin amber line joining the dots.
            .addContent(around(dots(0xFF000000.toInt(), step - dot, (step + dot) / 2, thick + 2f * k), (INSET - 1f) * k))
            .build()
    }

    /** The share of the timer still to run. */
    private fun share(t: Timers.Timer, now: Long) =
        if (t.ringing) 1f else ((t.endMs - now) / 1000f / t.durationS.coerceAtLeast(1)).coerceIn(0f, 1f)

    /**
     * The ring for a renderer that can't run it (ticking): sixty dots, lit from the top for the share still to run when
     * the tile was asked for, which is again a minute later (the tile's freshness) and whenever a timer changes. Round:
     * such a renderer gives every arc round ends whatever it is asked for, so each dot is a sliver of arc that its round
     * ends make into a dot as wide as the live ring's.
     */
    private fun stillRing(share: Float, lit: Int, unlit: Int, k: Float): LayoutElementBuilders.LayoutElement {
        val step = 360f / DOTS
        val on = (share * DOTS).roundToInt()   // a dot lit while the live ring's lit arc would reach its middle
        val arc = LayoutElementBuilders.Arc.Builder().setAnchorAngle(degrees((step - SLIVER) / 2))
            .setAnchorType(LayoutElementBuilders.ARC_ANCHOR_START)
        for (i in 0 until DOTS) {
            arc.addContent(LayoutElementBuilders.ArcLine.Builder().setLength(degrees(SLIVER)).setThickness(dp(RING * k))
                .setColor(argb(if (i < on) lit else unlit)).build())
            arc.addContent(LayoutElementBuilders.ArcSpacer.Builder().setLength(degrees(step - SLIVER)).setThickness(dp(RING * k)).build())
        }
        return around(arc.build(), INSET * k)
    }
    const val SLIVER = 0.1f   // degrees

    /** In from the edge as far as the app's ring is (Cloud: 0.945 of the way out). */
    private fun around(arc: LayoutElementBuilders.LayoutElement, inset: Float) = LayoutElementBuilders.Box.Builder().setWidth(expand()).setHeight(expand())
        .setModifiers(ModifiersBuilders.Modifiers.Builder().setPadding(ModifiersBuilders.Padding.Builder().setAll(dp(inset)).build()).build())
        .addContent(arc).build()
    // On a 240 dp screen; times scale() on any other.
    private const val INSET = 6f
    private const val RING = 3.5f      // dp, how thick
    private const val DOT_DP = 3.5f
    private const val RADIUS_DP = 113f // where the ring runs, from the middle

    /**
     * "pcr 12:34", running down on the screen by itself, as the app's own line does ("done" once it rings); a long one in
     * hours and minutes, "digest 16:20h" (clock). With [endsAt] (a renderer that can't count), when it ends instead, as the
     * app's dimmed screen says it: "pcr at 14:32", or "pcr at 2:32 PM" on a watch that tells the time in 12 hours.
     */
    private fun countdown(t: Timers.Timer, others: Int, now: Long, colour: Int, soft: Int, k: Float,
                          endsAt: ((Long) -> String)? = null): LayoutElementBuilders.LayoutElement {
        val left = secondsLeft(t)
        val twoDigits = DynamicBuilders.DynamicInt32.IntFormatter.Builder().setMinIntegerDigits(2).build()
        fun colon(a: DynamicBuilders.DynamicInt32, b: DynamicBuilders.DynamicInt32) =
            a.format().concat(DynamicBuilders.DynamicString.constant(":")).concat(b.format(twoDigits))
        // The renderer's count, the same as clock() here: a long timer's minutes rounded up, so 0:01h until it is done.
        val live = if (t.durationS >= LONG_S) left.plus(59).div(60).let { m -> colon(m.div(60), m.rem(60)).concat(DynamicBuilders.DynamicString.constant("h")) }
            else colon(left.div(60), left.rem(60))
        val s = ((t.endMs - now) / 1000).coerceAtLeast(0)
        val at = endsAt?.invoke(t.endMs)
        val shown = if (t.ringing || s == 0L) "done" else at?.let { "at $it" } ?: clock(s, t.durationS)
        val time = TypeBuilders.StringProp.Builder(shown)
        if (!t.ringing && endsAt == null) time.setDynamicValue(DynamicBuilders.DynamicString.onCondition(left.gt(0)).use(live).elseUse("done"))
        val row = LayoutElementBuilders.Row.Builder().setVerticalAlignment(LayoutElementBuilders.VERTICAL_ALIGN_BOTTOM)
        // As wide as the countdown's row, "at" and all: longer, it ran into the ring at the round top. A longer time ("2:32 PM")
        // leaves the label less room.
        val label = cut((if (t.ringing) Timers.over(t.label) else t.label).ifEmpty { "timer" }, if (at == null) 12 else (14 - at.length).coerceIn(4, 9))
        row.addContent(text("$label ", 13f * k, soft))
        row.addContent(LayoutElementBuilders.Text.Builder().setText(time.build()).apply {
            if (endsAt == null) setLayoutConstraintsForDynamicText(TypeBuilders.StringLayoutConstraint.Builder(if (t.durationS >= LONG_S) "00:00h" else "00:00")
                .setAlignment(LayoutElementBuilders.TEXT_ALIGN_START).build())
        }.setFontStyle(style(17f * k, colour, LayoutElementBuilders.FONT_WEIGHT_MEDIUM)).build())
        if (others > 0) row.addContent(text("  +$others", 13f * k, soft))
        return row.build()
    }

    /** A timer this long or longer (100 minutes) is shown in hours and minutes: in minutes and seconds it didn't fit. */
    const val LONG_S = 6000

    /** A timer's time left, as the tile and the app show it: "12:34", or for a long one hours and minutes, the minute
     *  rounded up ("16:20h"; "0:01h" in its last minute). Timers run to 24 hours (Timers.kt). */
    fun clock(secondsLeft: Long, durationS: Int): String =
        if (durationS >= LONG_S) ((secondsLeft + 59) / 60).let { m -> "%d:%02dh".format(m / 60, m % 60) }
        else "%d:%02d".format(secondsLeft / 60, secondsLeft % 60)

    /** When a timer ends, as this watch tells the time ([h24]: its 24-hour setting): "14:32", or "2:32 PM". A timer can
     *  be a day away: "at 2:32" alone could be the wrong one. */
    fun endsAt(h24: Boolean, locale: java.util.Locale = java.util.Locale.getDefault()): (Long) -> String {
        val f = java.text.SimpleDateFormat(if (h24) "H:mm" else "h:mm a", locale)
        return { synchronized(f) { f.format(it) } }
    }

    /**
     * The first [n] characters of [s] as people count them: a flag, a family, a thumb with its skin tone, an e with its
     * accent are one each, never cut in half. The watch's BreakIterator (ICU) knows these; the JVM's (17, where the tests
     * run) doesn't know emoji sequences, so the joins Unicode makes for them (UAX #29: a ZWJ, a skin tone, a variation
     * selector, tags, flags in pairs) are made here too, where on the watch they change nothing.
     */
    fun cut(s: String, n: Int): String {
        if (n <= 0) return ""
        val breaks = java.text.BreakIterator.getCharacterInstance().apply { setText(s) }
        var characters = 0
        var at = breaks.next()
        while (at != java.text.BreakIterator.DONE && at < s.length) {
            if (!joined(s, at) && ++characters == n) return s.substring(0, at)
            at = breaks.next()
        }
        return s
    }

    private val FLAG = 0x1F1E6..0x1F1FF   // regional indicators: two make a flag

    /** Whether the character at [at] belongs with the one before it, though the JVM's BreakIterator put a break there. */
    private fun joined(s: String, at: Int): Boolean {
        val here = s.codePointAt(at)
        val before = s.codePointBefore(at)
        if (here == 0x200D || before == 0x200D) return true   // zero-width joiner: 👩‍🔬
        if (here in 0xFE00..0xFE0F || here in 0xE0100..0xE01EF || here in 0x1F3FB..0x1F3FF || here in 0xE0020..0xE007F) return true
        val type = Character.getType(here)
        if (type == Character.NON_SPACING_MARK.toInt() || type == Character.ENCLOSING_MARK.toInt() || type == Character.COMBINING_SPACING_MARK.toInt()) return true
        if (here in FLAG && before in FLAG) {   // flags pair up from the start of their run: joined after an odd number
            var k = at
            var run = 0
            while (k > 0 && s.codePointBefore(k) in FLAG) { run++; k -= Character.charCount(s.codePointBefore(k)) }
            return run % 2 == 1
        }
        return false
    }

    /** "107 bpm   5,960 steps": the numbers bright, what they are dim. */
    private fun wristLine(w: Wrist, number: Int, unit: Int, k: Float): LayoutElementBuilders.LayoutElement {
        val line = LayoutElementBuilders.Spannable.Builder()
        fun add(s: String, size: Float, colour: Int, weight: Int = LayoutElementBuilders.FONT_WEIGHT_NORMAL) =
            line.addSpan(LayoutElementBuilders.SpanText.Builder().setText(s).setFontStyle(style(size * k, colour, weight)).build())
        w.heartRate?.let { add("$it", 15f, number, LayoutElementBuilders.FONT_WEIGHT_MEDIUM); add(" bpm", 12f, unit) }
        if (w.heartRate != null && w.steps != null) add("   ", 12f, unit)
        w.steps?.let { add("%,d".format(it), 15f, number, LayoutElementBuilders.FONT_WEIGHT_MEDIUM); add(" steps", 12f, unit) }
        return line.setMaxLines(1).build()
    }

    private fun text(s: String, size: Float, colour: Int) =
        LayoutElementBuilders.Text.Builder().setText(s).setMaxLines(1).setFontStyle(style(size, colour)).build()

    private fun style(size: Float, colour: Int, weight: Int = LayoutElementBuilders.FONT_WEIGHT_NORMAL) =
        LayoutElementBuilders.FontStyle.Builder().setSize(sp(size)).setColor(argb(colour)).setWeight(weight)
            .setSettings(LayoutElementBuilders.FontSetting.tabularNum()).build()
}
