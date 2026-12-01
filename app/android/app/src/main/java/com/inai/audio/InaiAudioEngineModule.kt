package com.inai.audio

import android.Manifest
import android.content.Context
import android.os.Build
import android.os.Vibrator
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.modules.core.DeviceEventManagerModule
import com.facebook.react.modules.core.PermissionAwareActivity
import com.facebook.react.modules.core.PermissionListener
import com.inai.audio.core.AudioFormatSpec
import com.inai.audio.core.EngineEvent
import com.inai.audio.core.EngineStatus
import com.inai.audio.core.RecordingMode
import com.inai.audio.core.StartParams

/**
 * TurboModule bridge between JS and [AudioEngine]. It translates calls and forwards state and
 * stream events. It never passes audio to JS and never stores the auth token.
 */
class InaiAudioEngineModule(private val reactContext: ReactApplicationContext) :
  NativeInaiAudioEngineSpec(reactContext), EngineListener {

  private val engine = AudioEngine.get(reactContext)
  private val markers = CaptureMarkerStore(reactContext)
  private var jsListeners = 0

  init {
    engine.addListener(this)
    // While JS is attached, the engine can ask it for fresh tokens (refresh before expiry).
    engine.jsTokenRequester = {
      if (jsListeners > 0 && reactContext.hasActiveReactInstance()) {
        send(STREAM_EVENT, EngineEvent.TokenRequired.toMap())
        true
      } else {
        false
      }
    }
  }

  override fun invalidate() {
    engine.removeListener(this)
    engine.jsTokenRequester = null
    super.invalidate()
  }

  // --- permissions ----------------------------------------------------------------------------

  private fun requiredPermissions(): Array<String> =
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
      arrayOf(Manifest.permission.RECORD_AUDIO, Manifest.permission.POST_NOTIFICATIONS)
    } else {
      arrayOf(Manifest.permission.RECORD_AUDIO)
    }

  private fun micState(): String {
    if (engine.hasMicrophonePermission()) return "granted"
    if (!markers.permissionRequested) return "undetermined"
    val activity = reactContext.currentActivity
    val rationale =
      activity?.shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO) == true
    // After a denial Android shows the dialog again only while a rationale is allowed;
    // otherwise the user must change the setting in system settings.
    return if (rationale) "denied" else "blocked"
  }

  override fun getPermissionState(promise: Promise) {
    promise.resolve(micState())
  }

  override fun requestPermission(promise: Promise) {
    if (engine.hasMicrophonePermission()) {
      promise.resolve("granted")
      return
    }
    val activity = reactContext.currentActivity as? PermissionAwareActivity
    if (activity == null) {
      promise.resolve(micState())
      return
    }
    markers.permissionRequested = true
    activity.requestPermissions(
      requiredPermissions(),
      PERMISSION_REQUEST,
      PermissionListener { code, _, _ ->
        if (code != PERMISSION_REQUEST) return@PermissionListener false
        promise.resolve(micState())
        true
      },
    )
  }

  // --- capabilities and status ----------------------------------------------------------------

  override fun getPlatformCapabilities(promise: Promise) {
    val vibrator = reactContext.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
    val map = Arguments.createMap()
    map.putString("osVersion", Build.VERSION.RELEASE)
    // Capture continues in the background through the user-started microphone service.
    map.putBoolean("backgroundCapture", true)
    // Not advertised: after the OS revokes the microphone the user must resume.
    map.putBoolean("autoResumeAfterInterruption", false)
    map.putBoolean(
      "requiresNotificationPermission",
      Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU,
    )
    // Native Firebase token refresh is not integrated yet (fallback: JS pushes tokens).
    map.putBoolean("nativeTokenRefresh", false)
    map.putBoolean("haptics", vibrator?.hasVibrator() == true)
    promise.resolve(map)
  }

  override fun getEngineStatus(promise: Promise) {
    promise.resolve(Arguments.makeNativeMap(engine.status.toMap()))
  }

  override fun configureEngine(config: ReadableMap, promise: Promise) {
    val url = if (config.hasKey("streamUrl")) config.getString("streamUrl") else null
    val formatId = if (config.hasKey("audioFormat")) config.getString("audioFormat") else null
    if (url.isNullOrBlank() || !(url.startsWith("wss://") || isDebuggable() && url.startsWith("ws://"))) {
      promise.reject("invalid_config", "streamUrl must be a wss:// URL")
      return
    }
    if (url.contains('?') || url.contains('#')) {
      // Credentials are never placed in the URL.
      promise.reject("invalid_config", "streamUrl must not carry query parameters")
      return
    }
    val format = formatId?.let { AudioFormatSpec.parse(it) }
    if (format == null) {
      promise.reject("unsupported_audio_format", "audio format not supported by this engine")
      return
    }
    val chunkMs =
      if (config.hasKey("chunkDurationMs")) config.getInt("chunkDurationMs")
      else PROVISIONAL_CHUNK_MS
    val preRollMs =
      if (config.hasKey("preRollMs")) config.getInt("preRollMs") else PROVISIONAL_PRE_ROLL_MS
    val replayMs =
      if (config.hasKey("replayWindowMs")) config.getInt("replayWindowMs")
      else PROVISIONAL_REPLAY_WINDOW_MS
    if (chunkMs !in 20..2000 || preRollMs !in 0..5000 || replayMs !in 1_000..120_000) {
      promise.reject("invalid_config", "chunk, pre-roll or replay window out of range")
      return
    }
    engine.configure(EngineConfig(url, format, chunkMs, preRollMs, replayMs))
    promise.resolve(null)
  }

  // --- lifecycle ------------------------------------------------------------------------------

  override fun startCapture(params: ReadableMap, promise: Promise) {
    val mode = RecordingMode.parse(params.stringOrNull("mode"))
    val streamId = params.stringOrNull("streamId")
    val conversationId = params.stringOrNull("conversationId")
    val language = params.stringOrNull("language")
    val localDate = params.stringOrNull("localDate")
    val timezone = params.stringOrNull("timezone")
    val daySessionId = params.stringOrNull("daySessionId")
    // Specific Conversation names its conversation; Full-Day names its day and the server
    // creates the day's conversations lazily.
    val target =
      when (mode) {
        RecordingMode.SPECIFIC -> conversationId != null && daySessionId == null
        RecordingMode.FULL_DAY_HYBRID -> daySessionId != null && conversationId == null
        null -> false
      }
    if (
      mode == null ||
        !target ||
        streamId == null ||
        language == null ||
        localDate == null ||
        timezone == null
    ) {
      promise.reject("invalid_params", "missing start parameters")
      return
    }
    val activity = reactContext.currentActivity
    val resumed =
      (activity as? androidx.lifecycle.LifecycleOwner)
        ?.lifecycle
        ?.currentState
        ?.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED) == true
    if (!resumed) {
      // Microphone capture may only start from a visible, user-initiated state: the activity
      // must be resumed (in the foreground), not merely alive in the background.
      promise.reject("not_in_foreground", "capture can only start while the app is visible")
      return
    }
    val start =
      StartParams(
        mode,
        streamId,
        conversationId,
        language,
        localDate,
        timezone,
        params.stringOrNull("title"),
        daySessionId,
      )
    engine.start(start, promise.completer())
  }

  override fun pauseCapture(promise: Promise) = engine.pause(promise.completer())

  override fun resumeCapture(promise: Promise) = engine.resume(promise.completer())

  override fun stopCapture(promise: Promise) = engine.stop(promise.completer())

  override fun requestNewConversation(promise: Promise) =
    engine.requestNewConversation(promise.completer())

  override fun updateAuthToken(token: String, promise: Promise) {
    // Memory only (BridgeTokenProvider); never persisted or logged.
    engine.onTokenFromJs(token)
    promise.resolve(null)
  }

  // --- events ---------------------------------------------------------------------------------

  override fun addListener(eventName: String) {
    jsListeners++
  }

  override fun removeListeners(count: Double) {
    jsListeners = maxOf(0, jsListeners - count.toInt())
  }

  override fun onStatus(status: EngineStatus) = send(STATE_EVENT, status.toMap())

  override fun onEvent(event: EngineEvent) = send(STREAM_EVENT, event.toMap())

  private fun send(name: String, payload: Map<String, Any?>) {
    if (jsListeners == 0 || !reactContext.hasActiveReactInstance()) return
    reactContext
      .getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java)
      .emit(name, Arguments.makeNativeMap(payload))
  }

  private fun isDebuggable(): Boolean =
    (reactContext.applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0

  companion object {
    const val STATE_EVENT = "InaiEngineState"
    const val STREAM_EVENT = "InaiStreamEvent"
    private const val PERMISSION_REQUEST = 4102
    /** Placeholders until T4.1 sets them from provider evidence and measurement. */
    const val PROVISIONAL_CHUNK_MS = 200
    const val PROVISIONAL_PRE_ROLL_MS = 300
    /** Replay window (A8): placeholder until reconnect measurements set it. */
    const val PROVISIONAL_REPLAY_WINDOW_MS = 30_000
  }
}

private fun ReadableMap.stringOrNull(key: String): String? =
  if (hasKey(key) && !isNull(key)) getString(key)?.takeIf { it.isNotBlank() } else null

private fun Promise.completer(): (Throwable?) -> Unit = { error ->
  if (error == null) resolve(null)
  else reject(error.message ?: "engine_error", error.message ?: "engine_error")
}
