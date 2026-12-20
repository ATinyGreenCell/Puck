package fakes;
import android.content.*; import java.io.File; import java.util.*; import java.util.concurrent.*;
public class FakeContext extends Context {
    private final Map<String, Prefs> prefs = new ConcurrentHashMap<>(); private final File dir;
    public FakeContext(File dir) { this.dir = dir; }
    @Override public SharedPreferences getSharedPreferences(String n, int mode) { return prefs.computeIfAbsent(n, k -> new Prefs()); }
    @Override public <T> T getSystemService(Class<T> c) { return c.cast(World.services.computeIfAbsent(c, k -> { try { java.lang.reflect.Constructor<?> x = k.getDeclaredConstructor(); x.setAccessible(true); return x.newInstance(); } catch (Exception e) { throw new RuntimeException(k + ": " + e); } })); }
    @Override public Context getApplicationContext() { return this; }
    @Override public int checkSelfPermission(String p) { return 0; }
    @Override public File getFilesDir() { return dir; }
    @Override public String getPackageName() { return "net.puck.watch"; }
}
