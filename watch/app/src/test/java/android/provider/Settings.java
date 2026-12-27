package android.provider;
/** (draws: the app may come up by itself, over others) */
public final class Settings {
    public static volatile boolean draws; public static boolean canDrawOverlays(android.content.Context c) { return draws; }
    public static final class System { public static final String SCREEN_BRIGHTNESS = "screen_brightness"; public static int getInt(android.content.ContentResolver r, String n, int d) { return d; } }
}
