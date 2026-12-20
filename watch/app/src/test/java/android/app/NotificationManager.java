package android.app;
import fakes.World;
public class NotificationManager {
    NotificationManager() {}
    public void createNotificationChannel(NotificationChannel c) {}
    public void notify(int id, Notification n) { World.notes.add(id); }
    public void cancel(int id) { World.notes.remove(id); }
}
