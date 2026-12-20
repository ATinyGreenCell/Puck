package android.media;
import java.util.*;
public class MediaFormat { private final Map<String, Object> m = new HashMap<>(); public static MediaFormat createAudioFormat(String mime, int r, int c) { MediaFormat f = new MediaFormat(); f.m.put("sample-rate", r); return f; } public void setInteger(String k, int v) { m.put(k, v); } public int getInteger(String k) { return (Integer) m.get(k); } public void setByteBuffer(String k, java.nio.ByteBuffer b) {} }
