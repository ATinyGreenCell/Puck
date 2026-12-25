package android.app;
/** What Puck asked Android to show, kept to be looked at here (the real one is Android's to draw). Only what Puck's own
 *  builder calls (PrinterAlert): NotificationCompat's chain isn't run on this machine. */
public class Notification {
    public CharSequence title, text, bigText; public String category; public PendingIntent contentIntent, fullScreenIntent, deleteIntent;
    public boolean autoCancel, onlyAlertOnce; public long timeoutAfter, when; public int icon;
    public String group; public int groupAlert;   // (in a group whose summary alone may sound: this one doesn't)
    public static final int GROUP_ALERT_SUMMARY = 1;
    public static final String CATEGORY_ALARM = "alarm", CATEGORY_REMINDER = "reminder";
    public static final int VISIBILITY_PRIVATE = 0; public String channel; public int visibility = 1; public Notification publicVersion;
    public static class Style {}
    public static class BigTextStyle extends Style { CharSequence big; public BigTextStyle() {} public BigTextStyle bigText(CharSequence t) { big = t; return this; } }
    public static class Builder {
        private final Notification n = new Notification();
        public Builder(android.content.Context c, String channel) { n.channel = channel; }
        public Builder setVisibility(int v) { n.visibility = v; return this; }
        public Builder setPublicVersion(Notification p) { n.publicVersion = p; return this; }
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
        public Builder setWhen(long ms) { n.when = ms; return this; }
        public Builder setShowWhen(boolean s) { return this; }
        public Builder setGroup(String g) { n.group = g; return this; }
        public Builder setGroupAlertBehavior(int b) { n.groupAlert = b; return this; }
        public Notification build() { return n; }
    }
}
