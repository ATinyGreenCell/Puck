package android.media;
public class AudioManager { AudioManager() {} public int getStreamMaxVolume(int s) { return 15; } public int getStreamVolume(int s) { return 7; } public void setStreamVolume(int s, int v, int f) {}
    public int getMode() { return fakes.World.audioMode; }
    /** As Android's (AOSP AudioManager): a null callback is taken without a word, and nothing is registered. */
    public void registerAudioDeviceCallback(AudioDeviceCallback cb, android.os.Handler h) { if (cb != null && !fakes.World.audioCallbacks.contains(cb)) fakes.World.audioCallbacks.add(cb); }
    public void unregisterAudioDeviceCallback(AudioDeviceCallback cb) { fakes.World.audioCallbacks.remove(cb); } }
