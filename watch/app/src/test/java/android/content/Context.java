package android.content;
import java.io.File;
public abstract class Context {
    public SharedPreferences getSharedPreferences(String n, int mode) { return null; }
    public <T> T getSystemService(Class<T> c) { return null; }
    public Object getSystemService(String n) { return null; }
    public Context getApplicationContext() { return this; }
    public int checkSelfPermission(String p) { return 0; }
    public File getFilesDir() { return null; }
    public String getPackageName() { return "x"; }
    public Intent registerReceiver(BroadcastReceiver r, IntentFilter f) { return null; }
    public android.content.ComponentName startService(Intent i) { return null; }
    /** Services started, by class (World.started); stopped ones go from it. */
    public android.content.ComponentName startForegroundService(Intent i) { fakes.World.started.add(i.to == null ? String.valueOf(i.getAction()) : i.to.getSimpleName()); fakes.World.say("started " + fakes.World.started); return null; }
    public boolean stopService(Intent i) { return fakes.World.started.remove(i.to == null ? String.valueOf(i.getAction()) : i.to.getSimpleName()); }
    public void sendBroadcast(Intent i) { fakes.World.say("broadcast " + i.getAction()); }
    public void startActivity(Intent i) { fakes.World.say("startActivity"); }
    public ContentResolver getContentResolver() { return null; }
    public Context createConfigurationContext(android.content.res.Configuration c) { return this; }
}
