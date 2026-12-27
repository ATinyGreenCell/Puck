package net.puck.watch

import fakes.FakeContext
import fakes.World
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import net.puck.watch.PuckClient.Phase
import okhttp3.WebSocket
import org.junit.Assert.assertEquals
import org.junit.Test
import java.nio.file.Files

/** A tap that lands while the last conversation's delayed clean-up runs (300 ms after the server's close, or after quiet). */
class RaceTest {
    private fun socketOf(p: PuckClient): WebSocket? { val f = PuckClient::class.java.getDeclaredField("socket"); f.isAccessible = true; return f.get(p) as WebSocket? }
    @Test fun sweep() {
        System.setProperty("codecStopMs", "20")   // what stopping a real codec may take
        val server = ClientTest.Server(PORT); val c = FakeContext(Files.createTempDirectory("puck").toFile()); val puck = here(c)
        val bad = ArrayList<String>(); var n = 0
        fun talk() { puck.tap(); val end = System.nanoTime() + 3_000_000_000; while (!(puck.phase.value == Phase.Listening && World.mics.isNotEmpty()) && System.nanoTime() < end) Thread.sleep(1) }
        for (how in listOf("server closes", "quiet")) for (rep in 1..2) for (ms in 300..321 step 3) {
            World.log.clear(); World.t0 = System.nanoTime(); World.wifiDelayMs = 60
            talk(); Thread.sleep(80)
            if (how == "quiet") puck.hush("left") else { server.ws!!.send("""{"type":"tts","state":"start"}"""); server.ws!!.send("""{"type":"tts","state":"sentence_start","text":"a"}"""); server.voice(3); server.ws!!.send("""{"type":"tts","state":"stop"}"""); Thread.sleep(600); server.ws!!.close(1000, "") ; val e = System.nanoTime() + 1_000_000_000; while (socketOf(puck) != null && System.nanoTime() < e) Thread.onSpinWait() }
            val until = System.nanoTime() + ms * 1_000_000L; while (System.nanoTime() < until) Thread.onSpinWait()
            puck.tap(); Thread.sleep(600); n++
            val p = puck.phase.value; val s = socketOf(puck)
            val what = ArrayList<String>()
            if (World.mics.isNotEmpty() && p != Phase.Listening) what += "microphone ON, screen says $p"
            if (s != null && World.wifiHeld == 0) what += "talking over a Wi-Fi that was let go"
            if (p != Phase.Listening) what += "phase $p"
            if (what.isNotEmpty()) { bad += "$how, tap $ms ms later: $what"; println("RACE $how +$ms: $what\n" + World.log.takeLast(14).joinToString("\n")) }
            puck.hush("next"); Thread.sleep(380)
        }
        puck.close(); server.http.shutdown(); println("RACES: ${bad.size} of $n"); bad.forEach(::println)
        org.junit.Assert.assertEquals(emptyList<String>(), bad)
    }

    /** The same moment, hit exactly. The clean-up has seen that nothing new has begun, and puts the screen to rest: that clears what is on it
     *  first, and right there a tap comes in, on a thread of its own as the screen's is. */
    private fun aTapInTheMiddle(ofWhat: (PuckClient) -> Unit) {
        World.reset()
        val server = ClientTest.Server(PORT); val puck = here(FakeContext(Files.createTempDirectory("puck").toFile()))
        fun waitFor(what: String, ok: () -> Boolean) {
            val end = System.nanoTime() + 5_000_000_000
            while (!ok()) { if (System.nanoTime() > end) throw AssertionError("never: $what (phase ${puck.phase.value}, microphones ${World.mics.size})"); Thread.sleep(2) }
        }
        try {
            puck.tap(); waitFor("listening") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }
            @Suppress("UNCHECKED_CAST")
            val said = PuckClient::class.java.getDeclaredField("_said").apply { isAccessible = true }.get(puck) as MutableStateFlow<String>
            said.value = "a word"
            val tap = Thread { puck.tap() }
            var before: Phase? = null
            CoroutineScope(Dispatchers.Unconfined).launch {   // (on whatever thread clears the word, right there)
                said.first { it.isEmpty() }   // the quiet itself
                said.value = "a word that was still on its way"
                said.first { it.isEmpty() }   // and what puts it to rest once more
                before = puck.phase.value; tap.start(); tap.join(150)
            }
            puck.hush("left"); ofWhat(puck)
            waitFor("the clean-up") { before != null }
            assertEquals("the tap came as it was put to rest", Phase.Idle, before)
            waitFor("the microphone on, and the screen says so") { puck.phase.value == Phase.Listening && World.mics.isNotEmpty() }
            Thread.sleep(400)   // (and it stays so: the next clean-up has nothing to do with it)
            assertEquals(Phase.Listening, puck.phase.value); assertEquals(1, World.mics.size); assertEquals("the Wi-Fi it talks over is still held", 1, World.wifiHeld)
        } finally { puck.close(); Thread.sleep(50); server.http.shutdown(); World.reset() }
    }

    @Test fun `a tap in the middle of the clean-up a moment after a quiet`() = aTapInTheMiddle { }
    @Test fun `a tap in the middle of a quiet that comes from elsewhere, as for an update`() = aTapInTheMiddle { it.hush("an update") }
}
