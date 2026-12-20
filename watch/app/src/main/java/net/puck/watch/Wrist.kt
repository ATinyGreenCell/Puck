package net.puck.watch

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log

/** One movement the gyroscope saw: its samples, what the detector made of it, and what it decided.
 *  Kept only while something is recording (gestures.py); ordinary use buffers nothing. A sample is
 *  [t, x, y, z]: t in nanoseconds from the movement's first sample, on the sensor's own clock. */
class Movement(val samples: List<FloatArray>, val seen: String, val decided: Boolean)

/** Listens for a flick of the wrist (Motion.kt), only for as long as there is something for it to do.
 *
 *  `watching`: given one, every movement the detector judges is handed over with the samples it was
 *  judged from -- the ones it called a flick and the ones it did not. The limits in Motion.kt are nine
 *  hand-set constants, and the only way to judge them is against movements that really happened; the
 *  summary alone is not enough, because the summary is produced *by* the constants being judged. */
class Wrist(context: Context, private val what: String, private val longestMs: Long = 0,
            private val watching: ((Movement) -> Unit)? = null, private val flicked: () -> Unit) : SensorEventListener {
    private val sensors = context.getSystemService(SensorManager::class.java)
    private val flick = Flick()
    private val main = Handler(Looper.getMainLooper())
    private val give = Runnable { stop() }
    private var from = 0L
    private var seen = ""
    /** The samples of the movement being judged, kept only when something is watching: the three rates,
     *  and beside them ([keptAt]) each one's time, whole. A flick is under a second at 50 Hz, and this is
     *  cleared at every still moment. */
    private val kept = ArrayList<FloatArray>()
    private val keptAt = ArrayList<Long>()

    fun start() {
        val gyro = sensors.getDefaultSensor(Sensor.TYPE_GYROSCOPE) ?: return
        from = SystemClock.elapsedRealtime() + SETTLE_MS
        if (!sensors.registerListener(this, gyro, 20_000)) Log.w(TAG, "no gyroscope for $what")
        if (longestMs > 0) main.postDelayed(give, longestMs)
    }

    fun stop() { sensors.unregisterListener(this); main.removeCallbacks(give) }

    override fun onSensorChanged(e: SensorEvent) {
        if (watching != null) {
            if (kept.size >= MOST_KEPT) { kept.removeAt(0); keptAt.removeAt(0) }
            kept.add(floatArrayOf(e.values[0], e.values[1], e.values[2]))
            keptAt.add(e.timestamp)
        }
        val yes = flick.feed(e.timestamp, e.values[0], e.values[1], e.values[2])
        if (flick.seen != seen) {   // near misses too: how the limits in Motion.kt are to be judged
            seen = flick.seen
            Log.i(TAG, "${if (yes) "a flick" else "not a flick"} ($what): $seen")
            watching?.let { watch ->
                // The samples it was judged from, while they are still here. Taken before anything
                // else runs on them, because the next sample starts the next movement. Their times from
                // the first of them before they become floats: nanoseconds since the watch started are
                // more than a float holds (a day up, ±8 ms; a week, 67 ms steps; audit, 2026-12-19).
                val first = keptAt.firstOrNull() ?: 0L
                watch(Movement(kept.indices.map { i -> floatArrayOf((keptAt[i] - first).toFloat(), kept[i][0], kept[i][1], kept[i][2]) },
                    seen, yes))
                kept.clear(); keptAt.clear()
            }
        }
        // The wrist that was just raised to look is still settling.
        if (yes && SystemClock.elapsedRealtime() > from) flicked()
    }
    override fun onAccuracyChanged(s: Sensor, accuracy: Int) {}

    private companion object {
        const val TAG = "PuckWrist"; const val SETTLE_MS = 400L
        /** 8 seconds at 50 Hz: past that it is not one movement, and the oldest is dropped. */
        const val MOST_KEPT = 400
    }
}
