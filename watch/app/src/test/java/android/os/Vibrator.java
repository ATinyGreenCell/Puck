package android.os;
import fakes.World;
public class Vibrator {
    Vibrator() {}
    public void vibrate(VibrationEffect e, VibrationAttributes a) { World.vibrating = true; World.vibrations++; World.say("VIBRATES"); }
    public void vibrate(VibrationEffect e) { World.say("nudge"); }
    public void vibrate(VibrationEffect e, android.media.AudioAttributes a) { World.vibrating = true; World.vibrations++; World.say("VIBRATES"); }
    public void cancel() { if (World.vibrating) World.say("vibration stops"); World.vibrating = false; }
}
