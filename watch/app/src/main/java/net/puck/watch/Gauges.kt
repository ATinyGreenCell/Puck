package net.puck.watch

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import kotlin.math.PI
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * The watch's sensors as bench instruments, on the whole screen until a tap: the speed of a shaker it is
 * strapped to (accelerometer), of a stir plate it is held near (the bar's magnet, by the compass), and the light
 * where it is (lux). None needs a permission. The last steady speed stays up when the watch is picked
 * up again, since nobody can read it going round.
 */
class Gauges(context: Context, private val scope: CoroutineScope) {
    enum class Kind { Shaker, Stir, Light }

    /** [value]: rpm or lux, null until there is one. [steady]: now; otherwise it is the last that was. */
    data class Gauge(val kind: Kind, val value: Int? = null, val steady: Boolean = false, val orbitMm: Int? = null)

    val gauge = MutableStateFlow<Gauge?>(null)

    private val sensors = context.getSystemService(SensorManager::class.java)
    private var watching: Job? = null
    private var up: Any? = null   // which instrument is up (one of its own each time it is opened): see show()

    /** One reading, taken now and let go of again: the server asks for these by name when they ask a
     *  question rather than for a gauge (bodies.ASKED_FOR). Nothing goes on the screen.
     *
     *  Which of these the watch actually has is reported when it connects, so the server never asks for
     *  one that isn't there; this still answers with nothing rather than a made-up number if it is gone.
     *  Measured on the Pixel Watch 4: pressure and light need no permission, skin temperature needs
     *  health.READ_SKIN_TEMPERATURE, and the PPG, ECG and GSR are behind Google's own permission and
     *  cannot be read at all. */
    suspend fun read(what: String): JSONObject {
        val type = ONE_OFF[what] ?: throw IllegalArgumentException("no such sensor")
        val sensor = sensors.getDefaultSensor(type) ?: throw IllegalStateException("this watch has no $what")
        val out = JSONObject()
        var registered = false
        val thread = HandlerThread("reading").apply { start() }
        try {
            val value = withTimeoutOrNull(READING_MS) {
                suspendCancellableCoroutine { cont ->
                    val listener = object : SensorEventListener {
                        override fun onSensorChanged(e: SensorEvent) {
                            sensors.unregisterListener(this)
                            if (cont.isActive) cont.resume(reading(what, e)) {_, _, _ -> }
                        }
                        override fun onAccuracyChanged(s: Sensor, accuracy: Int) {}
                    }
                    registered = sensors.registerListener(listener, sensor, SensorManager.SENSOR_DELAY_UI,
                                                          Handler(thread.looper))
                    if (!registered && cont.isActive) cont.resume(null) {_, _, _ -> }
                    cont.invokeOnCancellation { sensors.unregisterListener(listener) }
                }
            }
            when {
                // The off-body sensor answers 1 on a wrist and 0 off it; the server keeps that one as a
                // flag, not a number, and refuses a float for it (bodies.clean_readings).
                what == "on_wrist" && value != null -> out.put(READING_NAME[what], value >= 0.5f)
                // Step cadence only fires while there are steps. Registered, permitted, and silent for
                // two and a half seconds means they are standing still -- which is a reading, not a
                // failure, and "I couldn't get a reading" would be the wrong thing to say.
                what == "cadence" && value == null && registered -> out.put(READING_NAME[what], 0.0)
                value != null -> out.put(READING_NAME[what], value.toDouble())
            }
        } finally {
            thread.quitSafely()
        }
        return out
    }

    /** A tool call from the server; null for a tool that isn't this one. Light is answered with the reading. */
    suspend fun call(name: String, args: JSONObject): JSONObject? {
        if (name == "self.sensor.read") return read(args.optString("what"))
        if (name != "self.instrument.open") return null
        val kind = when (args.optString("kind")) { "shaker" -> Kind.Shaker; "stir" -> Kind.Stir; "light" -> Kind.Light
            else -> throw IllegalArgumentException("no such instrument") }
        open(kind)
        val out = JSONObject().put("kind", args.optString("kind"))
        if (kind == Kind.Light) withTimeoutOrNull(1500) { gauge.first { it?.kind == kind && it.value != null } }?.value?.let { out.put("lux", it) }
        return out
    }

    /** What instrument [mine] shows; nothing any more once it is put away, or another is up. The one before is cancelled, not
     *  waited for: in the middle of working out its speed it still put that up over the new one, or took the new one off the
     *  screen as it ended, and "how bright is it?" was answered with the shaker's 120 (2026-12-22). */
    @Synchronized private fun show(mine: Any, g: Gauge?) { if (mine === up) gauge.value = g }

    @Synchronized fun open(kind: Kind) {
        watching?.cancel()
        val sensor = sensors.getDefaultSensor(when (kind) {
            Kind.Shaker -> Sensor.TYPE_ACCELEROMETER; Kind.Stir -> Sensor.TYPE_MAGNETIC_FIELD; Kind.Light -> Sensor.TYPE_LIGHT
        }) ?: throw IllegalStateException("this watch has no sensor for $kind")
        val mine = Any().also { up = it }
        gauge.value = Gauge(kind)
        watching = scope.launch {
            val turning = if (kind == Kind.Shaker) Turning(0.4, 10.0, 0.06) else Turning(0.8, 24.0, 1.5)
            val thread = HandlerThread("gauge").apply { start() }
            val listener = object : SensorEventListener {
                override fun onSensorChanged(e: SensorEvent) {
                    if (kind == Kind.Light) show(mine, Gauge(kind, e.values[0].roundToInt(), steady = true))
                    else turning.feed(e.timestamp, e.values[0], e.values[1], e.values[2])
                }
                override fun onAccuracyChanged(s: Sensor, accuracy: Int) {}
            }
            try {
                val every = if (kind == Kind.Shaker) 10_000 else if (kind == Kind.Stir) 20_000 else 200_000
                check(sensors.registerListener(listener, sensor, every, Handler(thread.looper))) { "the sensor refused" }
                var said: Int? = null
                val ends = android.os.SystemClock.elapsedRealtime() + LONGEST_MS
                while (isActive && android.os.SystemClock.elapsedRealtime() < ends) {
                    delay(500)
                    if (kind == Kind.Light) continue
                    val now = turning.read()?.takeIf { it.steady }
                    val rpm = now?.let(::sayable)
                    show(mine, if (rpm != null) Gauge(kind, rpm, true, if (kind == Kind.Shaker) orbitMm(now).roundToInt() else null)
                        else gauge.value?.copy(steady = false) ?: break)
                    if (rpm != null && rpm != said) { said = rpm; Log.i("PuckGauge", "$kind $rpm rpm (strength %.2f)".format(now.strength)) }
                }
            } finally {
                sensors.unregisterListener(listener)
                thread.quitSafely()
            }
            show(mine, null)   // forgotten: the screen may sleep again
        }
    }

    /** True if one was up. */
    @Synchronized fun close(): Boolean {
        watching?.cancel(); watching = null; up = null
        return (gauge.value != null).also { gauge.value = null }
    }

    companion object {
        /** Read once when asked, not watched. The names are the server's (bodies.ASKED_FOR) and the
         *  readings' names are what it expects back (bodies.READING_OF). */
        private val ONE_OFF = mapOf(
            "pressure" to Sensor.TYPE_PRESSURE,
            "light" to Sensor.TYPE_LIGHT,
            "skin_temperature" to 65555,                      // com.google.sensor.skin_temperature
            "on_wrist" to Sensor.TYPE_LOW_LATENCY_OFFBODY_DETECT,
            "cadence" to 131087,                              // com.google.sensor.step_cadence
            "heading" to Sensor.TYPE_ROTATION_VECTOR)
        private val READING_NAME = mapOf(
            "pressure" to "pressure_hpa", "light" to "light_lux", "skin_temp" to "skin_temp_c",
            "skin_temperature" to "skin_temp_c", "on_wrist" to "on_wrist",
            "cadence" to "cadence_spm", "heading" to "heading_deg")
        /** What one event means for each. A heading is not in values[0]: a rotation vector has to be
         *  turned into a compass bearing, and that is the only reason this isn't a plain read. */
        private fun reading(what: String, e: SensorEvent): Float {
            if (what != "heading") return e.values[0]
            val rotation = FloatArray(9)
            SensorManager.getRotationMatrixFromVector(rotation, e.values)
            val angles = FloatArray(3)
            SensorManager.getOrientation(rotation, angles)
            return ((Math.toDegrees(angles[0].toDouble()) + 360.0) % 360.0).toFloat()
        }

        /** A barometer answers in milliseconds; a skin probe can take a moment. */
        private const val READING_MS = 2500L
        /** What this watch can actually be asked for, said when it connects.
         *
         *  Having the sensor is not the same as being allowed to read it. The barometer and the light
         *  sensor need no permission; skin temperature needs health.READ_SKIN_TEMPERATURE, which this
         *  app does not ask for -- a health-data prompt is the wearer's decision to invite, not ours to
         *  spring. Until it is granted the watch simply does not offer it, and Puck says it hasn't got
         *  it rather than failing to read something it claimed. */
        fun askableOn(context: Context): List<String> {
            val m = context.getSystemService(SensorManager::class.java) ?: return emptyList()
            return ONE_OFF.filter { (what, type) ->
                m.getDefaultSensor(type) != null && allowed(context, what)
            }.keys.toList()
        }

        private fun allowed(context: Context, what: String): Boolean {
            val needs = NEEDS_PERMISSION[what] ?: return true
            return context.checkSelfPermission(needs) == android.content.pm.PackageManager.PERMISSION_GRANTED
        }

        private val NEEDS_PERMISSION = mapOf(
            "skin_temperature" to "android.permission.health.READ_SKIN_TEMPERATURE")

        private const val LONGEST_MS = 5 * 60_000L
        /** The top of what the compass can follow (50 times a second). Above 1500 a speed reads as a lower one
         *  (1700 as 1300), and nothing here can tell: Puck says where the limit is. */
        const val MOST_RPM = 1400

        fun sayable(r: Turning.Reading): Int? = r.rpm.roundToInt().takeIf { it <= MOST_RPM }

        /** How wide the platform's circle is: acceleration is radius times speed squared. Near the number on
         *  the shaker's plate (19, 25, 50), the speed can be believed too. */
        fun orbitMm(r: Turning.Reading): Double = 2000 * r.strength / sqrt(2.0) / (2 * PI * r.rpm / 60).pow(2)
    }
}
