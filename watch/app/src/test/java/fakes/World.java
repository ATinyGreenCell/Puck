package fakes;
import java.util.*; import java.util.concurrent.*;
/** What the stand-in Android did, and how it should behave. */
public class World {
    public static final List<String> log = new CopyOnWriteArrayList<>();   // (read by a test while others still write to it)
    public static volatile long t0 = System.nanoTime();
    public static void say(String s) { String l = String.format("%6d ms  %s", (System.nanoTime() - t0) / 1_000_000, s); log.add(l); System.out.println(l); }
    public static void reset() { log.clear(); t0 = System.nanoTime(); alarms.clear(); late.clear(); audioMode = 0; notes.clear(); vibrating = false; vibrations = 0; mics.clear(); tracks.clear(); wifiHeld = 0; wifiDelayMs = 20; wifi = true; trackWriteMs = -1; services.clear(); noOpus = false; link = here(); names.clear(); lookupMs = 0; lookups.set(0); contexts = 0; online = true; phone = false; phoneOnline = true; wifiUp = false; dark = false; saving = false; locked = false; settings.clear(); sockets.clear(); closers.clear(); asked.set(0); notifyRefused = false; pending.clear(); shown.clear(); denied.clear(); started.clear(); wakeLocks.set(0); android.net.nsd.NsdManager.reset(); }
    /** AudioManager.getMode(): 0 as ever, 1 a phone rings, 2 a call, 3 a call of an app's own. */
    public static volatile int audioMode = 0;
    // alarms: id -> when
    public static final Map<String, Long> alarms = new ConcurrentHashMap<>();
    /** ...of those, the ones Android may run late (set without "exact"). */
    public static final Set<String> late = ConcurrentHashMap.newKeySet();
    public static final Set<Integer> notes = ConcurrentHashMap.newKeySet();
    public static volatile boolean vibrating; public static volatile int vibrations;
    public static final List<Object> mics = new CopyOnWriteArrayList<>();      // open microphones
    public static final List<Object> tracks = new CopyOnWriteArrayList<>();    // playing tracks
    public static volatile int wifiHeld; public static volatile long wifiDelayMs = 20; public static volatile boolean wifi = true;
    public static volatile long trackWriteMs = -1;
    public static volatile boolean noOpus;   // a watch whose Opus encoder is missing (the Wear OS 3 emulator's)
    public static final Map<Class<?>, Object> services = new ConcurrentHashMap<>();
    public static volatile android.net.LinkProperties link = here();   // the watch's own addresses on the Wi-Fi; null: not known
    /** The Wi-Fi of a test: this machine, where every stand-in server is (127.0.0.0/8). */
    public static android.net.LinkProperties here() { return new android.net.LinkProperties(Collections.singletonList(new android.net.LinkAddress(java.net.InetAddress.getLoopbackAddress(), 8))); }
    /** Names the stand-in Wi-Fi resolves, to addresses ("127.0.0.2"): never a real lookup for these. */
    public static final Map<String, List<String>> names = new ConcurrentHashMap<>();
    /** How long a name lookup hangs, whatever becomes of who asked for it; and how many have. */
    public static volatile long lookupMs; public static final java.util.concurrent.atomic.AtomicInteger lookups = new java.util.concurrent.atomic.AtomicInteger();
    public static volatile int contexts;   // made with createConfigurationContext
    public static final java.util.concurrent.atomic.AtomicInteger wakeLocks = new java.util.concurrent.atomic.AtomicInteger();   // held now
    public static final List<String> started = new CopyOnWriteArrayList<>();   // foreground services started (by class), not stopped since
    public static final Set<String> denied = ConcurrentHashMap.newKeySet();   // permissions not allowed (checkSelfPermission)
    public static volatile boolean notifyRefused;   // the system refuses to post a notification (a revoked permission)
    public static final Map<Integer, android.app.Notification> shown = new ConcurrentHashMap<>();   // notifications up, by id
    public static final Map<String, Object> pending = new ConcurrentHashMap<>();   // PendingIntents made, the newest of each key
    public static volatile boolean phone, phoneOnline = true;   // the phone's link is up, and has the internet behind it
    public static volatile boolean wifiUp;   // a Wi-Fi is up by itself, with nobody asking for it (ConnectivityManager.getAllNetworks)
    public static volatile boolean dark, saving, locked;   // the watch's screen is off; it saves its battery (Android's own way); it is locked
    public static final Map<String, Integer> settings = Collections.synchronizedMap(new HashMap<>());   // Settings.Global; null: may not be read
    /** The connections that are open over any network now; and which thread has closed one. */
    public static final Set<java.net.Socket> sockets = ConcurrentHashMap.newKeySet(); public static final List<Thread> closers = new CopyOnWriteArrayList<>();
    public static class Sockets extends javax.net.SocketFactory {
        public java.net.Socket createSocket() { java.net.Socket s = new java.net.Socket() { public void close() throws java.io.IOException { super.close(); if (sockets.remove(this)) closers.add(Thread.currentThread()); } }; sockets.add(s); return s; }
        public java.net.Socket createSocket(String a, int b) { throw new UnsupportedOperationException(); } public java.net.Socket createSocket(String a, int b, java.net.InetAddress c, int d) { throw new UnsupportedOperationException(); }
        public java.net.Socket createSocket(java.net.InetAddress a, int b) { throw new UnsupportedOperationException(); } public java.net.Socket createSocket(java.net.InetAddress a, int b, java.net.InetAddress c, int d) { throw new UnsupportedOperationException(); }
    }
    public static final java.util.concurrent.atomic.AtomicInteger asked = new java.util.concurrent.atomic.AtomicInteger();   // how often somebody asked what is up (ConnectivityManager.getAllNetworks)
    public static volatile int watching;   // who watches for a network to come up (ConnectivityManager.registerNetworkCallback)
    public static volatile boolean online = true;   // a network up by itself (ConnectivityManager.getActiveNetwork)
    public static final List<Object> audioCallbacks = new CopyOnWriteArrayList<>();   // watching which speaker is there (kept by reset(): a client registers as it is made)
}
