package net.puck.watch

import fakes.FakeContext
import fakes.World
import net.puck.watch.PuckClient.Phase
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.nio.file.Files
import javax.xml.parsers.DocumentBuilderFactory

/** A ready-made build told where its Puck is (Setup.kt), over adb. */
class SetupTest {
    private lateinit var c: FakeContext
    private var puck: PuckClient? = null
    private val prefs get() = c.getSharedPreferences("puck", 0)

    @Before fun up() { World.reset(); c = FakeContext(Files.createTempDirectory("puck").toFile()) }
    @After fun down() { puck?.close(); World.reset() }

    @Test fun `a home address is an IPv4 address or a host name, with Puck's port unless another is given`() {
        assertEquals("192.168.1.10:8000", Setup.homeAddress("192.168.1.10:8000"))
        assertEquals("192.168.1.10:8000", Setup.homeAddress(" 192.168.1.10 "))
        assertEquals("10.0.0.5:9000", Setup.homeAddress("10.0.0.5:9000"))
        assertEquals("172.16.0.1:8000", Setup.homeAddress("172.16.0.1"))
        assertEquals("puckbox.local:8000", Setup.homeAddress("PuckBox.local."))
        for (no in listOf("", "http://192.168.1.10:8000", "192.168.1.10/xiaozhi", "192.168.1.300", "1.2.3", "192.168.1.10:0",
                "192.168.1.10:70000", "[fe80::1]:8000", "puck box", "-puck.local", "puck..local", "a:b:c", "192.168.1.10:8000;rm"))
            assertNull("\"$no\" taken", Setup.homeAddress(no))
    }

    @Test fun `a home address that can't be a server on the watch's Wi-Fi is refused, however it is written`() {
        for (no in listOf("localhost", "LOCALHOST.", "localhost:8000", "puck.localhost", "127.0.0.1", "127.1.2.3:8000",
                "0.0.0.0", "0.1.2.3", "255.255.255.255", "224.0.0.251", "239.255.255.250", "240.0.0.1", "169.254.1.1",
                "0x7f000001", "0X7F000001:8000", "2130706433", "0177.0.0.1", "192.168.001.010", "0x7f.0.0.1", "0x"))
            assertNull("\"$no\" taken", Setup.homeAddress(no))
        assertEquals("169.255.0.1:8000", Setup.homeAddress("169.255.0.1"))
        assertEquals("223.255.255.254:8000", Setup.homeAddress("223.255.255.254"))
        assertEquals("a name that only starts with a number", "0xpuck.local:8000", Setup.homeAddress("0xpuck.local"))
    }

    @Test fun `an extra that isn't a string is an error, and never takes an address away`() {
        Setup.set(prefs, "192.168.1.10", "https://name.tailnet.ts.net", builtHome = "", builtAway = "")
        for (bad in listOf(mapOf<String, Any?>("home" to 5), mapOf("away" to null), mapOf("home" to "10.0.0.2", "away" to true))) {
            val said = Setup.fromExtras(prefs, bad, builtHome = "", builtAway = "")
            assertTrue(said, said.startsWith("not set up"))
        }
        assertEquals("192.168.1.10:8000", prefs.getString(Setup.HOME, null))
        assertEquals("https://name.tailnet.ts.net", prefs.getString(Setup.AWAY, null))
        assertTrue(Setup.fromExtras(prefs, mapOf("home" to "10.0.0.2"), builtHome = "", builtAway = "").startsWith("set up:"))
        assertEquals("10.0.0.2:8000", prefs.getString(Setup.HOME, null))
    }

    @Test fun `an away address is https to a host, and nothing else`() {
        assertEquals("https://name.tailnet.ts.net", Setup.awayAddress("https://name.tailnet.ts.net"))
        assertEquals("https://name.tailnet.ts.net", Setup.awayAddress("https://Name.Tailnet.ts.net/"))
        assertEquals("https://name.tailnet.ts.net:8443", Setup.awayAddress("https://name.tailnet.ts.net:8443"))
        for (no in listOf("http://name.tailnet.ts.net", "name.tailnet.ts.net", "https://name.tailnet.ts.net/xiaozhi/ota/",
                "https://user:pw@name.tailnet.ts.net", "https://name.tailnet.ts.net?x=1", "ftp://x", "https://"))
            assertNull("\"$no\" taken", Setup.awayAddress(no))
    }

    @Test fun `what is set wins, an empty one takes it away, and anything wrong changes nothing`() {
        val said = Setup.set(prefs, "192.168.1.10", "https://name.tailnet.ts.net", builtHome = "", builtAway = "")
        assertTrue(said, said.startsWith("set up:"))
        assertEquals("192.168.1.10:8000", prefs.getString(Setup.HOME, null))
        assertEquals("https://name.tailnet.ts.net", prefs.getString(Setup.AWAY, null))
        val no = Setup.set(prefs, "10.0.0.2", "http://plain.example", builtHome = "", builtAway = "")
        assertTrue(no, no.startsWith("not set up"))
        assertEquals("nothing of it", "192.168.1.10:8000", prefs.getString(Setup.HOME, null))
        Setup.set(prefs, null, "", builtHome = "", builtAway = "")
        assertEquals("home left as it was", "192.168.1.10:8000", prefs.getString(Setup.HOME, null))
        assertEquals("away taken away", "", prefs.getString(Setup.AWAY, null))
    }

    @Test fun `a new away address is another server - not paired any more, and nothing found kept`() {
        prefs.edit().putBoolean("paired", true).putString(PuckClient.FOUND_HOME, "192.168.1.77:8000").putString(PuckClient.FOUND_ID, "c0ffee123456").commit()
        Setup.set(prefs, null, "https://old.tailnet.ts.net", builtHome = "", builtAway = "https://old.tailnet.ts.net")
        assertTrue("the same server, still paired", prefs.getBoolean("paired", false))
        val said = Setup.set(prefs, null, "https://new.tailnet.ts.net", builtHome = "", builtAway = "https://old.tailnet.ts.net")
        assertFalse(said, prefs.getBoolean("paired", true))
        assertNull(prefs.getString(PuckClient.FOUND_HOME, null)); assertNull(prefs.getString(PuckClient.FOUND_ID, null))
    }

    @Test fun `only adb's shell, root and the system can send it - the sender needs INSTALL_PACKAGES, which pm grant can't give`() {
        val doc = DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }.newDocumentBuilder()
            .parse(File("src/main/AndroidManifest.xml"))
        val ns = "http://schemas.android.com/apk/res/android"
        val receivers = doc.getElementsByTagName("receiver")
        val setup = (0 until receivers.length).map { receivers.item(it) as org.w3c.dom.Element }
            .single { it.getAttributeNS(ns, "name") == ".Setup" }
        // Not DUMP: it has the development flag (0x32 in android-35's own manifest), and `pm grant` gives it to any app
        // that asks. INSTALL_PACKAGES is signature|privileged (0x12): no app can be granted it.
        assertEquals("android.permission.INSTALL_PACKAGES", setup.getAttributeNS(ns, "permission"))
        assertEquals("true", setup.getAttributeNS(ns, "exported"))
    }

    @Test fun `the watch goes to the address set up, over the one it was built with`() {
        val own = ClientTest.Server(19311)
        try {
            World.names["puck.lab"] = listOf("127.0.0.1")   // the name, on the stand-in Wi-Fi
            val said = Setup.set(prefs, "puck.lab:19311", null, builtHome = "127.0.0.1:1", builtAway = "")
            assertTrue(said, said.startsWith("set up:"))
            val p = PuckClient(c, home = "127.0.0.1:1", away = "").also { puck = it }
            p.tap()
            val end = System.currentTimeMillis() + 10_000
            while (own.sockets == 0 && System.currentTimeMillis() < end) Thread.sleep(5)
            assertEquals(1, own.sockets)
        } finally { own.http.shutdown() }
    }

    @Test fun `an app that would look for Puck elsewhere never takes this one's place`() {
        val built = "https://name.tailnet.ts.net"
        fun wrong(home: String, away: String, builtHome: String = "192.168.1.10:8000", builtAway: String = built) = Setup.astray(prefs, home, away, builtHome, builtAway)
        assertEquals("", wrong("192.168.1.10:8000", built))
        assertEquals("moved at home, and still there from away", "", wrong("192.168.1.99:8000", built))
        assertEquals("a ready-made one", "it was built without Puck's address", wrong("", ""))
        assertEquals("it was built for another Puck", wrong("192.168.1.10:8000", "https://10.0.2.2:8443"))
        // Only ever at home: then by that.
        assertEquals("", wrong("192.168.1.10:8000", "", builtAway = ""))
        assertEquals("", wrong("192.168.1.10:8000", built, builtAway = ""))
        assertEquals("it was built for another Puck", wrong("192.168.1.99:8000", built, builtAway = ""))
        // What was set on the watch stays, whatever is built in.
        Setup.set(prefs, "192.168.1.10", built, builtHome = "", builtAway = "")
        assertEquals("", wrong("", "", builtHome = "", builtAway = ""))
        assertEquals("", wrong("10.0.0.1:8000", "https://somewhere.example.org", builtHome = "", builtAway = ""))
        prefs.edit().clear().commit()
        Setup.set(prefs, "192.168.1.10", null, builtHome = "", builtAway = "")
        assertEquals("", wrong("", "", builtHome = "", builtAway = ""))
    }

    @Test fun `a ready-made build that hasn't been set up says so`() {
        val p = PuckClient(c, home = "", away = "").also { puck = it }
        p.tap()
        val end = System.currentTimeMillis() + 10_000
        while (p.phase.value != Phase.Error && System.currentTimeMillis() < end) Thread.sleep(5)
        assertEquals(PuckClient.NOT_SET_UP, p.said.value)
    }
}
