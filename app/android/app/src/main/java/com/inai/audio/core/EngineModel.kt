package com.inai.audio.core

/**
 * Engine state shared with JavaScript (mirrors app/src/native/engineTypes.ts). Pure Kotlin, no
 * Android dependencies, so it is unit-testable on the JVM. No type here carries audio.
 */

enum class CaptureState(val wire: String) {
  IDLE("idle"),
  STARTING("starting"),
  CAPTURING("capturing"),
  PAUSED("paused"),
  INTERRUPTED("interrupted"),
  STOPPING("stopping"),
  STOPPED("stopped"),
  FAILED("failed"),
}

enum class Connectivity(val wire: String) {
  CONNECTING("connecting"),
  CONNECTED("connected"),
  RECONNECTING("reconnecting"),
  OFFLINE("offline"),
}

enum class InterruptionReason(val wire: String) {
  OS_INTERRUPTION("os_interruption"),
  PERMISSION_REVOKED("permission_revoked"),
  ROUTE_CHANGE("route_change"),
  AUDIO_FOCUS_LOST("audio_focus_lost"),
  PROCESS_TERMINATED("process_terminated"),
  AUTH_EXPIRED("auth_expired"),
  STREAM_EXPIRED("stream_expired"),
  STREAM_ENDED("stream_ended"),
  STREAM_ALREADY_ACTIVE("stream_already_active"),
  CONSENT_REQUIRED("consent_required"),
  NETWORK_LOSS("network_loss"),
}

/** Gap reasons accepted by the backend's `capture.gap` message. */
enum class GapReason(val wire: String) {
  OS_INTERRUPTION("os_interruption"),
  NETWORK_LOSS("network_loss"),
  PERMISSION_REVOKED("permission_revoked"),
  ROUTE_CHANGE("route_change"),
  PROCESS_TERMINATED("process_terminated"),
  AUTH_EXPIRED("auth_expired"),
  UNKNOWN("unknown"),
}

enum class RecordingMode(val wire: String) {
  SPECIFIC("specific"),
  FULL_DAY_HYBRID("full_day_hybrid");

  companion object {
    fun parse(value: String?): RecordingMode? = entries.firstOrNull { it.wire == value }
  }
}

data class StartParams(
  val mode: RecordingMode,
  val streamId: String,
  /** Specific Conversation only; Full-Day segments are created by the server. */
  val conversationId: String?,
  val language: String,
  val localDate: String,
  val timezone: String,
  val title: String?,
  /** Full-Day only: the day created with POST /v1/day-sessions. */
  val daySessionId: String? = null,
)

data class EngineStatus(
  val captureState: CaptureState = CaptureState.IDLE,
  val connectivity: Connectivity = Connectivity.OFFLINE,
  val streamId: String? = null,
  val conversationId: String? = null,
  val mode: RecordingMode? = null,
  val interruption: InterruptionReason? = null,
  val resumeRequiresUserAction: Boolean = false,
) {
  fun toMap(): Map<String, Any?> =
    mapOf(
      "captureState" to captureState.wire,
      "connectivity" to connectivity.wire,
      "streamId" to streamId,
      "conversationId" to conversationId,
      "mode" to mode?.wire,
      "interruption" to interruption?.wire,
      "resumeRequiresUserAction" to resumeRequiresUserAction,
    )
}

/** Events forwarded to JS on the `InaiStreamEvent` channel. */
sealed class EngineEvent {
  abstract fun toMap(): Map<String, Any?>

  data class GapOpened(
    val streamId: String,
    val clientGapId: String,
    val reason: GapReason,
    val startedAtIso: String,
  ) : EngineEvent() {
    override fun toMap() =
      mapOf(
        "type" to "gap.opened",
        "streamId" to streamId,
        "clientGapId" to clientGapId,
        "reason" to reason.wire,
        "startedAt" to startedAtIso,
      )
  }

  data class GapClosed(val streamId: String, val clientGapId: String, val endedAtIso: String) :
    EngineEvent() {
    override fun toMap() =
      mapOf(
        "type" to "gap.closed",
        "streamId" to streamId,
        "clientGapId" to clientGapId,
        "endedAt" to endedAtIso,
      )
  }

  data class Warning(val streamId: String, val code: String) : EngineEvent() {
    override fun toMap() = mapOf("type" to "stream.warning", "streamId" to streamId, "code" to code)
  }

  data class ConnectivityChanged(val status: Connectivity) : EngineEvent() {
    override fun toMap() = mapOf("type" to "connectivity", "status" to status.wire)
  }

  /** Provisional text: forwarded for display, never persisted or announced. */
  data class Partial(val streamId: String, val text: String) : EngineEvent() {
    override fun toMap() = mapOf("type" to "transcript.partial", "streamId" to streamId, "text" to text)
  }

  /** Confirmed text, already persisted by the server under [TranscriptFinal.messageId]. */
  data class Final(val final: TranscriptFinal) : EngineEvent() {
    override fun toMap() =
      mapOf(
        "type" to "transcript.final",
        "streamId" to final.streamId,
        "messageId" to final.messageId,
        "conversationId" to final.conversationId,
        "text" to final.text,
        "startedAt" to final.startedAt,
        "endedAt" to final.endedAt,
        "timestampSource" to final.timestampSource,
      )
  }

  /** The engine needs a fresh Firebase ID token; JS answers with `updateAuthToken`. */
  data object TokenRequired : EngineEvent() {
    override fun toMap() = mapOf("type" to "auth.token_required")
  }

  /** Full-Day: the server opened the next conversation of the day. */
  data class SegmentOpened(val streamId: String, val conversationId: String, val source: String) :
    EngineEvent() {
    override fun toMap() =
      mapOf(
        "type" to "segment.opened",
        "streamId" to streamId,
        "conversationId" to conversationId,
        "source" to source,
      )
  }
}
