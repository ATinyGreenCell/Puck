package android.provider;
/** (draws: the app may come up by itself, over others) */
public final class Settings {
    public static volatile boolean draws; public static boolean canDrawOverlays(android.content.Context c) { return draws; }
    public static final class System { public static final String SCREEN_BRIGHTNESS = "screen_brightness"; public static int getInt(android.content.ContentResolver r, String n, int d) { return d; } }
    /** What the watch itself keeps there (World.settings; one that may not be read: null, and that is refused). */
    public static final class Global { public static int getInt(android.content.ContentResolver r, String n, int d) {
        if (!fakes.World.settings.containsKey(n)) return d;
        Integer v = fakes.World.settings.get(n); if (v == null) throw new SecurityException("Settings key: <" + n + "> is not readable."); return v; } }
}
