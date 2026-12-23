package android.hardware;
import java.util.Set; import java.util.concurrent.ConcurrentHashMap;
/** The watch has a gyroscope, and whatever listens to it is in [listening] until it lets go. */
public class SensorManager {
    public static final Set<SensorEventListener> listening = ConcurrentHashMap.newKeySet();
    protected SensorManager() {}   // (a test may have a watch with other sensors: GaugesTest)
    public Sensor getDefaultSensor(int t) { return t == Sensor.TYPE_GYROSCOPE ? new Sensor() : null; }
    public boolean registerListener(SensorEventListener l, Sensor s, int us) { listening.add(l); return true; }
    public boolean registerListener(SensorEventListener l, Sensor s, int us, android.os.Handler h) { listening.add(l); return true; }
    public void unregisterListener(SensorEventListener l) { listening.remove(l); }
}
