package net.puck.watch

import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import fakes.FakeContext
import fakes.World
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.nio.file.Files
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import kotlin.concurrent.thread
import kotlin.coroutines.CoroutineContext
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

/** The watch as a bench instrument (Gauges.kt), and one asked for while another is up. What the audit of 2026-12-22 found:
 *  the tests of faults failed before their fix; those under "as it was" hold the fixes back. */
class GaugesTest {
    /** A watch on a plate going round at 120 rpm, in a room of 500 lux. It is felt a thousand times a second, so that working
     *  out the speed takes long enough to do something in the middle of it. */
    private class Bench : SensorManager() {
        private val feeding = ConcurrentHashMap<SensorEventListener, Thread>()
        private val light = Sensor()
        override fun getDefaultSensor(t: Int) = if (t == Sensor.TYPE_LIGHT) light else Sensor()
        override fun registerListener(l: SensorEventListener, s: Sensor, us: Int, h: android.os.Handler?): Boolean {
            feeding[l] = thread(isDaemon = true) {
                var ms = 0L
                fun one() { val a = 2 * PI * 120 / 60 * ms / 1e3; l.onSensorChanged(SensorEvent(++ms * 1_000_000, (10 * cos(a)).toFloat(), (10 * sin(a)).toFloat(), 9.8f)) }
                if (s === light) { Thread.sleep(400); if (feeding.containsKey(l)) l.onSensorChanged(SensorEvent(1, 500f, 0f, 0f)) }
                else { repeat(10_000) { one() }; while (feeding.containsKey(l)) { one(); Thread.sleep(1) } }   // (as if on for ten seconds already)
            }
            return true
        }
        override fun unregisterListener(l: SensorEventListener) { feeding.remove(l); Thread.sleep(2) }   // (another process is asked)
    }
    /** What to do as the instrument's next piece of work begins, once. */
    private val began = AtomicReference<(() -> Unit)?>(null)
    private val scope = CoroutineScope(object : CoroutineDispatcher() {
        private val pool = Executors.newCachedThreadPool { Thread(it).apply { isDaemon = true } }
        override fun dispatch(context: CoroutineContext, block: Runnable) = pool.execute { began.getAndSet(null)?.invoke(); block.run() }
    })
    private lateinit var gauges: Gauges

    @Before fun up() {
        World.reset(); World.services[SensorManager::class.java] = Bench()
        gauges = Gauges(FakeContext(Files.createTempDirectory("puck").toFile()), scope)
    }
    @After fun down() { gauges.close(); scope.cancel() }
    private fun waitFor(what: String, ok: (Gauges.Gauge?) -> Boolean) {
        val end = System.nanoTime() + 8_000_000_000
        while (!ok(gauges.gauge.value)) { if (System.nanoTime() > end) throw AssertionError("never: $what (${gauges.gauge.value})"); Thread.sleep(2) }
    }
    private fun light() = runBlocking { gauges.call("self.instrument.open", JSONObject().put("kind", "light"))!! }
    /** The shaker's speed is on the screen; as it begins to work it out again, [then]. */
    private fun <T> whileTheShakerWorks(then: () -> T): CompletableFuture<T> {
        gauges.open(Gauges.Kind.Shaker)
        waitFor("the shaker's speed") { it?.value == 120 }
        return CompletableFuture<T>().also { done -> began.set { thread { Thread.sleep(5); done.complete(then()) } } }
    }

    // It was cancelled, but not waited for, and ended by putting its own speed up and then taking all of it off the screen.
    @Test fun `another instrument asked for while one works out its speed - it stays on the screen`() {
        whileTheShakerWorks { gauges.open(Gauges.Kind.Stir) }.get(5, TimeUnit.SECONDS)
        val end = System.nanoTime() + 600_000_000
        while (System.nanoTime() < end) { assertEquals(Gauges.Kind.Stir, gauges.gauge.value?.kind); Thread.sleep(2) }
        waitFor("the stir plate's speed") { it?.kind == Gauges.Kind.Stir && it.value == 120 }
    }

    // "How bright is it in here?" is said out loud from this answer (session.py, say_light).
    @Test fun `asked for the light while the shaker works out its speed - never that speed`() {
        assertEquals(500, whileTheShakerWorks { light() }.get(5, TimeUnit.SECONDS).optInt("lux"))
        assertEquals(Gauges.Gauge(Gauges.Kind.Light, 500, steady = true), gauges.gauge.value)
    }

    // ---- as it was ----

    @Test fun `put away, it is gone, and nothing brings it back`() {
        whileTheShakerWorks { gauges.close() }.get(5, TimeUnit.SECONDS).let { assertTrue("nothing was up", it) }
        Thread.sleep(700)
        assertEquals(null, gauges.gauge.value)
        assertFalse(gauges.close())
    }
}
