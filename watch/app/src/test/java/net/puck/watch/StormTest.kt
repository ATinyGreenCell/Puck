package net.puck.watch

import fakes.FakeContext
import fakes.World
import net.puck.watch.PuckClient.Phase
import okhttp3.WebSocket
import org.junit.Test
import java.nio.file.Files
import java.util.Random
import kotlin.concurrent.thread

/** Random taps, quiets and server behaviour; after each round everything must come to rest in a state that is what the screen says. */
class StormTest {
    private fun <T> PuckClient.field(n: String): T? { val f = PuckClient::class.java.getDeclaredField(n); f.isAccessible = true; @Suppress("UNCHECKED_CAST") return f.get(this) as T? }

    @Test fun storm() {
        val rounds = System.getProperty("rounds")?.toInt() ?: System.getenv("ROUNDS")?.toInt() ?: 40
        val r = Random(System.getenv("SEED")?.toLong() ?: 1L)
        val bad = ArrayList<String>()
        val server = ClientTest.Server(18999)
        val c = FakeContext(Files.createTempDirectory("puck").toFile())
        val puck = here(c)
        fun rest(round: Int, what: String) {
            val phase = puck.phase.value; val sock = puck.field<WebSocket>("socket")
            val problems = ArrayList<String>()
            if ((phase == Phase.Idle || phase == Phase.Error) && World.mics.isNotEmpty()) problems += "microphone ON while the screen says $phase"
            if (phase == Phase.Listening && World.mics.isEmpty()) problems += "screen says Listening, no microphone"
            if (sock == null && World.mics.isNotEmpty()) problems += "microphone ON with no connection"
            if (sock != null && World.wifiHeld == 0) problems += "connection open on a Wi-Fi that was let go"
            if (sock == null && puck.field<WebSocket>("leaving") == null && phase != Phase.Connecting && World.wifiHeld > 0) problems += "Wi-Fi held with no connection"
            if (sock == null && phase != Phase.Connecting && puck.note.value == PuckClient.Note.Open) problems += "writing to nobody"
            if (World.wifiHeld > 1 || World.mics.size > 1) problems += "held twice: wifi ${World.wifiHeld}, mics ${World.mics.size}"
            if (problems.isNotEmpty()) { bad += "round $round ($what): $problems"; println("PROBLEM round $round ($what): $problems\n" + World.log.takeLast(40).joinToString("\n")) }
        }
        for (round in 1..rounds) {
            World.log.clear(); World.t0 = System.nanoTime(); World.wifiDelayMs = r.nextInt(250).toLong()
            var last = ""
            repeat(3 + r.nextInt(6)) {
                when (val k = r.nextInt(14)) {
                    0, 1, 2, 3 -> { last = "tap"; puck.tap() }
                    4 -> { last = "quiet"; puck.hush("fuzz", finish = r.nextBoolean()) }
                    5 -> { last = "server hangs up"; server.ws?.close(1000, "") }
                    6 -> { last = "Wi-Fi lost"; val cm = c.getSystemService(android.net.ConnectivityManager::class.java); cm.javaClass.getMethod("lose").invoke(cm) }
                    7 -> { last = "answer"; server.ws?.let { it.send("""{"type":"tts","state":"start"}"""); it.send("""{"type":"stt","text":"q"}""") } }
                    8 -> { last = "speaks"; server.ws?.let { it.send("""{"type":"tts","state":"sentence_start","text":"a"}"""); runCatching { server.voice(5) } } }
                    9 -> { last = "done"; server.ws?.send("""{"type":"tts","state":"stop"}""") }
                    10, 11 -> { last = "your turn"; server.ws?.send("""{"type":"tts","state":"stop","listening":true}""") }
                    12 -> { last = "entry"; server.ws?.send("""{"type":"note","state":"${listOf("open", "open", "saved", "left")[r.nextInt(4)]}"}""") }
                    13 -> { last = "go on"; puck.goOn() }
                    else -> error(k)
                }
                Thread.sleep(if (r.nextInt(3) == 0) r.nextInt(8).toLong() else r.nextInt(420).toLong())
            }
            Thread.sleep(1100); rest(round, "after $last")
            puck.hush("end of round"); Thread.sleep(450)
            if (World.mics.isNotEmpty() || World.tracks.isNotEmpty() || World.wifiHeld > 0 || puck.phase.value != Phase.Idle) { bad += "round $round: not quiet after quiet: ${puck.phase.value} mics ${World.mics.size} tracks ${World.tracks.size} wifi ${World.wifiHeld}"; println("PROBLEM not quiet\n" + World.log.takeLast(30).joinToString("\n")) }
        }
        puck.close(); server.http.shutdown()
        println("FUZZ: $rounds rounds, ${bad.size} problems"); bad.forEach(::println)
        org.junit.Assert.assertEquals(emptyList<String>(), bad)
    }
}
