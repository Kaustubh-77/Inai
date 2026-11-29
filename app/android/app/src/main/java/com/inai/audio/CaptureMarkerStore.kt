package com.inai.audio

import android.content.Context
import androidx.core.content.edit

/**
 * Detects capture that ended because the process was killed. While capturing, the engine keeps
 * a small marker (stream id and last-alive time only; never audio, text or tokens). If a new
 * process finds a marker, the previous capture ended without a stop, and a `process_terminated`
 * gap starting at the last-alive time is reported. The marker is excluded from backups by
 * `data_extraction_rules.xml`.
 */
class CaptureMarkerStore(context: Context) {
  data class Marker(val streamId: String, val lastAliveEpochMs: Long)

  private val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

  fun write(streamId: String, lastAliveEpochMs: Long) {
    prefs.edit {
      putString(KEY_STREAM, streamId)
      putLong(KEY_ALIVE, lastAliveEpochMs)
    }
  }

  fun read(): Marker? {
    val stream = prefs.getString(KEY_STREAM, null) ?: return null
    return Marker(stream, prefs.getLong(KEY_ALIVE, 0L))
  }

  fun clear() {
    prefs.edit {
      remove(KEY_STREAM)
      remove(KEY_ALIVE)
    }
  }

  var permissionRequested: Boolean
    get() = prefs.getBoolean(KEY_ASKED, false)
    set(value) {
      prefs.edit { putBoolean(KEY_ASKED, value) }
    }

  private companion object {
    const val PREFS = "inai_engine_state"
    const val KEY_STREAM = "capture_stream_id"
    const val KEY_ALIVE = "capture_last_alive_ms"
    const val KEY_ASKED = "mic_permission_requested"
  }
}
