package android.net;
/** What a network is and can (ConnectivityManager.getNetworkCapabilities): the Wi-Fi, or the phone's link (Bluetooth). */
public final class NetworkCapabilities {
    public static final int TRANSPORT_BLUETOOTH = 2, TRANSPORT_WIFI = 1, NET_CAPABILITY_INTERNET = 12, NET_CAPABILITY_VALIDATED = 16;
    private final int transport; private final boolean validated;
    NetworkCapabilities(int transport, boolean validated) { this.transport = transport; this.validated = validated; }
    public boolean hasTransport(int t) { return t == transport; }
    public boolean hasCapability(int c) { return c == NET_CAPABILITY_INTERNET || c == NET_CAPABILITY_VALIDATED && validated; }
}
