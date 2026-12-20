package android.net;
import java.util.*;
/** The watch's own addresses on a network (World.link: what getLinkProperties gives; null, as before, for "not known"). */
public class LinkProperties {
    private final List<LinkAddress> addresses;
    public LinkProperties() { this(new ArrayList<>()); }
    public LinkProperties(List<LinkAddress> addresses) { this.addresses = addresses; }
    public List<LinkAddress> getLinkAddresses() { return addresses; }
}
