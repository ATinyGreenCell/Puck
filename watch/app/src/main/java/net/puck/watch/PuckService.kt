package net.puck.watch

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.wear.ongoing.OngoingActivity
import androidx.wear.ongoing.Status

/**
 * Puck stays on the watch until it is stopped: an "ongoing activity" (Puck's icon on the watch
 * face, one tap back) held by this foreground service, which does nothing while idle (no mic, no
 * Wi-Fi until a tap). Stop: the notification's Stop, or a long press on Puck's screen.
 */
class PuckService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopEverything(this)
            return START_NOT_STICKY
        }
        val asked = note
        if (asked != null && (intent?.action == ACTION_MIC_ON || intent?.action == ACTION_MIC_OFF)) {
            foreground(asked, microphone = intent.action == ACTION_MIC_ON)
            return START_STICKY
        }
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Puck", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, 1, Intent(this, PuckService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE)
        val builder = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_puck)
            .setContentTitle("Puck")
            .setContentText("Tap to talk")
            .setContentIntent(open)
            .addAction(0, "Stop", stop)
            .setOngoing(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
        OngoingActivity.Builder(applicationContext, NOTIFICATION_ID, builder)
            .setStaticIcon(R.drawable.ic_puck)
            .setTouchIntent(open)
            .setStatus(Status.Builder().addTemplate("Puck").build())
            .build()
            .apply(applicationContext)
        note = builder.build().also { foreground(it, microphone = false) }
        running = true
        return START_STICKY
    }

    private var note: android.app.Notification? = null

    private fun foreground(n: android.app.Notification, microphone: Boolean) {
        if (Build.VERSION.SDK_INT < 34) return startForeground(NOTIFICATION_ID, n)
        val idle = ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
        try {
            startForeground(NOTIFICATION_ID, n, if (microphone) idle or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else idle)
        } catch (e: SecurityException) {   // Puck isn't on the screen any more
            android.util.Log.w("PuckService", "no microphone for the service: $e")
            startForeground(NOTIFICATION_ID, n, idle)
        }
    }

    override fun onDestroy() {
        running = false
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL = "puck"
        private const val NOTIFICATION_ID = 7
        const val ACTION_STOP = "net.puck.watch.STOP"
        const val ACTION_FINISH = "net.puck.watch.FINISH"
        private const val ACTION_MIC_ON = "net.puck.watch.MIC_ON"
        private const val ACTION_MIC_OFF = "net.puck.watch.MIC_OFF"
        @Volatile private var running = false

        /** While a question is being asked the service says it uses the microphone: without it Android hands an
         *  app silence as soon as the screen is off, and a lowered wrist is in the middle of many questions. */
        fun microphone(context: Context, on: Boolean) {
            if (!running) return
            runCatching { context.startService(Intent(context, PuckService::class.java).setAction(if (on) ACTION_MIC_ON else ACTION_MIC_OFF)) }
                .onFailure { android.util.Log.w("PuckService", "$it") }
        }

        fun start(context: Context) {
            context.startForegroundService(Intent(context, PuckService::class.java))
        }

        /** Puck off: the service, its icon on the watch face, and the screen. */
        fun stopEverything(context: Context) {
            context.stopService(Intent(context, PuckService::class.java))
            context.sendBroadcast(Intent(ACTION_FINISH).setPackage(context.packageName))
        }
    }
}
