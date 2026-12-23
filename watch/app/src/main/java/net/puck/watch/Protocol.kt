package net.puck.watch

import android.content.Context
import android.util.Log
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONArray
import org.json.JSONObject

/**
 * The protocol that is open, on the wrist: every step, kept here, so that a flick of the wrist or an arrow
 * shows the next one at once, with or without a connection. The server has the last word (it sends
 * self.screen.protocol whenever a step moves by voice); a step moved here is told to it at once when a
 * conversation is open, else with the next hello, and counts unless it was moved there since.
 */
class Protocol(context: Context) {
    data class Step(val cue: String, val seconds: Int)

    /** [step] from 1. [moved]: when, for the server and for "still at it?". [told]: the server knows.
     *  [timerAt]: the step whose timer was started from here, 0 for none: for the server. (Whether it still runs, the
     *  timers say: PuckClient.stepTimerRuns.) */
    data class Open(val slug: String, val title: String, val steps: List<Step>, val step: Int, val moved: Long,
                    val told: Boolean = true, val timerAt: Int = 0) {
        val now get() = steps[step - 1]
    }

    /** What an asked-for move came to. [Stale]: it was left for hours, so the first move only says where it is. */
    enum class Moved { Yes, Stale, First, Last, Unknown }

    private val prefs = context.getSharedPreferences("protocol", Context.MODE_PRIVATE)
    val open = MutableStateFlow(prefs.getString("open", null)?.let { read(it) })

    private fun set(o: Open?) {
        open.value = o
        prefs.edit().apply { if (o == null) remove("open") else putString("open", write(o)) }.apply()
    }

    /** A tool call from the server; null for a tool that isn't this one. */
    @Synchronized fun call(name: String, args: JSONObject): JSONObject? {
        if (name != "self.screen.protocol") return null
        val next = shown(open.value, args, System.currentTimeMillis())
        set(next)
        return JSONObject().put("step", next?.step ?: 0)
    }

    /** One step on or back, from here. */
    @Synchronized fun move(by: Int): Moved {
        val (o, what) = moved(open.value ?: return Moved.Unknown, by, System.currentTimeMillis())
        set(o)
        Log.i("PuckProtocol", "${if (by > 0) "next" else "back"}: $what, step ${o.step} of ${o.steps.size}")
        return what
    }

    /** This step's timer was started here. */
    @Synchronized fun timed() { open.value?.let { set(it.copy(timerAt = it.step, told = false)) } }

    /** What the server hasn't heard yet, or null. */
    fun news(): JSONObject? = open.value?.takeIf { !it.told }?.let {
        JSONObject().put("type", "protocol").put("slug", it.slug).put("step", it.step).put("timer_at", it.timerAt)
            .put("ago_s", ((System.currentTimeMillis() - it.moved) / 1000).coerceAtLeast(0))
    }

    /** Its answer: where it is now, by the server. Not for a step moved again meanwhile: that is on its way. */
    @Synchronized fun heard(msg: JSONObject) {
        val o = open.value ?: return
        if (msg.optString("slug") != o.slug) { if (msg.optInt("step") == 0 && msg.optString("was") == o.slug) set(null); return }
        if (msg.optInt("was") != o.step) return
        set(o.copy(step = msg.optInt("step").coerceIn(1, o.steps.size), told = true))
    }

    companion object {
        private const val STALE_MS = 4 * 3600_000L   // the server's own limit (protocols.STALE_AFTER)

        fun shown(was: Open?, args: JSONObject, now: Long): Open? {
            val step = args.optInt("step"); val of = args.optInt("of")
            if (step < 1 || of < step || of > 500) return null
            val slug = args.optString("slug")
            val sent = args.optJSONArray("steps")
            val same = was?.takeIf { slug.isNotEmpty() && it.slug == slug && it.steps.size == of }
            val steps = when {
                sent != null && sent.length() == of -> List(of) { k -> sent.getJSONObject(k).let { Step(it.optString("cue"), it.optInt("seconds")) } }
                same != null -> same.steps
                else -> List(of) { Step("", 0) }   // an older server sends the one step only
            }.let { all -> if (all[step - 1].cue.isEmpty()) all.toMutableList().also { it[step - 1] = Step(args.optString("text"), 0) } else all }
            return Open(slug, args.optString("title"), steps, step, now, told = true, timerAt = same?.timerAt ?: 0)
        }

        fun moved(o: Open, by: Int, now: Long): Pair<Open, Moved> {
            val to = o.step + by
            return when {
                to < 1 -> o to Moved.First
                to > o.steps.size -> o to Moved.Last   // finishing it is said out loud, never done by a wrist
                by > 0 && now - o.moved > STALE_MS -> o.copy(moved = now, told = false) to Moved.Stale
                o.steps[to - 1].cue.isEmpty() -> o to Moved.Unknown
                else -> o.copy(step = to, moved = now, told = false) to Moved.Yes
            }
        }

        fun write(o: Open): String = JSONObject().put("slug", o.slug).put("title", o.title).put("step", o.step).put("moved", o.moved)
            .put("told", o.told).put("timer_at", o.timerAt)
            .put("steps", JSONArray().apply { o.steps.forEach { put(JSONObject().put("cue", it.cue).put("seconds", it.seconds)) } }).toString()

        fun read(s: String): Open? = runCatching {
            val o = JSONObject(s); val a = o.getJSONArray("steps")
            val steps = List(a.length()) { a.getJSONObject(it).let { x -> Step(x.getString("cue"), x.getInt("seconds")) } }
            Open(o.getString("slug"), o.getString("title"), steps, o.getInt("step").coerceIn(1, steps.size), o.getLong("moved"),
                o.getBoolean("told"), o.optInt("timer_at"))
        }.getOrNull()
    }
}
