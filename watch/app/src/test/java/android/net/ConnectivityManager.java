package android.net;
import fakes.World; import java.util.*; import java.util.concurrent.*;
public class ConnectivityManager {
    ConnectivityManager() {}
    public static class NetworkCallback { public NetworkCallback() {} public void onAvailable(Network n) {} public void onLost(Network n) {} public void onCapabilitiesChanged(Network n, NetworkCapabilities has) {} }
    private final Set<NetworkCallback> held = ConcurrentHashMap.newKeySet(); private final Map<NetworkCallback, Network> up = new ConcurrentHashMap<>();
    public void lose() { World.say("Wi-Fi LOST"); for (Map.Entry<NetworkCallback, Network> e : up.entrySet()) if (held.contains(e.getKey())) { up.remove(e.getKey()); e.getKey().onLost(e.getValue()); } }
    public void requestNetwork(NetworkRequest r, NetworkCallback cb) { held.add(cb); World.wifiHeld = held.size(); World.say("Wi-Fi asked for");
        new Thread(() -> { try { Thread.sleep(World.wifiDelayMs); } catch (InterruptedException e) {} if (World.wifi && held.contains(cb)) { World.say("Wi-Fi up"); Network n = World.wifiUp ? wifi : new Network(); up.put(cb, n); cb.onAvailable(n); tell(n, new NetworkCapabilities(NetworkCapabilities.TRANSPORT_WIFI, true)); } }).start(); }
    /** Watching what is up (nothing is asked for with it): told of the phone's link at once if that is up, and of each network that comes. */
    public void registerNetworkCallback(NetworkRequest r, NetworkCallback cb) { watching.add(cb); World.watching = watching.size(); World.say("watching for a network"); if (World.phone) cb.onCapabilitiesChanged(phone, getNetworkCapabilities(phone)); }
    private final Set<NetworkCallback> watching = ConcurrentHashMap.newKeySet();
    private void tell(Network n, NetworkCapabilities has) { for (NetworkCallback cb : watching) cb.onCapabilitiesChanged(n, has); }
    /** The phone's link comes up: first there, and a moment later with the internet behind it, as Android tells it. */
    public void phoneComes() { World.say("the phone's link is up"); World.phoneOnline = false; World.phone = true; tell(phone, getNetworkCapabilities(phone)); World.phoneOnline = true; tell(phone, getNetworkCapabilities(phone)); }
    public void unregisterNetworkCallback(NetworkCallback cb) { if (watching.remove(cb)) { World.watching = watching.size(); return; } if (!held.remove(cb)) throw new IllegalArgumentException("not registered"); World.wifiHeld = held.size(); World.say("Wi-Fi let go"); }
    /** The network the watch is on by itself (no request): what the printer alerts' background check goes over. Null: none (airplane mode). */
    public Network getActiveNetwork() { return World.online ? new Network() : null; }
    public LinkProperties getLinkProperties(Network n) { return World.link; } /** (Of the phone's link; of a Wi-Fi nothing is said, as before there was a link here.) */
    public NetworkCapabilities getNetworkCapabilities(Network n) { return n == phone ? World.phone ? new NetworkCapabilities(NetworkCapabilities.TRANSPORT_BLUETOOTH, World.phoneOnline) : null : n == wifi && World.wifiUp ? new NetworkCapabilities(NetworkCapabilities.TRANSPORT_WIFI, true) : null; }
    public Network[] getAllNetworks() { World.asked.incrementAndGet(); List<Network> all = new ArrayList<>(); if (World.phone) all.add(phone); if (World.wifiUp) all.add(wifi); return all.toArray(new Network[0]); }
    private final Network phone = new Network();
    /** A Wi-Fi that is up by itself (World.wifiUp), and the very one that somebody gets who asks for one then. */
    private volatile Network wifi = new Network();
    /** That Wi-Fi goes, and another comes in its place. */
    public void anotherWifi() { wifi = new Network(); }
}
