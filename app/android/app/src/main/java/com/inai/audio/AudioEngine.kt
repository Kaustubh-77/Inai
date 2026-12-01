package com.inai.audio

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioRecordingConfiguration
import android.media.MediaRecorder
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import androidx.core.content.ContextCompat
import com.inai.audio.core.AudioChunk
import com.inai.audio.core.AudioFormatSpec
import com.inai.audio.core.CaptureState
import com.inai.audio.core.CaptureStateMachine
import com.inai.audio.core.Chunker
import com.inai.audio.core.ClientGap
import com.inai.audio.core.Connectivity
import com.inai.audio.core.EnergyVad
import com.inai.audio.core.EngineEvent
import com.inai.audio.core.EngineStatus
import com.inai.audio.core.GapReason
import com.inai.audio.core.InterruptionReason
import com.inai.audio.core.RecordingMode
import com.inai.audio.core.SegmentDetector
import com.inai.audio.core.StartParams
import com.inai.audio.core.StreamClient
import com.inai.audio.core.StreamClientConfig
import com.inai.audio.core.StreamClientListener
import com.inai.audio.core.StreamSession
import com.inai.audio.core.TerminalReason
import com.inai.audio.core.TranscriptFinal
import com.inai.audio.core.VoiceActivityDetector
import com.inai.audio.transport.ExecutorScheduler
import com.inai.audio.transport.OkHttpTransport
import java.util.UUID
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.Executors

data class EngineConfig(
  val streamUrl: String,
  val format: AudioFormatSpec,
  /** Provisional until T4.1 measures it against provider requirements. */
  val chunkDurationMs: Int,
  /** Full-Day pre-roll before speech (A7). Provisional until T4.1. */
  val preRollMs: Int,
  /** In-memory replay window (A8). Provisional until measured. */
  val replayWindowMs: Int,
)

interface EngineListener {
  fun onStatus(status: EngineStatus)

  fun onEvent(event: EngineEvent)
}

/**
 * Process-wide native audio engine. It owns the authoritative capture state and keeps running in
 * the foreground service while JavaScript is suspended or absent.
 *
 * Pipeline: AudioRecord -> VAD -> Chunker -> [StreamClient] (bounded in-memory replay window,
 * WebSocket transport). Audio is never written to disk and never sent to JS; JS receives state,
 * gap and transcript events only.
 *
 * All state changes run on a single engine thread; the capture loop runs on its own thread and
 * the stream client on its own scheduler.
 */
class AudioEngine private constructor(private val context: Context) {
  private val engineThread = Executors.newSingleThreadExecutor { r -> Thread(r, "inai-engine") }
  private val mainHandler = Handler(Looper.getMainLooper())
  private val listeners = CopyOnWriteArraySet<EngineListener>()
  private val machine = CaptureStateMachine()
  private val markers = CaptureMarkerStore(context)
  private val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
  private val scheduler = ExecutorScheduler()
  private val network = NetworkMonitor(context) { client?.onNetworkAvailable() }

  @Volatile var status: EngineStatus = EngineStatus()
    private set

  @Volatile private var config: EngineConfig? = null
  private var params: StartParams? = null
  @Volatile private var client: StreamClient? = null

  /**
   * Token source for the stream. Owned by the engine so it outlives JS reloads; the bridge module
   * installs [jsTokenRequester] while JS is attached. The native Firebase provider replaces this
   * when a Firebase project exists.
   */
  @Volatile var jsTokenRequester: (() -> Boolean)? = null
  val tokenProvider = BridgeTokenProvider({ jsTokenRequester?.invoke() ?: false })

  // Capture timing: offsets are relative to the stream anchor on the monotonic clock.
  private var anchorElapsedMs = 0L
  // Recording service lifecycle (engine thread only): a start was requested and not yet
  // confirmed, and whether the service has called startForeground().
  private var servicePending = false
  private var serviceForeground = false
  private var recorder: AudioRecord? = null
  private var captureThread: Thread? = null
  @Volatile private var capturing = false
  private var openGap: ClientGap? = null
  private var recordingCallback: AudioManager.AudioRecordingCallback? = null
  private var deviceCallback: AudioDeviceCallback? = null

  /** Previous capture killed with the process (metadata only). */
  @Volatile var pendingTermination: CaptureMarkerStore.Marker? = null
    private set

  init {
    // A marker left by a previous process means capture ended without a stop. The server
    // expires that stream after the grace window and records the gap; the UI shows it here.
    val marker = markers.read()
    if (marker != null) {
      status =
        EngineStatus(
          captureState = CaptureState.FAILED,
          streamId = marker.streamId,
          interruption = InterruptionReason.PROCESS_TERMINATED,
          resumeRequiresUserAction = true,
        )
      pendingTermination = marker
      markers.clear()
    }
  }

  fun addListener(listener: EngineListener) {
    listeners.add(listener)
  }

  fun removeListener(listener: EngineListener) {
    listeners.remove(listener)
  }

  fun hasMicrophonePermission(): Boolean =
    ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) ==
      PackageManager.PERMISSION_GRANTED

  fun configure(newConfig: EngineConfig) {
    engineThread.execute {
      if (machine.isRunning) {
        Log.w(TAG, "configure ignored while capture is running")
        return@execute
      }
      config = newConfig
    }
  }

  /** A token pushed by JS; wakes a stream that was waiting for one. */
  fun onTokenFromJs(token: String) {
    tokenProvider.offer(token)
    client?.onTokenUpdated(token)
  }

  // --- commands --------------------------------------------------------------------------------

  fun start(newParams: StartParams, done: (Throwable?) -> Unit) =
    engineThread.execute {
      val cfg = config
      val tokens = tokenProvider
      when {
        cfg == null -> done(IllegalStateException("engine_not_configured"))
        !hasMicrophonePermission() -> done(SecurityException("permission_denied"))
        machine.isRunning -> done(IllegalStateException("capture_already_running"))
        !machine.move(CaptureState.STARTING) -> done(IllegalStateException("invalid_state"))
        else -> {
          params = newParams
          pendingTermination = null
          anchorElapsedMs = SystemClock.elapsedRealtime()
          val anchorUtcMs = System.currentTimeMillis()
          publish(
            EngineStatus(
              captureState = CaptureState.STARTING,
              connectivity = Connectivity.CONNECTING,
              streamId = newParams.streamId,
              conversationId = newParams.conversationId,
              mode = newParams.mode,
            )
          )
          markers.write(newParams.streamId, anchorUtcMs)
          val stream =
            StreamClient(
              StreamClientConfig(
                url = cfg.streamUrl,
                replayBytes = cfg.format.bytesFor(cfg.replayWindowMs),
              ),
              scheduler,
              { OkHttpTransport() },
              tokens,
              ClientEvents(),
            )
          client = stream
          stream.start(
            StreamSession(
              streamId = newParams.streamId,
              conversationId = newParams.conversationId,
              localDate = newParams.localDate,
              timezone = newParams.timezone,
              title = newParams.title,
              language = newParams.language,
              audioFormat = cfg.format.id,
              anchorUtcMs = anchorUtcMs,
              daySessionId = newParams.daySessionId,
            )
          )
          network.start()
          // Started from a visible, user-initiated action (the JS Start button), as Android's
          // while-in-use microphone rules require. The service calls back into onServiceReady.
          servicePending = true
          ContextCompat.startForegroundService(
            context,
            Intent(context, RecordingService::class.java).setAction(RecordingService.ACTION_START),
          )
          done(null)
        }
      }
    }

  internal fun onServiceReady() =
    engineThread.execute {
      // The service has called startForeground(), so it may now be stopped safely.
      serviceForeground = true
      when {
        machine.state == CaptureState.STARTING ->
          if (openRecorder()) {
            machine.move(CaptureState.CAPTURING)
            publish(status.copy(captureState = CaptureState.CAPTURING))
            RecordingService.update(context, paused = false)
          } else {
            fail(InterruptionReason.OS_INTERRUPTION)
          }
        machine.isRunning -> Unit // a later start of the same service: keep it
        // Capture failed or stopped while the service start was pending (for example a stream
        // refused at once): the deferred stop happens now that startForeground() was called.
        else -> stopRecordingService()
      }
    }

  /** The foreground service could not start (for example a background-start restriction). */
  internal fun onServiceFailed() =
    engineThread.execute {
      // The service stops itself in this case.
      serviceForeground = false
      servicePending = false
      if (machine.state == CaptureState.STARTING) fail(InterruptionReason.OS_INTERRUPTION)
    }

  /**
   * Stops the recording service, but never before it has called startForeground(): Android
   * kills the app (ForegroundServiceDidNotStartInTimeException) if a service started with
   * startForegroundService() is stopped first. A pending start is stopped in [onServiceReady].
   * Engine thread only.
   */
  private fun stopRecordingService() {
    if (servicePending && !serviceForeground) return
    servicePending = false
    serviceForeground = false
    context.stopService(Intent(context, RecordingService::class.java))
  }

  fun pause(done: (Throwable?) -> Unit) =
    engineThread.execute {
      if (!machine.move(CaptureState.PAUSED)) {
        done(IllegalStateException("not_capturing"))
        return@execute
      }
      // A user pause releases the microphone and is not a capture gap.
      closeRecorder()
      client?.pause()
      publish(status.copy(captureState = CaptureState.PAUSED))
      RecordingService.update(context, paused = true)
      done(null)
    }

  fun resume(done: (Throwable?) -> Unit) =
    engineThread.execute {
      val from = machine.state
      if (from != CaptureState.PAUSED && from != CaptureState.INTERRUPTED) {
        done(IllegalStateException("not_paused"))
        return@execute
      }
      if (!hasMicrophonePermission()) {
        done(SecurityException("permission_denied"))
        return@execute
      }
      if (recorder == null && !openRecorder()) {
        done(IllegalStateException("microphone_unavailable"))
        return@execute
      }
      machine.move(CaptureState.CAPTURING)
      closeGap()
      client?.resume()
      publish(
        status.copy(
          captureState = CaptureState.CAPTURING,
          interruption = null,
          resumeRequiresUserAction = false,
        )
      )
      RecordingService.update(context, paused = false)
      done(null)
    }

  fun stop(done: (Throwable?) -> Unit) =
    engineThread.execute {
      if (machine.state == CaptureState.STOPPED || machine.state == CaptureState.IDLE) {
        done(null)
        return@execute
      }
      if (machine.state == CaptureState.STOPPING) {
        done(null)
        return@execute
      }
      machine.move(CaptureState.STOPPING)
      publish(status.copy(captureState = CaptureState.STOPPING))
      closeRecorder()
      closeGap()
      val stream = client
      if (stream == null) {
        finishStopped()
        done(null)
        return@execute
      }
      // Send what is still buffered, then end the stream; bounded by the drain timeout.
      stream.finish { reason ->
        engineThread.execute {
          if (reason == TerminalReason.DRAIN_TIMEOUT) {
            // The server will expire the stream after its grace window; the user is told.
            emit(EngineEvent.Warning(params?.streamId ?: "", "stop_not_confirmed"))
          }
          finishStopped()
          done(null)
        }
      }
    }

  private fun finishStopped() {
    client = null
    network.stop()
    tokenProvider.clear()
    markers.clear()
    stopRecordingService()
    machine.move(CaptureState.STOPPED)
    publish(
      status.copy(
        captureState = CaptureState.STOPPED,
        connectivity = Connectivity.OFFLINE,
        interruption = null,
        resumeRequiresUserAction = false,
      )
    )
    params = null
  }

  fun requestNewConversation(done: (Throwable?) -> Unit) =
    engineThread.execute {
      if (params?.mode != RecordingMode.FULL_DAY_HYBRID || !machine.isRunning) {
        done(IllegalStateException("not_full_day_recording"))
        return@execute
      }
      // Manual boundary at the current capture position; the server opens the next
      // conversation on the next speech (no empty conversations).
      client?.requestBoundary(manual = true, atOffsetMs = captureOffsetNow())
      done(null)
    }

  // --- stream client events (arrive on the transport scheduler) ---------------------------------

  private inner class ClientEvents : StreamClientListener {
    override fun onConnectivity(status: Connectivity) =
      engineThread.execute {
        if (machine.isRunning || machine.state == CaptureState.STOPPING) {
          publish(this@AudioEngine.status.copy(connectivity = status))
        }
      }

    override fun onPartial(streamId: String, text: String) = emit(EngineEvent.Partial(streamId, text))

    override fun onFinal(final: TranscriptFinal) = emit(EngineEvent.Final(final))

    override fun onWarning(streamId: String, code: String) = emit(EngineEvent.Warning(streamId, code))

    override fun onGapOpened(streamId: String, gap: ClientGap) =
      emit(EngineEvent.GapOpened(streamId, gap.clientGapId, gap.reason, offsetIso(gap.startOffsetMs)))

    override fun onGapClosed(streamId: String, gap: ClientGap) =
      emit(EngineEvent.GapClosed(streamId, gap.clientGapId, offsetIso(gap.endOffsetMs ?: gap.startOffsetMs)))

    /** Only while capture still runs under the user's original action (A11). */
    override fun onExpired(streamId: String): Boolean = machine.isRunning

    override fun onStreamReplaced(oldStreamId: String, newStreamId: String) =
      engineThread.execute {
        params = params?.copy(streamId = newStreamId)
        markers.write(newStreamId, System.currentTimeMillis())
        // Visible to the user: the interruption and the new stream.
        emit(EngineEvent.Warning(newStreamId, "stream_restarted"))
        publish(status.copy(streamId = newStreamId))
      }

    override fun onTerminal(streamId: String, reason: TerminalReason) =
      engineThread.execute {
        if (machine.state == CaptureState.STOPPING || reason == TerminalReason.ENDED) return@execute
        val interruption =
          when (reason) {
            TerminalReason.ENDED_REMOTELY -> InterruptionReason.STREAM_ENDED
            TerminalReason.ALREADY_ACTIVE -> InterruptionReason.STREAM_ALREADY_ACTIVE
            TerminalReason.EXPIRED -> InterruptionReason.STREAM_EXPIRED
            TerminalReason.AUTH_FAILED -> InterruptionReason.AUTH_EXPIRED
            TerminalReason.CONSENT_REQUIRED -> {
              // JS asks the server again and shows the notices.
              emit(EngineEvent.Warning(streamId, "consent_required"))
              InterruptionReason.CONSENT_REQUIRED
            }
            else -> {
              emit(EngineEvent.Warning(streamId, reason.name.lowercase()))
              InterruptionReason.NETWORK_LOSS
            }
          }
        // The stream cannot continue: stop capture. It is never restarted automatically after
        // a remote end, a rejection or an explicit stop.
        client = null
        fail(interruption)
      }

    override fun onConversation(streamId: String, conversationId: String) =
      engineThread.execute {
        if (status.conversationId != conversationId) publish(status.copy(conversationId = conversationId))
      }

    override fun onSegmentOpened(streamId: String, conversationId: String, source: String) =
      engineThread.execute {
        publish(status.copy(conversationId = conversationId))
        emit(EngineEvent.SegmentOpened(streamId, conversationId, source))
      }
  }

  private fun offsetIso(offsetMs: Long): String {
    // Wall time of a capture offset: anchor wall time plus the monotonic offset.
    val anchorWall = System.currentTimeMillis() - (SystemClock.elapsedRealtime() - anchorElapsedMs)
    return isoAt(anchorWall + offsetMs)
  }

  private fun captureOffsetNow(): Long = SystemClock.elapsedRealtime() - anchorElapsedMs

  // --- capture ---------------------------------------------------------------------------------

  @SuppressLint("MissingPermission") // checked in start()/resume() via hasMicrophonePermission()
  private fun openRecorder(): Boolean {
    val cfg = config ?: return false
    val current = params ?: return false
    if (!hasMicrophonePermission()) return false
    val rate = cfg.format.sampleRateHz
    val minBuffer =
      AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
    if (minBuffer <= 0) {
      Log.w(TAG, "sample rate not supported by device")
      return false
    }
    val frameSamples = cfg.format.samplesFor(FRAME_MS)
    val record =
      try {
        AudioRecord(
          MediaRecorder.AudioSource.VOICE_RECOGNITION,
          rate,
          AudioFormat.CHANNEL_IN_MONO,
          AudioFormat.ENCODING_PCM_16BIT,
          maxOf(minBuffer, frameSamples * 2 * 4),
        )
      } catch (e: RuntimeException) {
        Log.w(TAG, "AudioRecord creation failed: ${e.javaClass.simpleName}")
        return false
      }
    if (record.state != AudioRecord.STATE_INITIALIZED) {
      record.release()
      return false
    }
    try {
      record.startRecording()
    } catch (e: IllegalStateException) {
      record.release()
      return false
    }
    if (record.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
      record.release()
      return false
    }
    recorder = record
    registerCallbacks(record)
    val vad: VoiceActivityDetector = EnergyVad()
    val stream = client
    val chunker =
      Chunker(
        cfg.format,
        cfg.chunkDurationMs,
        gated = current.mode == RecordingMode.FULL_DAY_HYBRID,
        preRollMs = cfg.preRollMs,
      ) { chunk -> stream?.enqueue(chunk) }
    // Full-Day boundaries come from VAD over every frame (before gating). A fresh detector per
    // recorder means silence across a pause or interruption never proposes a boundary.
    val segments = if (current.mode == RecordingMode.FULL_DAY_HYBRID) SegmentDetector() else null
    // Offsets continue on the monotonic clock across pauses, so pauses map to real time.
    val segmentBaseMs = captureOffsetNow()
    capturing = true
    captureThread =
      Thread({ captureLoop(record, vad, chunker, segments, frameSamples, rate, segmentBaseMs) }, "inai-capture")
        .apply {
          priority = Thread.MAX_PRIORITY
          start()
        }
    return true
  }

  private fun captureLoop(
    record: AudioRecord,
    vad: VoiceActivityDetector,
    chunker: Chunker,
    segments: SegmentDetector?,
    frameSamples: Int,
    rate: Int,
    segmentBaseMs: Long,
  ) {
    val frame = ShortArray(frameSamples)
    var samplesRead = 0L
    var lastMarker = 0L
    // Debuggable builds only: aggregate input level and VAD decisions, for emulator and device
    // diagnosis (is the microphone delivering signal, and does the VAD see speech?). Numbers
    // only; never audio content. Release builds never create it.
    val levelProbe =
      if ((context.applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0)
        LevelProbe()
      else null
    while (capturing) {
      val n = record.read(frame, 0, frameSamples)
      if (n < 0) {
        // ERROR_DEAD_OBJECT / ERROR_INVALID_OPERATION: the OS took the microphone away.
        Log.w(TAG, "AudioRecord read error $n")
        engineThread.execute { onCaptureLost(InterruptionReason.OS_INTERRUPTION) }
        break
      }
      if (n == 0) continue
      val offsetMs = segmentBaseMs + samplesRead * 1000L / rate
      samplesRead += n
      val speech = vad.process(frame, n, n * 1000 / rate)
      levelProbe?.add(EnergyVad.frameDbfs(frame, n), speech)
      chunker.addFrame(frame, n, offsetMs, speech)
      if (segments != null) {
        if (status.captureState != CaptureState.CAPTURING) {
          // Silenced by the OS: that silence is a capture gap, not a conversation pause.
          segments.reset()
        } else {
          segments.onFrame(offsetMs, n * 1000 / rate, speech)?.let { at ->
            client?.requestBoundary(manual = false, atOffsetMs = at)
          }
        }
      }
      val now = SystemClock.elapsedRealtime()
      if (now - lastMarker > MARKER_INTERVAL_MS) {
        lastMarker = now
        params?.streamId?.let { markers.write(it, System.currentTimeMillis()) }
      }
    }
    // Frames are reused in place; zero the last one so no audio lingers in memory.
    frame.fill(0)
  }

  private fun closeRecorder() {
    capturing = false
    val record = recorder
    recorder = null
    unregisterCallbacks()
    if (record != null) {
      try {
        record.stop()
      } catch (_: IllegalStateException) {
      }
      record.release()
    }
    captureThread?.join(500)
    captureThread = null
  }

  private fun onCaptureLost(reason: InterruptionReason) {
    if (machine.state != CaptureState.CAPTURING) return
    closeRecorder()
    machine.move(CaptureState.INTERRUPTED)
    openGap(reason.toGapReason())
    publish(
      status.copy(
        captureState = CaptureState.INTERRUPTED,
        interruption = reason,
        // Re-opening the microphone after the OS revoked it needs a user action.
        resumeRequiresUserAction = true,
      )
    )
    RecordingService.update(context, paused = true)
  }

  private fun fail(reason: InterruptionReason) {
    closeRecorder()
    closeGap()
    client?.abort()
    client = null
    network.stop()
    tokenProvider.clear()
    if (!machine.move(CaptureState.FAILED)) {
      // From STOPPED/IDLE a late failure only updates what the user sees.
      Log.w(TAG, "late failure in ${machine.state}")
    }
    markers.clear()
    stopRecordingService()
    publish(
      status.copy(
        captureState = CaptureState.FAILED,
        connectivity = Connectivity.OFFLINE,
        interruption = reason,
        resumeRequiresUserAction = true,
      )
    )
  }

  // --- interruptions ---------------------------------------------------------------------------

  private fun registerCallbacks(record: AudioRecord) {
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
      val sessionId = record.audioSessionId
      val callback =
        object : AudioManager.AudioRecordingCallback() {
          override fun onRecordingConfigChanged(configs: MutableList<AudioRecordingConfiguration>) {
            val mine = configs.firstOrNull { it.clientAudioSessionId == sessionId } ?: return
            engineThread.execute { onSilencedChanged(mine.isClientSilenced) }
          }
        }
      audioManager.registerAudioRecordingCallback(callback, mainHandler)
      recordingCallback = callback
    }
    val devices =
      object : AudioDeviceCallback() {
        override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>) = routeChanged(added)

        override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>) = routeChanged(removed)
      }
    audioManager.registerAudioDeviceCallback(devices, mainHandler)
    deviceCallback = devices
  }

  private var ignoreInitialDeviceCallback = true

  private fun routeChanged(devices: Array<out AudioDeviceInfo>) {
    if (devices.none { it.isSource }) return
    if (ignoreInitialDeviceCallback) {
      // Registration reports the current devices once; that is not a change.
      ignoreInitialDeviceCallback = false
      return
    }
    val stream = params?.streamId ?: return
    emit(EngineEvent.Warning(stream, "route_change"))
  }

  private fun unregisterCallbacks() {
    recordingCallback?.let { audioManager.unregisterAudioRecordingCallback(it) }
    recordingCallback = null
    deviceCallback?.let { audioManager.unregisterAudioDeviceCallback(it) }
    deviceCallback = null
    ignoreInitialDeviceCallback = true
  }

  /**
   * Android silences a recording client when a higher-priority client (for example a phone call)
   * takes the microphone. Silenced audio is not captured speech, so it is an interruption with a
   * gap; capture resumes automatically when the OS un-silences the client.
   */
  private fun onSilencedChanged(silenced: Boolean) {
    if (silenced && machine.state == CaptureState.CAPTURING) {
      machine.move(CaptureState.INTERRUPTED)
      openGap(GapReason.OS_INTERRUPTION)
      publish(
        status.copy(
          captureState = CaptureState.INTERRUPTED,
          interruption = InterruptionReason.OS_INTERRUPTION,
          resumeRequiresUserAction = false,
        )
      )
    } else if (!silenced && machine.state == CaptureState.INTERRUPTED && recorder != null) {
      machine.move(CaptureState.CAPTURING)
      closeGap()
      publish(status.copy(captureState = CaptureState.CAPTURING, interruption = null))
    }
  }

  /** Opens a client-detected capture gap: shown in the UI and reported to the server. */
  private fun openGap(reason: GapReason) {
    val stream = params?.streamId ?: return
    if (openGap != null) return
    val gap = ClientGap(UUID.randomUUID().toString(), reason, captureOffsetNow(), null)
    openGap = gap
    client?.reportGap(gap)
    emit(EngineEvent.GapOpened(stream, gap.clientGapId, reason, isoAt(System.currentTimeMillis())))
  }

  private fun closeGap() {
    val stream = params?.streamId ?: return
    val gap = openGap ?: return
    openGap = null
    val closed = gap.copy(endOffsetMs = maxOf(captureOffsetNow(), gap.startOffsetMs + 1))
    client?.reportGap(closed)
    emit(EngineEvent.GapClosed(stream, gap.clientGapId, isoAt(System.currentTimeMillis())))
  }

  // --- publishing ------------------------------------------------------------------------------

  private fun publish(next: EngineStatus) {
    status = next
    listeners.forEach { it.onStatus(next) }
  }

  private fun emit(event: EngineEvent) {
    listeners.forEach { it.onEvent(event) }
  }

  companion object {
    private const val TAG = "InaiAudioEngine"
    /** Capture frame size for VAD; independent of the provider chunk size. */
    const val FRAME_MS = 20
    private const val MARKER_INTERVAL_MS = 5_000L

    // Holds only the application context, which lives as long as the process: not a leak.
    @SuppressLint("StaticFieldLeak")
    @Volatile
    private var instance: AudioEngine? = null

    fun get(context: Context): AudioEngine =
      instance
        ?: synchronized(this) {
          instance ?: AudioEngine(context.applicationContext).also { instance = it }
        }

    fun isoAt(epochMs: Long): String = com.inai.audio.core.Protocol.isoUtc(epochMs)
  }
}

/**
 * Debuggable-build diagnostic (Prompt 16): every [INTERVAL_MS] of capture, logs the loudest
 * frame level and how many frames the VAD classified as speech. Aggregate numbers only; never
 * audio samples or content. Used to tell a silent input (emulator microphone) from a VAD
 * rejection. Only the capture thread touches it.
 */
private class LevelProbe {
  private var maxDbfs = -200.0
  private var frames = 0
  private var speechFrames = 0
  private var windowStart = SystemClock.elapsedRealtime()

  fun add(dbfs: Double, speech: Boolean) {
    if (dbfs > maxDbfs) maxDbfs = dbfs
    frames++
    if (speech) speechFrames++
    val now = SystemClock.elapsedRealtime()
    if (now - windowStart >= INTERVAL_MS) {
      Log.d(
        "InaiAudioLevel",
        "max_dbfs=${"%.1f".format(maxDbfs)} speech_frames=$speechFrames/$frames",
      )
      maxDbfs = -200.0
      frames = 0
      speechFrames = 0
      windowStart = now
    }
  }

  companion object {
    const val INTERVAL_MS = 5_000L
  }
}

private fun InterruptionReason.toGapReason(): GapReason =
  when (this) {
    InterruptionReason.PERMISSION_REVOKED -> GapReason.PERMISSION_REVOKED
    InterruptionReason.ROUTE_CHANGE -> GapReason.ROUTE_CHANGE
    InterruptionReason.PROCESS_TERMINATED -> GapReason.PROCESS_TERMINATED
    InterruptionReason.AUTH_EXPIRED -> GapReason.AUTH_EXPIRED
    InterruptionReason.NETWORK_LOSS -> GapReason.NETWORK_LOSS
    else -> GapReason.OS_INTERRUPTION
  }
