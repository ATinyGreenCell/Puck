package android.hardware;
/** One reading, as a sensor hands it over: its own clock in nanoseconds since the watch started, and its values. */
public class SensorEvent {
    public final float[] values; public Sensor sensor; public int accuracy; public long timestamp;
    public SensorEvent(long timestamp, float... values) { this.timestamp = timestamp; this.values = values; }
}
