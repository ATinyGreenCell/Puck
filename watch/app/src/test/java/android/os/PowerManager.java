package android.os;
import fakes.World;
/** Wake locks, counted while held (World.wakeLocks): the watch kept from sleeping. */
public final class PowerManager {
    public static final int PARTIAL_WAKE_LOCK = 1;
    PowerManager() {}
    public WakeLock newWakeLock(int levelAndFlags, String tag) { return new WakeLock(tag); }
    public boolean isInteractive() { return !World.dark; }
    public boolean isPowerSaveMode() { return World.saving; }
    public static final class WakeLock {
        private final String tag; private boolean held;
        WakeLock(String tag) { this.tag = tag; }
        public synchronized void acquire(long timeoutMs) { if (!held) { held = true; World.wakeLocks.incrementAndGet(); World.say("wake lock " + tag + " (" + timeoutMs + " ms at most)"); } }
        public synchronized void release() { if (!held) throw new RuntimeException("WakeLock under-locked " + tag); held = false; World.wakeLocks.decrementAndGet(); World.say("wake lock let go"); }
        public synchronized boolean isHeld() { return held; }
    }
}
