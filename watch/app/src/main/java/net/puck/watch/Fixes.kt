package net.puck.watch

import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONObject

/**
 * Fixes to Puck's own code, waiting for your yes or no on this screen (the server's fixes/: drafted at night by the
 * box's own model, and checked by all of Puck's tests). The server sends the ones waiting when the watch connects
 * ("fixes"), and only to this watch's own key. The list stays on the screen after the conversation ends, until a
 * server says otherwise: shown only while Puck was connected, "A fix is waiting" was gone 20 s after Puck said so out
 * loud, before anyone had looked (2026-12-21). A yes or no still goes at once over a live connection, signed with the
 * nonce that came over it, or not at all: never kept for later, where it would ship in the middle of the next question.
 * A fix leaves the screen when Puck says it is shipping or declined, and stays, with Puck's reason, when it refuses
 * ("fix").
 */
class Fixes {
    data class Fix(val id: String, val heard: String, val does: String, val changed: String, val checked: String)

    val waiting = MutableStateFlow<List<Fix>>(emptyList())
    /** The fix whose yes or no was just sent, until Puck answers. */
    val sending = MutableStateFlow<String?>(null)
    /** What Puck said to the last one: "Putting the fix in...", or why not; [answered] counts them, so the same
     *  words twice are shown twice. */
    val answer = MutableStateFlow("")
    val answered = MutableStateFlow(0)
    /** Puck has just said a fix is waiting on this screen ("open" in its list): the screen opens it once Puck is quiet,
     *  unless they start talking, quiet it, or the conversation goes first (lost). */
    val openWanted = MutableStateFlow(false)
    /** A fix Puck said it is putting in, until it says the fix is in: Puck restarts for it, and the watch looks back. */
    @Volatile var goingIn: String? = null
        private set
    private var sentAt = 0L
    /** What the server sent with its list, for the watch's signature on a yes or no: each good once. */
    private var nonce = ""

    /** The connection gone, or a new one opened: what waits stays shown, to be opened again, but nothing can be decided
     *  until a server sends its list again, with a nonce of its own. (A yes on its way over the connection that went:
     *  nobody knows what came of it, so the buttons come back.) */
    @Synchronized fun lost() {
        sending.value = null
        nonce = ""
        openWanted.value = false
    }

    /** A connection's hello: what waits is decided over it once its server sends its list, and a server that sends
     *  none (it doesn't take this watch's decisions: unpaired, or proof gone) leaves nothing waiting here ([unlisted]). */
    @Synchronized fun hello() {
        lost()
        listed = false
    }
    @Volatile private var listed = true
    fun unlisted(): Boolean = !listed

    /** The screen opened it, or won't. */
    fun dropOpen() { openWanted.value = false }

    /** Nothing waits. */
    @Synchronized fun reset() {
        waiting.value = emptyList()
        lost()
    }

    /** The look back for fix [id] going in is over: it came, or Puck didn't say. (Another one approved meanwhile has a
     *  look back of its own.) */
    @Synchronized fun noLongerGoingIn(id: String?) { if (goingIn == id) goingIn = null }

    /** Puck couldn't be reached to decide one: said on the screen, as its answers are. */
    @Synchronized fun unreachable(why: String) {
        answer.value = why
        answered.value += 1
    }

    @Synchronized fun shown(msg: JSONObject) {
        waiting.value = parse(msg)
        nonce = msg.optString("nonce").takeIf { it.length in 16..64 && it.all { c -> c.isLetterOrDigit() } }.orEmpty()
        listed = true
        openWanted.value = msg.optBoolean("open") && waiting.value.isNotEmpty()
    }

    /** Tapped: the message to send now, signed by [sign] (the watch's key: ServerCheck.fixProof), or null while the
     *  last one is unanswered, or with no list from this connection's server to answer. */
    @Synchronized fun decide(id: String, approve: Boolean, now: Long = System.currentTimeMillis(),
                             sign: (nonce: String, id: String, decision: String) -> String): JSONObject? {
        if (sending.value != null && now - sentAt in 0 until ANSWER_MS) return null
        if (waiting.value.none { it.id == id } || nonce.isEmpty()) return null
        val used = nonce
        nonce = ""   // (each once: the server sends its list again, with a new one, after every answer)
        sending.value = id
        sentAt = now
        answer.value = ""
        val m = message(id, approve)
        return m.put("nonce", used).put("proof", sign(used, id, m.getString("decision")))
    }

    /** Puck's answer to a yes or no. */
    @Synchronized fun heard(msg: JSONObject) {
        val id = msg.optString("id")
        val state = msg.optString("state")
        if (id == sending.value) sending.value = null
        if (state in setOf("shipping", "declined")) waiting.value = waiting.value.filter { it.id != id }
        if (state == "shipping") goingIn = id
        if (state == "in" && id == goingIn) goingIn = null
        answer.value = msg.optString("said").take(200)
        answered.value += 1
    }

    /** No answer in ANSWER_MS: the buttons come back, and the screen says so. */
    @Synchronized fun unanswered(now: Long = System.currentTimeMillis()) {
        if (sending.value != null && now - sentAt >= ANSWER_MS) {
            sending.value = null
            answer.value = "No answer from Puck. Try again."
            answered.value += 1
        }
    }

    /** Why a tap can't be sent now: "" when it can. */
    @Synchronized fun whyNot(now: Long = System.currentTimeMillis()): String = when {
        sending.value != null && now - sentAt in 0 until ANSWER_MS -> "Still waiting for Puck's answer."
        nonce.isEmpty() -> LIST_AGAIN
        else -> ""
    }

    companion object {
        const val ANSWER_MS = 10_000L
        const val LIST_AGAIN = "One moment: asking Puck for the list again."
        const val MOST = 5

        fun message(id: String, approve: Boolean): JSONObject =
            JSONObject().put("type", "fix").put("id", id).put("decision", if (approve) "approve" else "decline")

        fun parse(msg: JSONObject): List<Fix> {
            val a = msg.optJSONArray("fixes") ?: return emptyList()
            return (0 until minOf(a.length(), MOST)).mapNotNull { k ->
                a.optJSONObject(k)?.let { o ->
                    val id = o.optString("id")
                    if (id.isEmpty() || id.length > 40) null
                    else Fix(id, o.optString("heard").take(200), o.optString("does").take(160),
                        o.optString("changed").take(80), o.optString("checked").take(160))
                }
            }
        }
    }
}
