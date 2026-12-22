package android.content;
import java.util.*;
public class Intent {
    public final Class<?> to; private String action; private final Map<String, Object> x = new HashMap<>();
    public Intent() { to = null; } public Intent(String a) { to = null; action = a; } public Intent(Context c, Class<?> k) { to = k; }
    public Intent putExtra(String k, int v) { x.put(k, v); return this; } public Intent putExtra(String k, String v) { x.put(k, v); return this; } public Intent putExtra(String k, boolean v) { x.put(k, v); return this; }
    public int getIntExtra(String k, int d) { Object o = x.get(k); return o == null ? d : (Integer) o; }
    public Intent putExtra(String k, int[] v) { x.put(k, v == null ? null : v.clone()); return this; } public int[] getIntArrayExtra(String k) { return (int[]) x.get(k); } public boolean hasExtra(String k) { return x.containsKey(k); }
    public String getStringExtra(String k) { return (String) x.get(k); }
    public boolean getBooleanExtra(String k, boolean d) { Object o = x.get(k); return o == null ? d : (Boolean) o; }
    public Intent addFlags(int f) { return this; } public Intent setAction(String a) { action = a; return this; } public String getAction() { return action; } public Intent setPackage(String p) { return this; } public void removeExtra(String k) { x.remove(k); }
}
