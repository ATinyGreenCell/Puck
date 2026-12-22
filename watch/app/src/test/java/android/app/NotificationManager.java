package android.app;
import fakes.World;
public class NotificationManager {
    NotificationManager() {}
    public void createNotificationChannel(NotificationChannel c) {}
    public void notify(int id, Notification n) { if (World.notifyRefused) throw new SecurityException("not allowed to post notifications"); World.notes.add(id); World.shown.put(id, n); World.say("notification " + id); }
    public void cancel(int id) { World.notes.remove(id); World.shown.remove(id); }
}
