package android.net;
public class LinkAddress {
    private final java.net.InetAddress address; private final int prefix;
    public LinkAddress(java.net.InetAddress address, int prefix) { this.address = address; this.prefix = prefix; }
    public java.net.InetAddress getAddress() { return address; } public int getPrefixLength() { return prefix; }
}
