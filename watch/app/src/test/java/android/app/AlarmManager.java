package android.app;
import fakes.World;
public class AlarmManager {
    AlarmManager() {}
    public static final class AlarmClockInfo { final long at; public AlarmClockInfo(long at, PendingIntent show) { this.at = at; } public long getTriggerTime() { return at; } }
    public boolean canScheduleExactAlarms() { return true; }
    public void setAlarmClock(AlarmClockInfo i, PendingIntent p) { World.alarms.put(p.key, i.at); World.late.remove(p.key); World.say("alarm set " + p.key + " in " + (i.at - System.currentTimeMillis()) + " ms"); }
    public void setAndAllowWhileIdle(int t, long at, PendingIntent p) { World.alarms.put(p.key, at); World.late.add(p.key); }
    public void setExactAndAllowWhileIdle(int t, long at, PendingIntent p) { World.alarms.put(p.key, at); World.late.remove(p.key); World.say("exact alarm " + p.key + " at " + at); }
    public void cancel(PendingIntent p) { World.late.remove(p.key); if (World.alarms.remove(p.key) != null) World.say("alarm cancelled " + p.key); }
}
