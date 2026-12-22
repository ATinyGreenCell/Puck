package fakes;
import android.content.*; import java.io.File; import java.util.*; import java.util.concurrent.*;
public class FakeContext extends Context {
    private final Map<String, Prefs> prefs; private final File dir;
    private final Map<Class<?>, Object> own = new ConcurrentHashMap<>();   // services of this context's own, not the world's
    public FakeContext(File dir) { this(dir, new ConcurrentHashMap<>()); }
    private FakeContext(File dir, Map<String, Prefs> prefs) { this.dir = dir; this.prefs = prefs; }
    /** As Android's: a new ContextImpl, the same app (its preferences), and system services of its own: an NsdManager
     *  made here is another client of NsdService. */
    @Override public Context createConfigurationContext(android.content.res.Configuration c) {
        FakeContext fresh = new FakeContext(dir, prefs); fresh.own.put(android.net.nsd.NsdManager.class, new android.net.nsd.NsdManager()); World.contexts++; return fresh;
    }
    @Override public SharedPreferences getSharedPreferences(String n, int mode) { return prefs.computeIfAbsent(n, k -> new Prefs()); }
    @Override public <T> T getSystemService(Class<T> c) { if (own.containsKey(c)) return c.cast(own.get(c)); return c.cast(World.services.computeIfAbsent(c, k -> { try { java.lang.reflect.Constructor<?> x = k.getDeclaredConstructor(); x.setAccessible(true); return x.newInstance(); } catch (Exception e) { throw new RuntimeException(k + ": " + e); } })); }
    @Override public Context getApplicationContext() { return this; }
    @Override public int checkSelfPermission(String p) { return World.denied.contains(p) ? -1 : 0; }
    @Override public File getFilesDir() { return dir; }
    @Override public String getPackageName() { return "net.puck.watch"; }
}
