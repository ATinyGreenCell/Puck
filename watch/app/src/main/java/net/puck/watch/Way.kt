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
 */
class ServerCheck(private val lanUrl: String, private val awayUrl: String, private val who: Who, private val version: String) {

    /** This watch, as the server knows it; kept across restarts. */
    interface Who {
        val deviceId: String
        val clientId: String
        val key: String        // 64 hex digits
        var paired: Boolean    // the server has the key
    }

    class Voice(val url: String, val token: String)
    class NotPaired : IOException("not paired with the server")

    /** The code to approve with tools/puck-net pair; "" when there is nothing to approve. */
    val code = MutableStateFlow("")

    init { require(awayUrl.startsWith("https://")) { "the key goes over https only" } }

    suspend fun home(http: OkHttpClient): Voice {
        val nonce = randomHex(16)
        val answer = ask(http, request(lanUrl).header("X-Puck-Nonce", nonce), 6_000)
        if (answer.status != 200) throw IOException("config check ${answer.status}")
        if (signed(nonce, answer)) paired()
        else if (who.paired) throw IOException("an answer on this network that isn't from our server")
        return voice(answer, "ws://")
    }

    suspend fun away(http: OkHttpClient): Voice {
        val answer = ask(http, request(awayUrl).header("X-Puck-Key", who.key), 10_000)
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
        paired()
        return voice(answer, "wss://")
    }

    private fun paired() {
        if (!who.paired) who.paired = true
        code.value = ""
    }

    private fun request(base: String): Request.Builder = Request.Builder()
        .url("$base/xiaozhi/ota/")
        .header("Device-Id", who.deviceId)
        .header("Client-Id", who.clientId)
        .post(JSONObject()
            .put("application", JSONObject().put("version", version).put("name", "puck-watch"))
            .put("board", JSONObject().put("type", "puck-watch").put("name", "puck-watch"))
            .toString().toRequestBody("application/json".toMediaType()))

    private fun voice(answer: Answer, scheme: String): Voice {
        val ws = JSONObject(String(answer.body)).getJSONObject("websocket")
        val url = ws.getString("url")
        if (!url.startsWith(scheme)) throw IOException("a voice channel of the wrong kind")
        return Voice(url, ws.getString("token"))
    }

    private fun signed(nonce: String, answer: Answer): Boolean {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(who.key.chunked(2).map { it.toInt(16).toByte() }.toByteArray(), "HmacSHA256"))
        mac.update("nonce:$nonce\n".toByteArray())
        return MessageDigest.isEqual(hex(mac.doFinal(answer.body)).toByteArray(), answer.signature.toByteArray())
    }

    private class Answer(val status: Int, val signature: String, val body: ByteArray)

    /** One question, and its whole answer. A limit on all of it: the client has no read timeout (a
     *  conversation can be quiet), and a name lookup doesn't listen to the client's own limits. */
    private suspend fun ask(http: OkHttpClient, request: Request.Builder, limitMs: Long): Answer = withTimeout(limitMs) {
        suspendCancellableCoroutine { cont ->
            val call = http.newCall(request.build())
            cont.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) = cont.resumeWithException(e)
                override fun onResponse(call: Call, response: Response) {
                    val answer = runCatching {
                        response.use {
                            val source = it.body!!.source()
                            if (source.request(MAX_ANSWER + 1L)) throw IOException("too long an answer")
                            Answer(it.code, it.header("X-Puck-Sig").orEmpty(), source.buffer.readByteArray())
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

        private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }
        fun randomHex(bytes: Int): String = hex(ByteArray(bytes).also { SecureRandom().nextBytes(it) })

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
