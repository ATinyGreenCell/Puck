package android.os;
public class VibratorManager { private final Vibrator v = new Vibrator(); VibratorManager() {} public Vibrator getDefaultVibrator() { return v; } }
