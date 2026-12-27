package net.puck.watch

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioManager
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.provider.Settings
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONObject
import kotlin.math.roundToInt

/**
 * The watch itself, for "how's your battery", "louder", "how's the Wi-Fi", "flashlight on", "blackout
 * mode" and "screen at 40 percent": the puck's own tools, answered the same way, so the server needs
 * nothing new to ask. Nothing here needs a permission. Brightness and blackout mode are Puck's own
 * screen only: the watch sets its own by the light around it, and setting it for the whole watch would
 * end that. Brightness lasts until Puck is closed. Blackout mode lasts until it is turned off, as on the
 * bench puck: a room kept dark is still dark when Puck is opened again, or when a timer rings in it.
 */
class Device(private val context: Context, private val stream: () -> Int, private val link: () -> Link?) {
    /** How the open conversation travels. */
    class Link(val network: Network, val wifi: Boolean)

    val torch = MutableStateFlow("")        // "", "white" or "red"
    val brightness = MutableStateFlow(0)    // percent; 0: the watch's own
    private val kept = context.getSharedPreferences(SCREEN, Context.MODE_PRIVATE)

    /** Blackout mode: everything Puck draws in red only, and dim, for a room that is kept dark. Written down,
     *  because Puck's screen is made anew every time it is opened and the timer alert is a screen of its own:
     *  kept in memory only, a swipe away and back, or a timer ringing, lit the room it was asked for in. */
    val blackout = MutableStateFlow(kept.getBoolean("blackout", false))
    val dark = MutableStateFlow(darkLevel(context))   // percent while it is on: a level of its own, as on the bench puck

    private fun keep() = kept.edit().putBoolean("blackout", blackout.value).putInt("dark", dark.value).apply()

    private val audio = context.getSystemService(AudioManager::class.java)

    /** A tool call from the server; null for a tool that isn't one of these. */
    fun call(name: String, args: JSONObject): JSONObject? = when (name) {
        "self.power.status" -> power()
        "self.system.health" -> JSONObject().put("network", wifi()).put("phone", link()?.wifi == false)
        "self.audio.status" -> JSONObject().put("volume", volume())
        "self.audio_speaker.set_volume" -> {
            val most = audio.getStreamMaxVolume(stream())
            audio.setStreamVolume(stream(), step(args.getInt("volume"), most), 0)
            JSONObject().put("volume", volume())
        }
        "self.screen.brightness" -> {
            val level = if (blackout.value) dark else brightness   // blackout keeps its own
            val now = level.value.takeIf { it > 0 } ?: watchBrightness()
            level.value = (if (args.has("change")) now + args.getInt("change") else args.getInt("percent")).coerceIn(1, 100)
            keep()
            JSONObject().put("brightness", level.value).put("mode", mode())
        }
        "self.screen.mode" -> {
            blackout.value = args.optString("mode") == "blackout"
            keep()
            Glance.refresh(context)   // the tile is Puck's to draw: red too, now (PuckTile)
            JSONObject().put("mode", mode()).put("brightness", if (blackout.value) dark.value else brightness.value)
        }
        "self.screen.flashlight" -> {
            torch.value = when (args.optString("color")) { "off" -> ""; "red" -> "red"; else -> "white" }
            JSONObject().put("color", torch.value.ifEmpty { "off" })
        }
        else -> null
    }

    private fun mode() = if (blackout.value) "blackout" else "normal"

    private fun volume() = (100f * audio.getStreamVolume(stream()) / audio.getStreamMaxVolume(stream())).roundToInt()

    private fun watchBrightness() =
        (Settings.System.getInt(context.contentResolver, Settings.System.SCREEN_BRIGHTNESS, 128) / 2.55f).roundToInt().coerceIn(1, 100)

    private fun power(): JSONObject {
        val now = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            ?: throw IllegalStateException("the battery doesn't say")
        val level = now.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
        val scale = now.getIntExtra(BatteryManager.EXTRA_SCALE, 100)
        check(level >= 0 && scale > 0) { "the battery doesn't say" }
        return JSONObject().put("battery_present", true).put("level", 100 * level / scale)
            .put("charging", now.getIntExtra(BatteryManager.EXTRA_STATUS, -1) == BatteryManager.BATTERY_STATUS_CHARGING)
            .put("usb_power", now.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0)
    }

    /** The signal of the Wi-Fi this conversation is on. Not its name: Android gives that only to apps
     *  allowed to know where the watch is. */
    private fun wifi(): JSONObject {
        val on = link()?.takeIf { it.wifi } ?: return JSONObject().put("connected", false)
        val has = context.getSystemService(ConnectivityManager::class.java).getNetworkCapabilities(on.network)
        val out = JSONObject().put("connected", has != null)
        val rssi = has?.signalStrength ?: NetworkCapabilities.SIGNAL_STRENGTH_UNSPECIFIED
        if (rssi != NetworkCapabilities.SIGNAL_STRENGTH_UNSPECIFIED) out.put("rssi", rssi)
        return out
    }

    companion object {
        /** A volume in percent as one of the watch's few steps: never silent, whatever is asked. */
        fun step(percent: Int, most: Int) = (percent / 100f * most).roundToInt().coerceIn(1, most)

        /** Where blackout mode starts, in percent: the bench puck's own. */
        const val DARK = 15
        const val SCREEN = "screen"   // (preferences)

        /** For a screen that is not Puck's main one (the timer alert): whether blackout mode is on, and how dim. */
        fun blackoutOn(context: Context) = context.getSharedPreferences(SCREEN, Context.MODE_PRIVATE).getBoolean("blackout", false)
        fun darkLevel(context: Context) = context.getSharedPreferences(SCREEN, Context.MODE_PRIVATE).getInt("dark", DARK).coerceIn(1, 100)

        /**
         * Red only, for the whole of Puck's screen: each pixel's brightness goes to red and nothing to green
         * or blue. A little more than its plain luminance, so that the blues and violets the cloud is drawn in
         * (dark, by luminance) are still there to see. Used twice, because Puck's screen is drawn twice: the
         * words by Compose (Screen.kt, redOnly) and the cloud by the graphics chip on a surface of its own
         * (CloudView's shader), which no filter over the window reaches.
         */
        val RED_ONLY = floatArrayOf(
            0.45f, 0.75f, 0.35f, 0f, 0f,
            0f, 0f, 0f, 0f, 0f,
            0f, 0f, 0f, 0f, 0f,
            0f, 0f, 0f, 1f, 0f)

        /** One colour (ARGB) as blackout mode draws it, through [RED_ONLY]: for what Puck draws without Compose,
         *  its tile. */
        fun redOnly(argb: Int): Int {
            val r = argb shr 16 and 0xFF; val g = argb shr 8 and 0xFF; val b = argb and 0xFF
            val red = (RED_ONLY[0] * r + RED_ONLY[1] * g + RED_ONLY[2] * b + RED_ONLY[4]).roundToInt().coerceIn(0, 255)
            return (argb and 0xFF000000.toInt()) or (red shl 16)
        }

        /** How bright Puck's screen is to be, as the window wants it; [NONE]: the watch decides. */
        fun screenBrightness(torch: String, blackout: Boolean, dark: Int, brightness: Int): Float = when {
            torch.isNotEmpty() -> 1f          // a light asked for is a light, in blackout mode too
            blackout -> dark / 100f
            brightness > 0 -> brightness / 100f
            else -> NONE
        }
        const val NONE = -1f   // WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE

        /** The red goes over everything but a white light: asked for white, it is white. */
        fun red(torch: String, blackout: Boolean) = blackout && torch != "white"
    }
}
