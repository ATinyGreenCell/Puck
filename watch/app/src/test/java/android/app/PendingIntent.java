package android.app;
import android.content.*;
public final class PendingIntent {
    public final String key; public final Intent intent;
    private PendingIntent(String kind, int code, Intent i) { key = kind + ":" + (i.to == null ? i.getAction() : i.to.getSimpleName()) + ":" + code; intent = i; }
    public static PendingIntent getBroadcast(Context c, int code, Intent i, int f) { return new PendingIntent("broadcast", code, i); }
    public static PendingIntent getActivity(Context c, int code, Intent i, int f) { return new PendingIntent("activity", code, i); }
    public static PendingIntent getService(Context c, int code, Intent i, int f) { return new PendingIntent("service", code, i); }
}
