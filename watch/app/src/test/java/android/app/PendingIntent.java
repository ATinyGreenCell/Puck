package android.app;
import android.content.*;
public final class PendingIntent {
    public final String key; public final Intent intent;
    private PendingIntent(String kind, int code, Intent i) { key = kind + ":" + (i.to == null ? i.getAction() : i.to.getSimpleName()) + ":" + code; intent = i; }
    public static PendingIntent getBroadcast(Context c, int code, Intent i, int f) { return new PendingIntent("broadcast", code, i); }
    /** The newest of each (the same kind, target and code is the same one to Android, its extras replaced: FLAG_UPDATE_CURRENT). */
    public static PendingIntent getActivity(Context c, int code, Intent i, int f) { PendingIntent p = new PendingIntent("activity", code, i); fakes.World.pending.put(p.key, p); return p; }
    public static PendingIntent getService(Context c, int code, Intent i, int f) { return new PendingIntent("service", code, i); }
}
