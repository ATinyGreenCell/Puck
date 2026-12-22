package android.app;
/** What Puck asked Android to show, kept to be looked at here (the real one is Android's to draw). Only what Puck's own
 *  builder calls (PrinterAlert): NotificationCompat's chain isn't run on this machine. */
public class Notification {
    public CharSequence title, text, bigText; public String category; public PendingIntent contentIntent, fullScreenIntent, deleteIntent;
    public boolean autoCancel, onlyAlertOnce; public long timeoutAfter; public int icon;
    public static final String CATEGORY_ALARM = "alarm";
    public static class Style {}
    public static class BigTextStyle extends Style { CharSequence big; public BigTextStyle() {} public BigTextStyle bigText(CharSequence t) { big = t; return this; } }
    public static class Builder {
        private final Notification n = new Notification();
        public Builder(android.content.Context c, String channel) {}
        public Builder setSmallIcon(int i) { n.icon = i; return this; }
        public Builder setContentTitle(CharSequence t) { n.title = t; return this; }
        public Builder setContentText(CharSequence t) { n.text = t; return this; }
        public Builder setStyle(Style s) { if (s instanceof BigTextStyle) n.bigText = ((BigTextStyle) s).big; return this; }
        public Builder setCategory(String c) { n.category = c; return this; }
        public Builder setFullScreenIntent(PendingIntent p, boolean high) { n.fullScreenIntent = p; return this; }
        public Builder setContentIntent(PendingIntent p) { n.contentIntent = p; return this; }
        public Builder setDeleteIntent(PendingIntent p) { n.deleteIntent = p; return this; }
        public Builder setAutoCancel(boolean a) { n.autoCancel = a; return this; }
        public Builder setOnlyAlertOnce(boolean o) { n.onlyAlertOnce = o; return this; }
        public Builder setTimeoutAfter(long ms) { n.timeoutAfter = ms; return this; }
        public Notification build() { return n; }
    }
}
