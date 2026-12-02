package com.inai.audio

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import com.inai.MainActivity
import com.inai.R

/**
 * User-initiated foreground service of type `microphone`. It keeps capture alive with the app in
 * the background and shows a persistent notification while recording or paused. It holds no audio;
 * the engine owns capture.
 */
class RecordingService : Service() {
  override fun onBind(intent: Intent?): IBinder? = null

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    when (intent?.action) {
      ACTION_STOP -> {
        // Explicit user action from the notification.
        AudioEngine.get(this).stop {}
        return START_NOT_STICKY
      }
      ACTION_START -> {
        try {
          ensureChannel(this)
          ServiceCompat.startForeground(
            this,
            NOTIFICATION_ID,
            build(this, paused = false),
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
              ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            } else {
              0
            },
          )
          AudioEngine.get(this).onServiceReady()
        } catch (e: RuntimeException) {
          // For example ForegroundServiceStartNotAllowedException when not started from the
          // foreground. Capture never starts silently in that case.
          Log.w(TAG, "foreground start refused: ${e.javaClass.simpleName}")
          AudioEngine.get(this).onServiceFailed()
          stopSelf()
        }
      }
    }
    // Never restarted by the OS: a restart would resume recording without a user action.
    return START_NOT_STICKY
  }

  companion object {
    const val ACTION_START = "com.inai.audio.START"
    const val ACTION_STOP = "com.inai.audio.STOP"
    private const val CHANNEL_ID = "inai_recording"
    private const val NOTIFICATION_ID = 4101
    private const val TAG = "InaiRecordingService"

    private fun ensureChannel(context: Context) {
      if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
      val manager = context.getSystemService(NotificationManager::class.java)
      if (manager.getNotificationChannel(CHANNEL_ID) == null) {
        val channel =
          NotificationChannel(
            CHANNEL_ID,
            context.getString(R.string.recording_channel_name),
            NotificationManager.IMPORTANCE_LOW,
          )
        channel.description = context.getString(R.string.recording_channel_description)
        channel.setShowBadge(false)
        manager.createNotificationChannel(channel)
      }
    }

    private fun build(context: Context, paused: Boolean): Notification {
      val open =
        PendingIntent.getActivity(
          context,
          0,
          Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
          PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
      val stop =
        PendingIntent.getService(
          context,
          1,
          Intent(context, RecordingService::class.java).setAction(ACTION_STOP),
          PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
      return NotificationCompat.Builder(context, CHANNEL_ID)
        .setSmallIcon(R.drawable.ic_stat_inai)
        .setContentTitle(
          context.getString(
            if (paused) R.string.recording_notification_paused
            else R.string.recording_notification_active
          )
        )
        .setContentText(context.getString(R.string.recording_notification_text))
        .setOngoing(true)
        .setOnlyAlertOnce(true)
        .setCategory(NotificationCompat.CATEGORY_SERVICE)
        .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
        .setContentIntent(open)
        .addAction(0, context.getString(R.string.recording_notification_stop), stop)
        .build()
    }

    /** Updates the persistent notification (recording vs paused). */
    fun update(context: Context, paused: Boolean) {
      ensureChannel(context)
      val manager = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
      try {
        manager.notify(NOTIFICATION_ID, build(context, paused))
      } catch (e: SecurityException) {
        // Notification permission denied: the service still runs and the OS shows it in the
        // task manager; the app UI keeps the recording state visible.
        Log.w(TAG, "notification not permitted")
      }
    }
  }
}
