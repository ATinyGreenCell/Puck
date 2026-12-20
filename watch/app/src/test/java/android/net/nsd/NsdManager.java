package android.net.nsd;
import java.net.InetAddress; import java.util.*; import java.util.concurrent.*; import java.util.concurrent.atomic.AtomicInteger;
/** Android's NsdManager, standing in: what is announced on the network (ads), found and resolved as AOSP's does where Find.kt
 *  depends on it. A service is still reported for a moment after stopServiceDiscovery (the listener goes only on
 *  STOP_DISCOVERY_SUCCEEDED); before Android 14 one resolve at a time (oneResolveAtATime), and none can be stopped. */
public class NsdManager {
    public static final int PROTOCOL_DNS_SD = 1, FAILURE_ALREADY_ACTIVE = 3;
    public interface DiscoveryListener {
        void onStartDiscoveryFailed(String serviceType, int errorCode); void onStopDiscoveryFailed(String serviceType, int errorCode);
        void onDiscoveryStarted(String serviceType); void onDiscoveryStopped(String serviceType);
        void onServiceFound(NsdServiceInfo serviceInfo); void onServiceLost(NsdServiceInfo serviceInfo);
    }
    public interface ResolveListener { void onResolveFailed(NsdServiceInfo serviceInfo, int errorCode); void onServiceResolved(NsdServiceInfo serviceInfo); }
    /** A service on the network: its instance name, the address and id it gives, when it is found, how long it takes to resolve (-1: for ever). */
    public static final class Ad {
        public final String name, host, id; public final int port; public final long foundAfterMs, resolveMs;
        public Ad(String name, String host, int port, String id, long foundAfterMs, long resolveMs) { this.name = name; this.host = host; this.port = port; this.id = id; this.foundAfterMs = foundAfterMs; this.resolveMs = resolveMs; }
        public Ad(String name, String host, int port, String id) { this(name, host, port, id, 0, 5); }
    }
    public static final List<Ad> ads = new CopyOnWriteArrayList<>();
    public static final List<Throwable> thrown = new CopyOnWriteArrayList<>();   // what a callback threw: on a watch, the app's end
    public static final List<String> log = new CopyOnWriteArrayList<>();
    public static volatile Ad lateAfterStop;            // reported after stopServiceDiscovery has returned
    public static volatile boolean oneResolveAtATime;   // Android before 14
    public static final AtomicInteger discoveries = new AtomicInteger(), resolving = new AtomicInteger(), stopped = new AtomicInteger();   // across clients
    private static final Map<ResolveListener, Object[]> pending = new ConcurrentHashMap<>();   // listener -> {thread, info}
    private static final Executor handler = Executors.newSingleThreadExecutor(r -> { Thread t = new Thread(r, "NsdManager"); t.setDaemon(true); return t; });
    /** Between tests: what was announced goes, and a resolve that would never end fails now, as Android's would at last. */
    public static void reset() {
        ads.clear(); thrown.clear(); log.clear(); lateAfterStop = null; oneResolveAtATime = false; discoveries.set(0); stopped.set(0);
        for (Map.Entry<ResolveListener, Object[]> e : pending.entrySet()) { ((Thread) e.getValue()[0]).interrupt(); ResolveListener l = e.getKey(); NsdServiceInfo i = (NsdServiceInfo) e.getValue()[1]; deliver(handler, "ended", () -> l.onResolveFailed(i, 0)); }
        pending.clear(); resolving.set(0);
    }
    private final Map<DiscoveryListener, Executor> running = new ConcurrentHashMap<>();
    private final AtomicInteger active = new AtomicInteger();   // this client's resolves under way
    public NsdManager() {}
    public void discoverServices(String type, int protocol, DiscoveryListener l) { discoverServices(type, protocol, null, handler, l); }
    public void discoverServices(String type, int protocol, android.net.Network network, Executor executor, DiscoveryListener l) {
        if (running.putIfAbsent(l, executor) != null) throw new IllegalArgumentException("listener already in use");
        discoveries.incrementAndGet(); log.add("discover" + (network != null ? " on the Wi-Fi" : ""));
        deliver(executor, "started", () -> l.onDiscoveryStarted(type));
        for (Ad ad : ads) daemon(() -> { nap(ad.foundAfterMs); Executor ex = running.get(l); if (ex != null) deliver(ex, "found " + ad.name, () -> l.onServiceFound(bare(ad))); });
    }
    public void stopServiceDiscovery(DiscoveryListener l) {
        Executor ex = running.get(l);
        if (ex == null) throw new IllegalArgumentException("listener not registered");
        log.add("stop");
        daemon(() -> { nap(30); Ad late = lateAfterStop; if (late != null) deliver(ex, "found " + late.name + " after the stop", () -> l.onServiceFound(bare(late)));
            running.remove(l); deliver(ex, "stopped", () -> l.onDiscoveryStopped("_puck._tcp")); });
    }
    public void resolveService(NsdServiceInfo info, ResolveListener l) {
        String name = info.getServiceName(); Ad found = null;
        for (Ad a : ads) if (a.name.equals(name)) found = a;
        if (found == null && lateAfterStop != null && lateAfterStop.name.equals(name)) found = lateAfterStop;
        final Ad ad = found;
        if (oneResolveAtATime && active.get() > 0) { deliver(handler, "resolve " + name + ": FAILURE_ALREADY_ACTIVE", () -> l.onResolveFailed(info, FAILURE_ALREADY_ACTIVE)); return; }
        active.incrementAndGet(); resolving.incrementAndGet(); log.add("resolving " + name);
        Thread t = new Thread(() -> {
            try { Thread.sleep(ad == null ? 0 : ad.resolveMs < 0 ? Long.MAX_VALUE : ad.resolveMs); } catch (InterruptedException e) { return; }
            if (pending.remove(l) == null) return;
            active.decrementAndGet(); resolving.decrementAndGet();
            if (ad == null) deliver(handler, "resolve failed " + name, () -> l.onResolveFailed(info, 0)); else deliver(handler, "resolved " + name, () -> l.onServiceResolved(full(ad)));
        });
        t.setDaemon(true); pending.put(l, new Object[] { t, info, this }); t.start();
    }
    /** Android 14 and up: a resolve given up on. */
    public void stopServiceResolution(ResolveListener l) {
        if (oneResolveAtATime) throw new NoSuchMethodError("stopServiceResolution: Android 14 and up");
        Object[] p = pending.remove(l);
        if (p == null) throw new IllegalArgumentException("not resolving");
        ((Thread) p[0]).interrupt(); ((NsdManager) p[2]).active.decrementAndGet(); resolving.decrementAndGet(); stopped.incrementAndGet(); log.add("resolve stopped " + ((NsdServiceInfo) p[1]).getServiceName());
    }
    private static NsdServiceInfo bare(Ad ad) { NsdServiceInfo i = new NsdServiceInfo(); i.setServiceName(ad.name); i.setServiceType("_puck._tcp."); return i; }
    private static NsdServiceInfo full(Ad ad) {
        NsdServiceInfo i = bare(ad); i.setPort(ad.port);
        try { InetAddress a = InetAddress.getByName(ad.host); i.setHost(a); i.setHostAddresses(Collections.singletonList(a)); } catch (Exception e) { throw new RuntimeException(e); }
        if (ad.id != null) i.setAttribute("id", ad.id);
        return i;
    }
    private static void deliver(Executor ex, String what, Runnable r) {
        log.add(what);
        try { ex.execute(() -> { try { r.run(); } catch (Throwable t) { thrown.add(t); log.add(what + ": the callback threw " + t); } }); }
        catch (Throwable t) { thrown.add(t); log.add(what + ": couldn't be handed over, " + t); }
    }
    private static void daemon(Runnable r) { Thread t = new Thread(r); t.setDaemon(true); t.start(); }
    private static void nap(long ms) { try { Thread.sleep(ms); } catch (InterruptedException e) {} }
}
