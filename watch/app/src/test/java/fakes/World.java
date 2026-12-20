package fakes;
import java.util.*; import java.util.concurrent.*;
/** What the stand-in Android did, and how it should behave. */
public class World {
    public static final List<String> log = Collections.synchronizedList(new ArrayList<>());
    public static volatile long t0 = System.nanoTime();
    public static void say(String s) { String l = String.format("%6d ms  %s", (System.nanoTime() - t0) / 1_000_000, s); log.add(l); System.out.println(l); }
    public static void reset() { log.clear(); t0 = System.nanoTime(); alarms.clear(); notes.clear(); vibrating = false; vibrations = 0; mics.clear(); tracks.clear(); wifiHeld = 0; wifiDelayMs = 20; wifi = true; trackWriteMs = -1; services.clear(); }
    // alarms: id -> when
    public static final Map<String, Long> alarms = new ConcurrentHashMap<>();
    public static final Set<Integer> notes = ConcurrentHashMap.newKeySet();
    public static volatile boolean vibrating; public static volatile int vibrations;
    public static final List<Object> mics = new CopyOnWriteArrayList<>();      // open microphones
    public static final List<Object> tracks = new CopyOnWriteArrayList<>();    // playing tracks
    public static volatile int wifiHeld; public static volatile long wifiDelayMs = 20; public static volatile boolean wifi = true;
    public static volatile long trackWriteMs = -1;
    public static final Map<Class<?>, Object> services = new ConcurrentHashMap<>();
}
