package android.media;
import fakes.World;
public class AudioTrack {
    private final int rate, cap; private volatile boolean playing, gone; private long done = 0;
    AudioTrack(int rate, int bytes) { this.rate = rate; this.cap = bytes / 2; }
    public static class Builder { private AudioFormat f; private int bytes; public Builder setAudioAttributes(AudioAttributes a) { return this; } public Builder setAudioFormat(AudioFormat f) { this.f = f; return this; } public Builder setBufferSizeInBytes(int b) { bytes = b; return this; } public Builder setTransferMode(int m) { return this; } public AudioTrack build() { return new AudioTrack(f.getSampleRate(), bytes); } }
    public int getSampleRate() { return rate; }
    public void play() { playing = true; World.tracks.add(this); World.say("SPEAKER ON"); }
    public void pause() { playing = false; } public void flush() {} public void stop() { playing = false; }
    public void release() { playing = false; gone = true; if (World.tracks.remove(this)) World.say("SPEAKER OFF"); }
    private long frames = 0;
    public int getPlaybackHeadPosition() { return (int) (frames - Math.max(0, done - System.nanoTime()) * rate / 1_000_000_000L); }
    public static final int MODE_STREAM = 1, WRITE_BLOCKING = 0, WRITE_NON_BLOCKING = 1;
    /** Non-blocking: as much as there is room for in the buffer, at once. */
    public int write(short[] b, int off, int n, int mode) {
        if (mode == WRITE_BLOCKING) return write(b, off, n);
        if (gone) throw new IllegalStateException("released");
        long now = System.nanoTime(); if (done < now) done = now;
        long queued = (done - now) * rate / 1_000_000_000L;
        int room = (int) Math.max(0, Math.min(n, cap - queued));
        frames += room; done += room * 1_000_000_000L / rate;
        return room;
    }
    public int write(short[] b, int off, int n) { if (gone) throw new IllegalStateException("released"); frames += n; long now = System.nanoTime(); if (done < now) done = now; done += n * 1_000_000_000L / rate; long ahead = done - now - cap * 1_000_000_000L / rate; if (ahead > 0) try { Thread.sleep(ahead / 1_000_000); } catch (InterruptedException e) {} return n; }
}
