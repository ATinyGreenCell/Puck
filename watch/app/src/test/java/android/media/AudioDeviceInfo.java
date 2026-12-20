package android.media;
/** An output that came or went (earbuds into their case). The types' values are android.jar's. */
public final class AudioDeviceInfo {
    public static final int TYPE_BUILTIN_SPEAKER = 2, TYPE_WIRED_HEADSET = 3, TYPE_WIRED_HEADPHONES = 4, TYPE_BLUETOOTH_SCO = 7,
        TYPE_BLUETOOTH_A2DP = 8, TYPE_USB_HEADSET = 22, TYPE_BLE_HEADSET = 26, TYPE_BLE_SPEAKER = 27;
    private final int type; private final boolean sink;
    public AudioDeviceInfo(int type, boolean sink) { this.type = type; this.sink = sink; }
    public int getType() { return type; }
    public boolean isSink() { return sink; }
    public boolean isSource() { return !sink; }
}
