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
    public void startActivity(Intent i) { fakes.World.say("startActivity"); }
    public ContentResolver getContentResolver() { return null; }
    public Context createConfigurationContext(android.content.res.Configuration c) { return this; }
}
