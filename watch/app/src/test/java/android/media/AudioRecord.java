package android.media;
import fakes.World;
public class AudioRecord {
    private final int rate; private volatile boolean on, gone; private long next;
    public AudioRecord(int src, int rate, int ch, int enc, int size) { this.rate = rate; }
    public static int getMinBufferSize(int r, int c, int e) { return 1280; }
    public int getState() { return 1; } public int getRecordingState() { return on ? 3 : 1; }
    public void startRecording() { on = true; next = System.nanoTime(); World.mics.add(this); World.say("MIC ON"); }
    public int read(short[] b, int off, int n) { if (!on) return -3; next += n * 1_000_000_000L / rate; long w = next - System.nanoTime(); if (w > 0) try { Thread.sleep(w / 1_000_000, (int) (w % 1_000_000)); } catch (InterruptedException e) { return -3; } return on ? n : -3; }
    public void stop() { on = false; } public void release() { on = false; if (World.mics.remove(this)) World.say("MIC OFF"); }
}
