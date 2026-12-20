package net.puck.watch

import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.drawable.Icon
import androidx.wear.protolayout.ActionBuilders
import androidx.wear.protolayout.ColorBuilders.argb
import androidx.wear.protolayout.DimensionBuilders.dp
import androidx.wear.protolayout.LayoutElementBuilders
import androidx.wear.protolayout.ModifiersBuilders
import androidx.wear.protolayout.ResourceBuilders
import androidx.wear.protolayout.TimelineBuilders
import androidx.wear.protolayout.material.Chip
import androidx.wear.protolayout.material.ChipColors
import androidx.wear.protolayout.material.Colors
import androidx.wear.protolayout.material.Text
import androidx.wear.protolayout.material.Typography
import androidx.wear.protolayout.material.layouts.PrimaryLayout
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
import java.time.ZoneId
import java.time.format.DateTimeFormatter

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
            (timer.label.ifEmpty { "Timer" }) + if (timer.ringing) " done" else " timer").build())
            .setTitle(PlainComplicationText.Builder(timer.label.take(8).ifEmpty { "timer" }).build())
            .setMonochromaticImage(icon).setTapAction(tap).build()
    }
}

/** Swipe from the watch face: Talk, the running timers, and what the wrist last said. In blackout mode,
 *  red only, as Puck's own screen is (Device.RED_ONLY): it is Puck's to draw (Device asks for it again
 *  when the mode changes). How bright it is stays the watch's. */
class PuckTile : TileService() {
    private val mint = 0xFF5EF2D6.toInt()
    private val amber = 0xFFFFB547.toInt()
    private var red = false   // blackout mode, as it was when this tile was asked for
    /** Every colour the tile has goes through here, once. */
    private fun tint(argb: Int) = if (red) Device.redOnly(argb) else argb

    override fun onTileRequest(requestParams: RequestBuilders.TileRequest): ListenableFuture<TileBuilders.Tile> {
        red = Device.blackoutOn(this)
        val timers = Timers(this).all().sortedBy { it.endMs }
        val clock = DateTimeFormatter.ofPattern("H:mm").withZone(ZoneId.systemDefault())
        val lines = timers.take(2).map {
            (it.label.ifEmpty { "Timer" }) + if (it.ringing) " — done" else " — at ${clock.format(Instant.ofEpochMilli(it.endMs))}"
        }
        val body = Body.latest(this)
        val wrist = buildList {
            if (body.has("heart_rate") && body.optLong("heart_rate_age_s") < 1800) add("${body.getInt("heart_rate")} bpm")
            if (body.has("steps_today")) add("%,d steps".format(body.getInt("steps_today")))
        }.joinToString(" · ")
        val colors = Colors(tint(mint), tint(0xFF0E2A22.toInt()), tint(0xFF202124.toInt()), tint(0xFFFFFFFF.toInt()))
        val talk = Chip.Builder(this,
            ModifiersBuilders.Clickable.Builder().setId("talk").setOnClick(
                ActionBuilders.LaunchAction.Builder().setAndroidActivity(
                    ActionBuilders.AndroidActivity.Builder().setPackageName(packageName)
                        .setClassName(MainActivity::class.java.name)
                        .addKeyToExtraMapping(MainActivity.EXTRA_TALK, ActionBuilders.booleanExtra(true))
                        .build()).build()).build(),
            requestParams.deviceConfiguration)
            .setPrimaryLabelContent("Talk to Puck")
            .setChipColors(ChipColors.primaryChipColors(colors))
            .build()
        val content = LayoutElementBuilders.Column.Builder()
        if (lines.isEmpty()) {
            content.addContent(text("No timers running", Typography.TYPOGRAPHY_BODY2, 0xFFB0B5BC.toInt()))
        } else {
            lines.forEach { content.addContent(text(it, Typography.TYPOGRAPHY_BODY1, amber)) }
        }
        if (wrist.isNotEmpty()) {
            content.addContent(LayoutElementBuilders.Spacer.Builder().setHeight(dp(4f)).build())
            content.addContent(text(wrist, Typography.TYPOGRAPHY_CAPTION1, 0xFF9DB0AA.toInt()))
        }
        val layout = PrimaryLayout.Builder(requestParams.deviceConfiguration)
            .setPrimaryLabelTextContent(text("Puck", Typography.TYPOGRAPHY_CAPTION1, mint))
            .setContent(content.build())
            .setPrimaryChipContent(talk)
            .build()
        val tile = TileBuilders.Tile.Builder()
            .setResourcesVersion("1")
            // A minute is plenty: timer changes push an update (Glance.refresh).
            .setFreshnessIntervalMillis(60_000)
            .setTileTimeline(TimelineBuilders.Timeline.fromLayoutElement(layout))
            .build()
        return Futures.immediateFuture(tile)
    }

    @Deprecated("Deprecated in the tiles API, still what this version calls")
    override fun onTileResourcesRequest(requestParams: RequestBuilders.ResourcesRequest): ListenableFuture<ResourceBuilders.Resources> =
        Futures.immediateFuture(ResourceBuilders.Resources.Builder().setVersion("1").build())

    private fun text(s: String, typography: Int, color: Int) =
        Text.Builder(this, s).setTypography(typography).setColor(argb(tint(color))).setMaxLines(2).build()
}
