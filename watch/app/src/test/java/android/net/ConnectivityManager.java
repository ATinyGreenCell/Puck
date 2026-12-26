package android.net;
import fakes.World; import java.util.*; import java.util.concurrent.*;
public class ConnectivityManager {
    ConnectivityManager() {}
    public static class NetworkCallback { public NetworkCallback() {} public void onAvailable(Network n) {} public void onLost(Network n) {} }
    private final Set<NetworkCallback> held = ConcurrentHashMap.newKeySet(); private final Map<NetworkCallback, Network> up = new ConcurrentHashMap<>();
    public void lose() { World.say("Wi-Fi LOST"); for (Map.Entry<NetworkCallback, Network> e : up.entrySet()) if (held.contains(e.getKey())) { up.remove(e.getKey()); e.getKey().onLost(e.getValue()); } }
    public void requestNetwork(NetworkRequest r, NetworkCallback cb) { held.add(cb); World.wifiHeld = held.size(); World.say("Wi-Fi asked for");
        new Thread(() -> { try { Thread.sleep(World.wifiDelayMs); } catch (InterruptedException e) {} if (World.wifi && held.contains(cb)) { World.say("Wi-Fi up"); Network n = new Network(); up.put(cb, n); cb.onAvailable(n); } }).start(); }
    public void unregisterNetworkCallback(NetworkCallback cb) { if (!held.remove(cb)) throw new IllegalArgumentException("not registered"); World.wifiHeld = held.size(); World.say("Wi-Fi let go"); }
    /** The network the watch is on by itself (no request): what the printer alerts' background check goes over. Null: none (airplane mode). */
    public Network getActiveNetwork() { return World.online ? new Network() : null; }
    public LinkProperties getLinkProperties(Network n) { return World.link; } /** (Of the phone's link; of a Wi-Fi nothing is said, as before there was a link here.) */
    public NetworkCapabilities getNetworkCapabilities(Network n) { return n == phone ? new NetworkCapabilities(NetworkCapabilities.TRANSPORT_BLUETOOTH, World.phoneOnline) : null; }
    public Network[] getAllNetworks() { return World.phone ? new Network[] { phone } : new Network[0]; }
    private final Network phone = new Network();
}
