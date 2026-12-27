package android.os;
/** (started: when this app's process began, by SystemClock.elapsedRealtime) */
public class Process { public static volatile long started = 0; public static long getStartElapsedRealtime() { return started; } }
