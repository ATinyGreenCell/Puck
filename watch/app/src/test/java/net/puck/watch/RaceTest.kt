package net.puck.watch

import fakes.FakeContext
import fakes.World
import net.puck.watch.PuckClient.Phase
import okhttp3.WebSocket
import org.junit.Test
import java.nio.file.Files

/** A tap that lands while the last conversation's delayed clean-up runs (300 ms after the server's close, or after quiet). */
class RaceTest {
    private fun socketOf(p: PuckClient): WebSocket? { val f = PuckClient::class.java.getDeclaredField("socket"); f.isAccessible = true; return f.get(p) as WebSocket? }
    @Test fun sweep() {
        System.setProperty("codecStopMs", "20")   // what stopping a real codec may take
        val server = ClientTest.Server(18999); val c = FakeContext(Files.createTempDirectory("puck").toFile()); val puck = here(c)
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
}
