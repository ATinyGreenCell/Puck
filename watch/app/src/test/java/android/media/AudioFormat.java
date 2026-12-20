package android.media;
public class AudioFormat { private int r; public int getSampleRate() { return r; } public static class Builder { private final AudioFormat f = new AudioFormat(); public Builder setSampleRate(int r) { f.r = r; return this; } public Builder setEncoding(int e) { return this; } public Builder setChannelMask(int c) { return this; } public AudioFormat build() { return f; } } }
