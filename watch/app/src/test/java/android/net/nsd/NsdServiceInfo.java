package android.net.nsd;
import java.net.InetAddress; import java.nio.charset.StandardCharsets; import java.util.*;
public class NsdServiceInfo {
    private String name, type; private InetAddress host; private int port; private List<InetAddress> addresses = new ArrayList<>(); private final Map<String, byte[]> attributes = new HashMap<>();
    public NsdServiceInfo() {}
    public String getServiceName() { return name; } public void setServiceName(String s) { name = s; }
    public String getServiceType() { return type; } public void setServiceType(String s) { type = s; }
    public InetAddress getHost() { return host; } public void setHost(InetAddress h) { host = h; }
    public List<InetAddress> getHostAddresses() { return addresses; } public void setHostAddresses(List<InetAddress> a) { addresses = a; }
    public int getPort() { return port; } public void setPort(int p) { port = p; }
    public Map<String, byte[]> getAttributes() { return Collections.unmodifiableMap(attributes); }
    public void setAttribute(String k, String v) { attributes.put(k, v == null ? null : v.getBytes(StandardCharsets.UTF_8)); }
}
