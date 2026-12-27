package net.puck.watch

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.util.Log
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/**
 * A ready-made build (GitHub's has no addresses in it) told where its Puck is, from a computer, over adb:
 *
 *     adb shell am broadcast -a net.puck.watch.SETUP -n net.puck.watch/.Setup --es home 192.168.1.10:8000 [--es away https://name.tailnet.ts.net]
 *
 * Only adb's shell, root and the system can send it: the manifest asks whoever sends it for
 * android.permission.INSTALL_PACKAGES, which is signature|privileged (0x12 in the platform's own manifest, android-35's
 * android.jar): `pm grant` can't give it to an app, as it could DUMP (signature|privileged|development, 0x32), which
 * apps ask their users to grant over adb. The shell holds it for `pm install` (AOSP's packages/Shell manifest: relied on,
 * not seen here). What it sets wins over what the app was built with; an empty string takes that address away, one left
 * out stays as it is, and anything but a string changes nothing. A new away address is another server: the watch is no
 * longer paired, and pairs again there. `am broadcast` prints what the watch has now, or why nothing was changed.
 */
class Setup : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION) return
        val extras = intent.extras
        @Suppress("DEPRECATION")   // Bundle.get: the one way to see an extra that isn't a string, to refuse it
        val given = listOf("home", "away").filter { extras?.containsKey(it) == true }.associateWith { extras?.get(it) }
        val said = fromExtras(context.getSharedPreferences("puck", Context.MODE_PRIVATE), given)
        PuckService.ready.drop()   // (what was got ready leads to where Puck was)
        Log.i("PuckSetup", said)
        resultData = said
        resultCode = if (said.startsWith(SET)) 0 else 1
    }

    companion object {
        const val ACTION = "net.puck.watch.SETUP"
        const val HOME = "set_home"   // in the app's "puck" preferences: these win over BuildConfig (PuckClient.setHome)
        const val AWAY = "set_away"
        /** Puck's server's own port (PUCK_PORT), for a home address given without one. */
        const val PORT = 8000
        private const val SET = "set up:"
        private val NAME = Regex("""(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*""")
        private val QUAD_PART = Regex("""0|[1-9]\d{0,2}""")       // decimal, no leading zero: never read as octal
        private val NUMBERISH = Regex("""\d+|0x[0-9a-f]*""")       // what a resolver may read as a number

        /**
         * "192.168.1.10", "192.168.1.10:8000", "puckbox.local:8000": the address as the watch keeps it (Puck's port if none
         * was given); null for anything else: a scheme, a path, an IPv6 address, and anything that can't be a server on
         * the watch's Wi-Fi. That is the watch itself (localhost, 127.x), "any" (0.x), everyone (multicast, 240.x and up,
         * the broadcast address), a link-local 169.254.x, and every way of writing a number that isn't a plain dotted quad
         * (0x7f000001, 2130706433, 0177.0.0.1), which a resolver may read as any of those.
         */
        fun homeAddress(given: String): String? {
            val m = Regex("""([A-Za-z0-9.-]+?)\.?(?::(\d{1,5}))?""").matchEntire(given.trim()) ?: return null
            val host = m.groupValues[1].lowercase()
            val port = m.groupValues[2].ifEmpty { "$PORT" }.toInt()
            if (port !in 1..65535) return null
            val labels = host.split('.')
            if (labels.all { NUMBERISH.matches(it) }) {   // a number: a plain dotted quad, and one Puck can be at, or nothing
                if (labels.size != 4 || !labels.all { QUAD_PART.matches(it) && it.toInt() <= 255 }) return null
                val (a, b) = labels.map { it.toInt() }
                if (a == 0 || a == 127 || a >= 224 || a == 169 && b == 254) return null
            } else if (!NAME.matches(host) || host == "localhost" || host.endsWith(".localhost")) return null
            return "$host:$port"
        }

        /** "https://name.tailnet.ts.net": the address as the watch keeps it; null for anything but https to a host, with
         *  nothing after it. The key only ever goes over https (ServerCheck.away). */
        fun awayAddress(given: String): String? {
            val s = given.trim()
            if (!s.startsWith("https://", ignoreCase = true)) return null
            val url = s.toHttpUrlOrNull() ?: return null
            if (url.username.isNotEmpty() || url.password.isNotEmpty() || url.encodedPath != "/" || url.query != null || url.fragment != null) return null
            return url.toString().removeSuffix("/")
        }

        /** The broadcast's extras, "home" and "away": each a string, or left out. Anything else (an --ei, a null) is an
         *  error that changes nothing, never an address taken away. */
        fun fromExtras(prefs: SharedPreferences, extras: Map<String, Any?>,
                       builtHome: String = BuildConfig.PUCK_SERVER, builtAway: String = BuildConfig.PUCK_AWAY): String {
            for (k in listOf("home", "away")) if (k in extras && extras[k] !is String) return "not set up: $k isn't a string (give it with --es)"
            return set(prefs, extras["home"] as String?, extras["away"] as String?, builtHome, builtAway)
        }

        /** Sets what was given (null: left as it is), all of it or, if any of it isn't an address, none. Says what the
         *  watch has now, or why nothing was changed. */
        fun set(prefs: SharedPreferences, home: String?, away: String?,
                builtHome: String = BuildConfig.PUCK_SERVER, builtAway: String = BuildConfig.PUCK_AWAY): String {
            val newHome = home?.let { if (it.isBlank()) "" else homeAddress(it) ?: return "not set up: home \"$it\" can't be Puck on your Wi-Fi (an IPv4 address there or a host name, with a port if it isn't $PORT)" }
            val newAway = away?.let { if (it.isBlank()) "" else awayAddress(it) ?: return "not set up: away \"$it\" isn't an https address with nothing after the host" }
            val homeWas = prefs.getString(HOME, null) ?: builtHome
            val awayWas = prefs.getString(AWAY, null) ?: builtAway
            val edit = prefs.edit()
            newHome?.let { edit.putString(HOME, it) }
            newAway?.let { edit.putString(AWAY, it) }
            val otherServer = newAway != null && newAway != awayWas
            if (otherServer) edit.putBoolean("paired", false)   // another server: pairing is with that one, from scratch
            if (otherServer || newHome != null && newHome != homeWas) edit.remove(PuckClient.FOUND_HOME).remove(PuckClient.FOUND_ID).remove(PuckClient.HOME_AS)
            edit.commit()
            val nowHome = newHome ?: homeWas
            val nowAway = newAway ?: awayWas
            return "$SET home ${nowHome.ifEmpty { "none" }}, away ${nowAway.ifEmpty { "none" }}" +
                if (otherServer && nowAway.isNotEmpty()) "; pair it again (puck-net pair, with the code it shows)" else ""
        }

        /** What is wrong with an app that was built to look for Puck at [newHome] and [newAway], in the place of this one ("":
         *  nothing). One built for another Puck, or a ready-made one, which has no address in it, would never find this
         *  watch's again, and only a computer could mend that. What was set here outlasts an update, and wins. */
        fun astray(prefs: SharedPreferences, newHome: String, newAway: String,
                   builtHome: String = BuildConfig.PUCK_SERVER, builtAway: String = BuildConfig.PUCK_AWAY): String {
            val setHome = prefs.getString(HOME, null)
            val setAway = prefs.getString(AWAY, null)
            val away = setAway ?: builtAway
            // (The way from away works at home too: with that one as it was, Puck may have moved at home.)
            val (was, now) = if (away.isNotEmpty()) away to (setAway ?: newAway) else (setHome ?: builtHome) to (setHome ?: newHome)
            // (Puck may say this aloud: `watch-publish --status` has the addresses)
            return if (was == now) "" else if (now.isEmpty()) "it was built without Puck's address" else "it was built for another Puck"
        }
    }
}
