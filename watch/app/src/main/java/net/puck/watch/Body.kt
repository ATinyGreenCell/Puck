package net.puck.watch

import android.content.Context
import android.os.Build
import android.os.SystemClock
import android.util.Log
import androidx.health.services.client.HealthServices
import androidx.health.services.client.MeasureCallback
import androidx.health.services.client.PassiveListenerService
import androidx.health.services.client.data.Availability
import androidx.health.services.client.data.DataPointContainer
import androidx.health.services.client.data.DataType
import androidx.health.services.client.data.DeltaDataType
import androidx.health.services.client.data.PassiveListenerConfig
import androidx.health.services.client.data.UserActivityInfo
import androidx.health.services.client.data.UserActivityState
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.Instant
import kotlin.coroutines.resume
import kotlin.math.roundToInt

/**
 * The wearer's body, for the one Puck (server: bodies.py). Health Services, the watch's own:
 *  - in the background (PassiveService): heart rate, the day's steps and whether they are still,
 *    exercising or asleep, as the system batches them, kept in a small local log and sent to
 *    the server the next time Puck is used (the user chose continuous logging, kept on the server);
 *  - on request ("what's my heart rate?"): one fresh heart-rate reading.
 */
object Body {
    private const val TAG = "PuckBody"
    // The log for the server, in pieces: readings go into OPEN, which becomes a piece of its own at
    // PIECE_BYTES. A piece is sent whole and deleted only when the server says it is on disk. (One
    // file, emptied as it was sent, lost whatever was in flight, and wiped itself when full: at a
    // reading every two seconds that was every five hours, not the week it was meant to be.)
    private const val OPEN = "open.jsonl"
    private const val OLD_LOG = "body.jsonl"   // version 0.1's one file
    private const val PIECE_BYTES = 64 * 1024
    private const val MAX_PIECES = 256         // 16 MB, about a week of it; then the oldest goes

    data class Reading(val metric: String, val value: Any, val tMs: Long)

    /** Reported by themselves, as they change. What is read only when asked is added to the hello by
     *  Gauges.askableOn, so the server never asks this watch for a barometer it hasn't got. */
    val SENSORS = listOf("heart_rate", "steps", "activity")

    /** Ask Health Services for the background readings. It forgets this when the watch restarts
     *  (BootReceiver asks again). */
    fun register(context: Context): java.util.concurrent.Future<*>? {
        val config = PassiveListenerConfig.builder()
            .setDataTypes(setOf(DataType.HEART_RATE_BPM, DataType.STEPS_DAILY))
            .setShouldUserActivityInfoBeRequested(true)
            .build()
        return runCatching {
            HealthServices.getClient(context).passiveMonitoringClient
                .setPassiveListenerServiceAsync(PassiveService::class.java, config)
        }.onFailure { Log.w(TAG, "passive monitoring not started: $it") }.getOrNull()
    }

    /** What the hello says this body is. */
    fun hello(context: Context): JSONObject = JSONObject()
        .put("kind", "watch").put("model", Build.MODEL).put("haptics", true)
        .put("sensors", JSONArray(SENSORS + Gauges.askableOn(context)))
        .put("readings", latest(context))

    /** The latest of each reading, with the heart rate's age. */
    fun latest(context: Context): JSONObject {
        val p = context.getSharedPreferences("body", Context.MODE_PRIVATE)
        val out = JSONObject()
        val now = System.currentTimeMillis()
        if (p.contains("heart_rate")) {
            out.put("heart_rate", p.getInt("heart_rate", 0))
            out.put("heart_rate_age_s", age(now, p.getLong("heart_rate_t", now)))
        }
        if (p.getString("steps_day", "") == day(now)) {
            out.put("steps_today", p.getInt("steps_today", 0))
            out.put("steps_today_age_s", age(now, p.getLong("steps_today_t", now)))
        }
        p.getString("activity", null)?.let {
            out.put("activity", it)
            out.put("activity_age_s", age(now, p.getLong("activity_t", now)))
        }
        return out
    }

    private fun age(now: Long, t: Long) = ((now - t) / 1000).coerceAtLeast(0)

    /** Keep readings: the latest of each in preferences, every one in the log for the server. */
    @Synchronized
    fun record(context: Context, readings: List<Reading>) {
        if (readings.isEmpty()) return
        val p = context.getSharedPreferences("body", Context.MODE_PRIVATE)
        val edit = p.edit()
        readings.groupBy { it.metric }.forEach { (metric, of) ->
            val newest = of.maxByOrNull { it.tMs }!!
            val kept = p.getLong("${metric}_t", 0)
            // A late batch isn't the latest. (One kept from a clock that was ahead doesn't shut out all others.)
            if (newest.tMs < kept && kept < System.currentTimeMillis() + 60_000) return@forEach
            edit.putLong("${metric}_t", newest.tMs)
            when (val v = newest.value) {
                is Int -> edit.putInt(metric, v)
                is String -> edit.putString(metric, v)
            }
            if (metric == "steps_today") edit.putString("steps_day", day(newest.tMs))
        }
        edit.apply()
        runCatching {
            val open = File(folder(context), OPEN)
            open.appendText(readings.joinToString("") {
                JSONObject().put("t", it.tMs).put("metric", it.metric).put("value", it.value).toString() + "\n"
            })
            if (open.length() >= PIECE_BYTES) closePiece(context)
        }.onFailure { Log.w(TAG, "readings not logged: $it") }   // a full disk mustn't stop Puck
    }

    private fun folder(context: Context): File {
        val folder = File(context.filesDir, "body").apply { mkdirs() }
        val old = File(context.filesDir, OLD_LOG)
        if (old.exists()) {   // from version 0.1: in pieces the server takes whole
            old.readLines().chunked(1000).forEachIndexed { i, lines ->
                File(folder, "%013d-%03d.jsonl".format(0, i)).writeText(lines.joinToString("\n", postfix = "\n"))
            }
            old.delete()
        }
        return folder
    }

    private fun pieces(context: Context): List<File> =
        folder(context).listFiles { f -> f.name != OPEN && f.name.endsWith(".jsonl") }.orEmpty().sortedBy { it.name }

    private fun closePiece(context: Context) {
        val open = File(folder(context), OPEN)
        if (open.length() == 0L) return
        var name = System.currentTimeMillis()
        while (File(open.parentFile, "%013d-000.jsonl".format(name)).exists()) name++
        open.renameTo(File(open.parentFile, "%013d-000.jsonl".format(name)))
        pieces(context).dropLast(MAX_PIECES).forEach { it.delete() }
    }

    /** The oldest piece not yet on the server: its name and its readings. Null when all are there. */
    @Synchronized
    fun nextPiece(context: Context): Pair<String, JSONArray>? = runCatching {
        if (pieces(context).isEmpty()) closePiece(context)
        val piece = pieces(context).firstOrNull() ?: return null
        val out = JSONArray()
        piece.readLines().forEach { line -> runCatching { out.put(JSONObject(line)) } }   // not half a line
        piece.name to out
    }.onFailure { Log.w(TAG, "the log couldn't be read: $it") }.getOrNull()

    /** The server has this piece on disk. */
    @Synchronized
    fun kept(context: Context, name: String) {
        pieces(context).firstOrNull { it.name == name }?.delete()
    }

    /** One fresh heart rate, from the sensor now (null after the timeout: no steady contact). */
    suspend fun measureHeartRate(context: Context, timeoutMs: Long = 15_000): Int? {
        val client = HealthServices.getClient(context).measureClient
        return withTimeoutOrNull(timeoutMs) {
            suspendCancellableCoroutine { cont ->
                val callback = object : MeasureCallback {
                    override fun onAvailabilityChanged(dataType: DeltaDataType<*, *>, availability: Availability) {}
                    override fun onDataReceived(data: DataPointContainer) {
                        val bpm = data.getData(DataType.HEART_RATE_BPM).lastOrNull()?.value ?: return
                        if (bpm <= 0 || !cont.isActive) return
                        client.unregisterMeasureCallbackAsync(DataType.HEART_RATE_BPM, this)
                        val v = bpm.roundToInt()
                        record(context, listOf(Reading("heart_rate", v, System.currentTimeMillis())))
                        cont.resume(v)
                    }
                }
                client.registerMeasureCallback(DataType.HEART_RATE_BPM, callback)
                cont.invokeOnCancellation { client.unregisterMeasureCallbackAsync(DataType.HEART_RATE_BPM, callback) }
            }
        }
    }

    /** The server's self.body.status: the latest readings, and a fresh heart rate if asked. */
    suspend fun status(context: Context, measure: Boolean): JSONObject {
        if (measure) measureHeartRate(context)
        return latest(context)
    }

    /** The day a reading belongs to: its own, not the day it was delivered (a batch that arrives
     *  after midnight brought yesterday's steps as today's). */
    private fun day(tMs: Long): String =
        Instant.ofEpochMilli(tMs).atZone(java.time.ZoneId.systemDefault()).toLocalDate().toString()

    /** Boot time as an instant: Health Services stamps its samples relative to it. */
    fun bootInstant(): Instant = Instant.ofEpochMilli(System.currentTimeMillis() - SystemClock.elapsedRealtime())
}

/** Health Services hands this the background readings, even while Puck isn't open. */
class PassiveService : PassiveListenerService() {
    override fun onNewDataPointsReceived(dataPoints: DataPointContainer) {
        val boot = Body.bootInstant()
        Body.record(this, dataPoints.getData(DataType.HEART_RATE_BPM).filter { it.value > 0 }.map {
            Body.Reading("heart_rate", it.value.roundToInt(), it.getTimeInstant(boot).toEpochMilli())
        } + dataPoints.getData(DataType.STEPS_DAILY).map {
            Body.Reading("steps_today", it.value.toInt(), it.getEndInstant(boot).toEpochMilli())
        })
    }

    override fun onUserActivityInfoReceived(info: UserActivityInfo) {
        val activity = when (info.userActivityState) {
            UserActivityState.USER_ACTIVITY_EXERCISE -> "exercising"
            UserActivityState.USER_ACTIVITY_ASLEEP -> "asleep"
            UserActivityState.USER_ACTIVITY_PASSIVE -> "still"
            else -> return
        }
        Body.record(this, listOf(Body.Reading("activity", activity, info.stateChangeTime.toEpochMilli())))
    }
}
