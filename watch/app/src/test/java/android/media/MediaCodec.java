package android.media;
import java.nio.*; import java.util.*;
/** Passes sound straight through: 60 ms in, three 3-byte packets out; one packet in, 60 ms of 48 kHz out. */
public class MediaCodec {
    public static final class BufferInfo { public int offset, size, flags; public long presentationTimeUs; }
    private final boolean enc; private int out; private final ByteBuffer in = ByteBuffer.allocate(1 << 16); private final ByteBuffer o = ByteBuffer.allocate(1 << 16); private boolean gone, told;
    private MediaCodec(boolean e) { enc = e; }
    public static MediaCodec createEncoderByType(String t) { if (fakes.World.noOpus) throw new IllegalArgumentException("Failed to initialize " + t + ", error 0xfffffffe"); return new MediaCodec(true); } public static MediaCodec createDecoderByType(String t) { return new MediaCodec(false); }
    public void configure(MediaFormat f, android.view.Surface s, MediaCrypto c, int fl) {} public void start() {} public void stop() { if (gone) throw new IllegalStateException(); nap(); } public void release() { gone = true; } static void nap() { int ms = Integer.getInteger("codecStopMs", 0); if (ms > 0) try { Thread.sleep(ms); } catch (InterruptedException e) {} }
    public int dequeueInputBuffer(long us) { if (gone) throw new IllegalStateException("codec released"); return 0; }
    public ByteBuffer getInputBuffer(int i) { return in; } public ByteBuffer getOutputBuffer(int i) { o.clear(); return o; }
    public void queueInputBuffer(int i, int off, int size, long pts, int fl) { if (gone) throw new IllegalStateException("codec released"); out = enc ? 3 : 1; }
    public MediaFormat getOutputFormat() { MediaFormat f = new MediaFormat(); f.setInteger("sample-rate", 48000); return f; }
    public int dequeueOutputBuffer(BufferInfo b, long us) { if (gone) throw new IllegalStateException("codec released"); if (!enc && !told) { told = true; return -2; } if (out == 0) return -1; out--; b.offset = 0; b.flags = 0; b.size = enc ? 3 : 48000 * 60 / 1000 * 2; return 0; }
    public void releaseOutputBuffer(int i, boolean r) {}
}
