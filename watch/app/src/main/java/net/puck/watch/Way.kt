package net.puck.watch

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.selects.onTimeout
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeout
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONObject
import java.io.IOException
import java.net.InetAddress
import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/**
 * The way to Puck's server, at home or not, as the puck does it (firmware: puck_net.cc).
 *
 * At home: the LAN, in plain HTTP. Anywhere else: https through Tailscale Funnel, which ends on
 * the server itself, with this watch's own random key. The server answers that key only once it is
 * paired: the watch shows a code, and tools/puck-net pair approves it. From then on an answer on a
 * LAN counts only if it is signed with the same key, for the number sent with the question: whoever
 * has 192.168.1.10 on some other network can't pass for the server and be handed the microphone and
 * the heart-rate log. The key itself only ever goes over https.
 *
 * Either answer names where the voice goes; it must be the host that answered (or, at home, the address that
 * answered for a name), and nowhere else.
 */
class ServerCheck(private val lanUrl: () -> String, private val awayUrl: () -> String, private val who: Who, private val version: String,
                  /** What the app says of itself in every check (Updater.application). */
                  private val application: () -> JSONObject = { JSONObject().put("version", version).put("name", "puck-watch") }) {
    /** Away as built, checked at once: an address that isn't https is never taken. */
    constructor(lanUrl: () -> String, awayUrl: String, who: Who, version: String) : this(lanUrl, { awayUrl }, who, version) {
        require(httpsOrNone(awayUrl)) { "the key goes over https only" }
    }
    /** Both fixed when it was built, as before: tests, and anyone who prefers it. */
    constructor(lanUrl: String, awayUrl: String, who: Who, version: String) : this({ lanUrl }, awayUrl, who, version)

    /** This watch, as the server knows it; kept across restarts. */
    interface Who {
        val deviceId: String
        val clientId: String
        val key: String        // 64 hex digits
        var paired: Boolean    // the server has the key
    }

    /** Where the voice goes, and with what. [pin]: at home, when [url] names its host by name, the address that answered
     *  for it: the voice goes there and nowhere else (PuckClient.openSocket), not wherever the name leads by then. [ours]:
     *  the answer was signed with this watch's key, or came over https; only such a one can name an update ([app]). */
    class Voice(val url: String, val token: String, val pin: String? = null,
                val alerts: List<Note> = emptyList(), val alertsEvery: Int = -1, val alertsStill: List<Int>? = null,
                val ours: Boolean = false, val app: Offer? = null)
    /** Something Puck has to say unasked (a printer that needs you: the server's machines/alerts.py). [atS]: when the
     *  server made it (seconds since 1970; 0: not said). [kept]: by a server that keeps it for as long as it is so, and says
     *  so ("alerts_still"). [reminder]: one they asked for ("remind me on Friday to ..."), not a printer. */
    class Note(val id: Int, val text: String, val atS: Long = 0, val kept: Boolean = false, val reminder: Boolean = false)
    class NotPaired : IOException("not paired with the server")

    /** The code to approve with tools/puck-net pair; "" when there is nothing to approve. */
    val code = MutableStateFlow("")

    // No way from away at all ("": an app built without one, as one from GitHub is) is allowed; an address that isn't
    // https never is: the key goes over https only.
    class NoAway : IOException("no way to Puck from away is set up")
    /** An answer at home that isn't signed with this watch's key, where only a signed one counts. */
    class NotOurs : IOException("an answer on this network that isn't from our server")
    /** An unsigned answer from an address that isn't on the watch's own Wi-Fi: a name can lead anywhere. */
    class NotHere(from: String?) : IOException("an unsigned answer from $from, which isn't on this Wi-Fi")

    /**
     * Puck at home, at [lan] ("http://192.168.1.42:8000"; the address set up, unless told another). [signedOnly]: an
     * address found on the network, not the one set up: only an answer signed with this watch's key counts there, ever.
     * [here]: whether an address is on the watch's own Wi-Fi. An unsigned answer, which only an unpaired watch takes on
     * trust, counts only from there, whatever the address set up was: a name can lead off it as easily as an address.
     *
     * Paired, the watch also proves it holds its key (X-Puck-Proof, [proof]): the server gives a paired watch's own token
     * off home only with it. Unpaired, its key isn't on the server, and nothing is sent.
     *
     * Nor is that token sent to it any more: it says that it can work it out itself ([sealedToken]) by beginning its nonce
     * with [SEALED]. On a strange Wi-Fi with home's range the proof goes to whatever has Puck's address there, and one that
     * passed it on to the real Puck was sent the watch's token (2026-12-22). The proof is made over the nonce, so nobody on the
     * way can take that wish out; and an older server takes it for a number like any other, and sends a token as ever.
     */
    suspend fun home(http: OkHttpClient, lan: String = lanUrl(), signedOnly: Boolean = false, ahead: Boolean = false, here: (String) -> Boolean): Voice {
        // Read once, for all of this question: whether the nonce asks for that, the proof goes along, and a salt is taken. A
        // signed answer, this one's or another's meanwhile, turns it on; and the wish without the proof is refused (403), as
        // one that somebody on the way took out.
        val proves = who.paired
        val nonce = if (proves) SEALED + random(10) else random(16)
        if (lan.removePrefix("http://").isEmpty()) throw IOException("no address for Puck at home")
        val asking = request(lan, ahead = ahead).header("X-Puck-Nonce", nonce)
        if (proves) asking.header("X-Puck-Proof", proof(nonce))
        val answer = ask(http, asking, 6_000)
        if (answer.status != 200) throw IOException("config check ${answer.status}")
        val ours = signed(nonce, answer)
        if (ours) paired()
        else if (who.paired || signedOnly) throw NotOurs()
        else if (answer.peer == null || !here(answer.peer)) throw NotHere(answer.peer)
        return voice(answer, "ws://", lan, answer.peer, ours, saltFor = nonce.takeIf { ours && proves })
    }
    internal var random: (Int) -> String = { randomHex(it) }   // (a test's own numbers)

    /** [alerts]: the background check (PuckService), which asks for what Puck has to say unasked, and when to ask
     *  again. A conversation's own check never does: it would use them up unsaid. [had]: the ones this watch has had already
     *  (PrinterAlert.had); the server gives one until it is named there. [update]: asked for the app's own update alone.
     *  [ahead]: for a tap that may come ([Ready]): a conversation's own check, only earlier. */
    suspend fun away(http: OkHttpClient, alerts: Boolean = false, had: List<Int> = emptyList(), update: Boolean = false, ahead: Boolean = false): Voice {
        val awayUrl = awayUrl()
        if (awayUrl.isEmpty()) throw NoAway()
        if (!httpsOrNone(awayUrl)) throw IOException("the key goes over https only")
        // A conversation's own check goes over HTTP/1.1, as its voice channel will: OkHttp then opens the channel on the same
        // connection. On one of its own it began with TCP and TLS all over again: two of the six round trips between a tap
        // and being heard, some 0.15 s each over the phone's link (2026-12-24).
        val over = if (alerts || update) http else http.newBuilder().protocols(listOf(okhttp3.Protocol.HTTP_1_1)).build()
        val answer = ask(over, request(awayUrl, had.takeIf { alerts }, update, ahead).header("X-Puck-Key", who.key), 10_000)
        if (answer.status == 403 || answer.status == 429) {
            // This key isn't paired, or isn't any more; but only in the server's own words. Any other
            // refusal on the way (Funnel's own, say) must not undo the pairing: unpaired, the watch
            // would believe an unsigned answer on a LAN again.
            val said = runCatching { JSONObject(String(answer.body)) }.getOrNull()
            if (said?.optString("error") in UNPAIRED) {
                who.paired = false
                code.value = said?.optString("pair_code").orEmpty().takeIf { CODE.matches(it) }.orEmpty()
                throw NotPaired()
            }
        }
        if (answer.status != 200) throw IOException("config check from away ${answer.status}")
        val voice = voice(answer, "wss://", awayUrl, null, ours = true)   // by name only: the certificate vouched for the name
        paired()
        return voice
    }

    private fun paired() {
        if (!who.paired) who.paired = true
        code.value = ""
    }

    /** Puck's no to what the red button asked, in its own words, and how things stand ([told]). */
    class Refused(val status: Int, val words: String, val told: JSONObject) : IOException("refused ($status): $words")

    /**
     * The red button (RedButton), at home: what is [asked] goes to [lan], with proof that this watch holds its key, and the
     * answer counts as every one at home does: signed with that key once the watch is paired, for this very question; and to
     * an unpaired watch only from its own Wi-Fi ([here]). "Frozen" is not a thing to take from anybody.
     *
     * A stop, or a look, goes out again by itself over a connection that turns out to be gone, as anything does that OkHttp
     * sends: the sooner the better, and Puck counts a press by its number. What lets a machine go on doesn't: once it has
     * begun to go out, that was it ([OnceOnly]). Another address of the same name is tried for either.
     */
    suspend fun redAtHome(http: OkHttpClient, lan: String, asked: JSONObject, limitMs: Long, here: (String) -> Boolean): JSONObject {
        val proves = who.paired
        val nonce = random(16)
        val body = asked.toString()
        val asking = red(lan, asked, body).header("X-Puck-Nonce", nonce)
        if (proves) asking.header("X-Puck-Proof", hex(keyed().doFinal("red:${who.deviceId}\n$body".toByteArray())))
        val answer = ask(http, asking, limitMs)
        if (!signed("red:$nonce", answer)) {
            if (proves) throw NotOurs()
            if (answer.peer == null || !here(answer.peer)) throw NotHere(answer.peer)
        }
        return told(answer)
    }

    /** ...and from away, with the key, which only ever goes over https. */
    suspend fun redFromAway(http: OkHttpClient, asked: JSONObject, limitMs: Long): JSONObject {
        val awayUrl = awayUrl()
        if (awayUrl.isEmpty()) throw NoAway()
        if (!httpsOrNone(awayUrl)) throw IOException("the key goes over https only")
        return told(ask(http, red(awayUrl, asked, asked.toString()).header("X-Puck-Key", who.key), limitMs))
    }

    private fun red(base: String, asked: JSONObject, text: String): Request.Builder {
        val body = text.toRequestBody("application/json".toMediaType())
        return Request.Builder().url("$base/puck/freeze").header("Device-Id", who.deviceId)
            .post(if (asked.optString("do") in setOf("freeze", "look")) body else OnceOnly(body))
    }

    /** Sent once: OkHttp doesn't begin again with it, whatever becomes of the connection. */
    private class OnceOnly(private val body: okhttp3.RequestBody) : okhttp3.RequestBody() {
        override fun contentType() = body.contentType()
        override fun contentLength() = body.contentLength()
        override fun writeTo(sink: okio.BufferedSink) = body.writeTo(sink)
        override fun isOneShot() = true
    }

    private fun told(answer: Answer): JSONObject {
        val said = runCatching { JSONObject(String(answer.body)) }.getOrNull()
        if (answer.status == 200 && said != null) return said
        val why = said?.optString("error").orEmpty()
        if (said == null || why.isEmpty()) throw IOException("the red button: ${answer.status}")
        throw Refused(answer.status, why.take(200), said)
    }

    private fun request(base: String, alertsHad: List<Int>? = null, update: Boolean = false, ahead: Boolean = false): Request.Builder = Request.Builder()
        .url("$base/xiaozhi/ota/")
        .header("Device-Id", who.deviceId)
        .header("Client-Id", who.clientId)
        .post(JSONObject()
            // (What an app says once, after its update, is for a check that hears the answer: Updater.took.)
            .put("application", application().apply { if (ahead) optJSONObject("updates")?.remove("from") })
            .put("board", JSONObject().put("type", "puck-watch").put("name", "puck-watch"))
            .apply { alertsHad?.let { put("alerts", true).put("alerts_had", org.json.JSONArray(it)) }; if (update) put("update", true); if (ahead) put("ahead", true) }
            .toString().toRequestBody("application/json".toMediaType()))

    /** The voice channel an answer names: of [scheme], and on the host that was asked ([asked]), or at home on the address
     *  that answered ([peer]: a name was asked, and the server names itself by its address). Anywhere else, nothing goes:
     *  plain connections may go to any address now (network_security_config), so this is where they are held to Puck.
     *  [saltFor]: the nonce for which a salt counts, in place of a token (home); null: none does. */
    private fun voice(answer: Answer, scheme: String, asked: String, peer: String?, ours: Boolean, saltFor: String? = null): Voice {
        val json = try { JSONObject(String(answer.body)) } catch (e: org.json.JSONException) {
            throw IOException("an answer that isn't Puck's: $e")
        }
        val (url, token) = try {
            json.getJSONObject("websocket").let {
                it.getString("url") to if (it.has("salt")) sealedToken(saltFor, it.getString("salt")) else it.getString("token")
            }
        } catch (e: org.json.JSONException) {
            throw IOException("an answer that isn't Puck's: $e")
        }
        val still = json.optJSONArray("alerts_still")?.let { a -> List(a.length()) { a.optInt(it) } }
        val given = json.optJSONArray("alerts")
        val notes = (0 until (given?.length() ?: 0)).mapNotNull { i ->
            val o = given?.optJSONObject(i) ?: return@mapNotNull null
            val id = o.optInt("id", -1)
            val text = o.optString("text").trim().take(400)
            if (id > 0 && text.isNotEmpty()) Note(id, text, o.optLong("at", 0), kept = still != null, reminder = o.optString("kind") == "reminder") else null
        }.take(5)
        val every = json.optInt("alerts_every", -1)
        if (!url.startsWith(scheme)) throw IOException("a voice channel of the wrong kind")
        val host = ("http" + url.removePrefix("ws")).toHttpUrlOrNull()?.host
        val askedHost = asked.toHttpUrlOrNull()?.host
        if (host == null || host != askedHost && host != peer) throw IOException("a voice channel somewhere else ($host)")
        // Named by name, as asked: held to the address that just answered for that name (at home; away, TLS holds it).
        val byName = !host.all { it.isDigit() || it == '.' } && ':' !in host
        val app = if (ours) Offer.read(json.optJSONObject("app"), "http" + scheme.removePrefix("ws")) { it == askedHost || it == peer } else null
        return Voice(url, token, pin = if (byName && peer != null) peer else null, alerts = notes, alertsEvery = every, alertsStill = still, ours = ours, app = app)
    }

    private fun keyed(): Mac = Mac.getInstance("HmacSHA256").apply {
        init(SecretKeySpec(who.key.chunked(2).map { it.toInt(16).toByte() }.toByteArray(), "HmacSHA256"))
    }

    private fun signed(nonce: String, answer: Answer): Boolean {
        val mac = keyed()
        mac.update("nonce:$nonce\n".toByteArray())
        return MessageDigest.isEqual(hex(mac.doFinal(answer.body)).toByteArray(), answer.signature.toByteArray())
    }

    /** That this watch holds its key, for [nonce] and its own Device-Id exactly as sent: HMAC-SHA256 with the key's 32 bytes
     *  of "proof:" + nonce + "\n" + Device-Id, in lowercase hex. */
    private fun proof(nonce: String): String = hex(keyed().doFinal("proof:$nonce\n${who.deviceId}".toByteArray()))

    /** The voice token that the server didn't send, only the [salt] for it: HMAC-SHA256 with the key's 32 bytes of "voice:" +
     *  nonce + "\n" + Device-Id + "\n" + salt, in lowercase hex. The server works out the same (away.py, sealed_token). */
    private fun sealedToken(nonce: String?, salt: String): String {
        if (nonce == null || !SALT.matches(salt)) throw IOException("an answer that isn't Puck's: a salt nobody asked for, or none")
        return hex(keyed().doFinal("voice:$nonce\n${who.deviceId}\n$salt".toByteArray()))
    }

    /** A yes or no to a fix of Puck's code, signed with this watch's key: HMAC-SHA256 of "fix:" + nonce + "\n" +
     *  Device-Id + "\n" + id + "\n" + decision, in lowercase hex, with the nonce the server sent with its list. The
     *  server takes a fix's decision only signed so (session._fix_proof_ok): a Device-Id alone isn't enough. */
    fun fixProof(nonce: String, id: String, decision: String): String =
        hex(keyed().doFinal("fix:$nonce\n${who.deviceId}\n$id\n$decision".toByteArray()))

    /** [peer]: the address the answer came from (at home, where a name may have been asked). */
    private class Answer(val status: Int, val signature: String, val body: ByteArray, val peer: String?)

    /** One question, and its whole answer. A limit on all of it: the client has no read timeout (a
     *  conversation can be quiet), and a name lookup doesn't listen to the client's own limits.
     *
     *  Never pinged: the client pings every 8 s for the voice channel's sake, and an HTTP/2 connection made for a
     *  question was pinged as well for as long as it was kept, 5 minutes after each: with the printer alerts' check
     *  asking every 20 s to 5 minutes, the watch's radio was never left alone (review, 2026-12-21). */
    private suspend fun ask(http: OkHttpClient, request: Request.Builder, limitMs: Long): Answer = withTimeout(limitMs) {
        suspendCancellableCoroutine { cont ->
            var peer: String? = null
            val call = http.newBuilder().pingInterval(0, java.util.concurrent.TimeUnit.MILLISECONDS).addNetworkInterceptor { chain ->
                peer = chain.connection()?.route()?.socketAddress?.address?.hostAddress
                chain.proceed(chain.request())
            }.build().newCall(request.build())
            cont.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) = cont.resumeWithException(e)
                override fun onResponse(call: Call, response: Response) {
                    val answer = runCatching {
                        response.use {
                            val source = it.body!!.source()
                            if (source.request(MAX_ANSWER + 1L)) throw IOException("too long an answer")
                            Answer(it.code, it.header("X-Puck-Sig").orEmpty(), source.buffer.readByteArray(), peer)
                        }
                    }
                    answer.fold({ cont.resume(it) }, { cont.resumeWithException(it) })
                }
            })
        }
    }

    companion object {
        private val CODE = Regex("[0-9A-F]{6}")
        private val UNPAIRED = setOf("not paired", "pairing busy")   // server: app.py, _away_refusal
        private const val MAX_ANSWER = 32 * 1024
        private const val SEALED = "5ea1ed5ea1ed"   // server: away.py, SEALED_NONCE
        private val SALT = Regex("[0-9a-f]{32}")

        private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }
        fun randomHex(bytes: Int): String = hex(ByteArray(bytes).also { SecureRandom().nextBytes(it) })
        fun httpsOrNone(url: String) = url.isEmpty() || url.startsWith("https://")

        /** Could `server` ("192.168.1.10:8000") be on this network, going by the watch's own
         *  addresses there? Asked before knocking: elsewhere, Puck doesn't introduce itself to
         *  strangers, and doesn't wait for an answer that can't come. Needs no location permission,
         *  as the network's name would. */
        fun onSameNetwork(server: String, addresses: List<Pair<InetAddress, Int>>): Boolean {
            val parts = server.substringBefore(':').split('.').map { it.toIntOrNull() ?: return true }
            if (parts.size != 4) return true   // a name: no telling
            return addresses.any { (address, prefix) ->
                val own = address.address
                own.size == 4 && (0 until prefix.coerceIn(0, 32)).all { bit ->
                    val mask = 0x80 shr (bit % 8)
                    (own[bit / 8].toInt() and mask) == (parts[bit / 8] and mask)
                }
            }
        }
    }
}

/** Which way to Puck is tried first, and how long it has to itself before the other is tried beside it. Whichever answers
 *  first has the conversation.
 *
 *  Wear OS keeps Wi-Fi asleep while the phone is near, and waking it takes seconds, at home more than five at times. It was
 *  waited for all the same: 3 s, and 5 s at home. So a conversation after a while without one began with six or seven
 *  seconds of galaxy, and a whole question could be over before the watch was through. The phone's link is up all along,
 *  and a second is enough to be through over it. So Wi-Fi that is up goes first; and while it sleeps the phone's link does, and Wi-Fi is only woken when that
 *  isn't there or takes long.
 *
 *  An unpaired watch is answered at home alone (from away it only gets the code to pair it by): Wi-Fi, asleep or not. */
object Prefer {
    const val FIRST_MS = 1000L      // the first way's head start
    const val UNPAIRED_MS = 3000L   // ...Wi-Fi's, on an unpaired watch

    data class Order(val wifiFirst: Boolean, val headStartMs: Long)

    fun order(wifiUp: Boolean, paired: Boolean) = when {
        !paired -> Order(true, UNPAIRED_MS)
        else -> Order(wifiUp, FIRST_MS)
    }
}

/** Where the time went between a tap and its conversation, which the hello tells the server: "many seconds" of galaxy were
 *  asked about on 2026-12-24, and nothing anywhere said what they were spent on. How long and over which way, nothing
 *  else. [appMs]: how long the app had been running, if the tap started it. */
class Start(private val appMs: Long? = null, private val now: () -> Long = { android.os.SystemClock.elapsedRealtime() }) {
    private val tap = now()
    @Volatile private var wifiUp = false
    @Volatile private var over = ""
    @Volatile private var foundMs = 0L
    @Volatile private var readyMs = -1L
    @Volatile private var notTaken = ""
    @Volatile private var times = -1

    fun wifi(up: Boolean) { wifiUp = up }
    fun found(wifi: Boolean) { over = if (wifi) "wifi" else "phone"; foundMs = now() - tap; readyMs = -1 }
    /** The way had been got ready before the tap ([Ready]): begun at [since]. */
    fun ready(wifi: Boolean, since: Long) { found(wifi); readyMs = (tap - since).coerceAtLeast(0) }
    /** So many were begun since the last tap, whether this one took one or not. */
    fun made(times: Int) { this.times = times }
    /** Why this one didn't, in a word that the server has a sentence for (bodies.py, NOT_TAKEN). The first one said counts. */
    fun notTaken(why: String) { if (notTaken.isEmpty()) notTaken = why }

    fun json(): JSONObject = JSONObject().put("over", over).put("wifi_up", wifiUp).put("found_ms", foundMs)
        .put("open_ms", now() - tap).apply { appMs?.let { put("app_ms", it) }; if (times >= 0) put("ready_times", times)
            if (readyMs >= 0) put("ready_ms", readyMs) else if (notTaken.isNotEmpty()) put("ready_not", notTaken) }

    companion object {
        /** Of an app that began within this of the tap: begun by it. */
        const val BY_THE_TAP_MS = 10_000L
        fun ofTap() = Start((android.os.SystemClock.elapsedRealtime() - android.os.Process.getStartElapsedRealtime()).takeIf { it in 0 until BY_THE_TAP_MS })
    }
}

/** The first of several ways to work out. Each starts when the one before it has failed, or has had
 *  its head start without an answer; the first success ends the others. If all fail, they are
 *  thrown together (failures()). */
@OptIn(ExperimentalCoroutinesApi::class)
suspend fun <T> firstOf(headStartMs: Long, vararg ways: suspend () -> T): T = coroutineScope {
    val results = Channel<Result<T>>(Channel.UNLIMITED)
    val jobs = mutableListOf<Job>()
    val failed = mutableListOf<Throwable>()
    var running = 0
    fun startNext() {
        val way = ways[jobs.size]
        running++
        jobs += launch {
            val result = try {
                Result.success(way())
            } catch (e: Throwable) {
                currentCoroutineContext().ensureActive()   // called off; a timeout inside is only a failure
                Result.failure(e)
            }
            results.send(result)
        }
    }
    startNext()
    while (true) {
        val result: Result<T>? = select {
            results.onReceive { it }
            if (jobs.size < ways.size) onTimeout(headStartMs) { null }
        }
        if (result == null) {
            startNext()
            continue
        }
        running--
        if (result.isSuccess) {
            jobs.forEach { it.cancel() }
            return@coroutineScope result.getOrThrow()
        }
        // A timeout is a CancellationException: thrown on as it is, it would look called off.
        failed += result.exceptionOrNull()!!.let { if (it is CancellationException) IOException("no answer in time") else it }
        if (jobs.size < ways.size) startNext()
        else if (running == 0) throw AllFailed(failed)
    }
    @Suppress("UNREACHABLE_CODE")
    throw IllegalStateException()
}

/** No way worked: why not, for each. (Not as suppressed exceptions: coroutines may hand on a copy of
 *  an exception, without those. One with a field of its own they leave alone.) */
class AllFailed(val reasons: List<Throwable>) : IOException(reasons.joinToString("; "), reasons.last())

fun Throwable.failures(): List<Throwable> = if (this is AllFailed) reasons.flatMap { it.failures() } else listOf(this)
