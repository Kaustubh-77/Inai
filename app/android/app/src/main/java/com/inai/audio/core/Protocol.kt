package com.inai.audio.core

import java.nio.ByteBuffer
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.UUID

/**
 * Client side of WebSocket protocol schema 1 (backend `inai_backend/streaming/protocol.py`).
 *
 * Control messages are JSON text frames carrying `schema_version`, `event_id`, `type`,
 * `sent_at`. Each audio chunk is one binary frame:
 * `[4-byte big-endian header length][UTF-8 JSON header][audio payload]`.
 * The token only ever appears inside `stream.auth` / `stream.reauth` bodies.
 */
object Protocol {
  const val SCHEMA_VERSION = 1

  fun isoUtc(epochMs: Long): String =
    SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US)
      .apply { timeZone = TimeZone.getTimeZone("UTC") }
      .format(Date(epochMs))

  private val ISO =
    Regex("""^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})$""")

  /** Parses RFC 3339 timestamps as produced by Python `isoformat()` (fractions of any length). */
  fun parseIsoUtcMs(value: String): Long? {
    val m = ISO.matchEntire(value) ?: return null
    val (y, mo, d, h, mi, s) = m.destructured
    val fraction = m.groupValues[7]
    val zone = m.groupValues[8]
    val cal = java.util.Calendar.getInstance(TimeZone.getTimeZone("UTC"), Locale.US)
    cal.clear()
    cal.set(y.toInt(), mo.toInt() - 1, d.toInt(), h.toInt(), mi.toInt(), s.toInt())
    val millis = if (fraction.isEmpty()) 0 else fraction.padEnd(3, '0').take(3).toInt()
    var epoch = cal.timeInMillis + millis
    if (zone != "Z") {
      val sign = if (zone[0] == '-') -1 else 1
      val offsetMs = (zone.substring(1, 3).toInt() * 60 + zone.substring(4, 6).toInt()) * 60_000L
      epoch -= sign * offsetMs
    }
    return epoch
  }

  /** Envelope for a client control message. Returns (eventId, json). */
  fun control(type: String, nowMs: Long, fields: Map<String, Any?>): Pair<String, String> {
    val eventId = UUID.randomUUID().toString()
    return eventId to controlWithId(type, eventId, nowMs, fields)
  }

  /** Same as [control] with a caller-chosen event id (stable across resends). */
  fun controlWithId(type: String, eventId: String, nowMs: Long, fields: Map<String, Any?>): String {
    val body = LinkedHashMap<String, Any?>()
    body["schema_version"] = SCHEMA_VERSION
    body["event_id"] = eventId
    body["type"] = type
    body["sent_at"] = isoUtc(nowMs)
    body.putAll(fields)
    return Json.encode(body)
  }

  fun encodeChunkFrame(streamId: String, chunk: AudioChunk): ByteArray {
    val header =
      Json.encode(
          linkedMapOf(
            "schema_version" to SCHEMA_VERSION,
            "type" to "audio.chunk",
            "stream_id" to streamId,
            "seq" to chunk.seq,
            "capture_offset_ms" to chunk.captureOffsetMs,
            "duration_ms" to chunk.durationMs,
            "vad_speech" to chunk.vadSpeech,
          )
        )
        .toByteArray(Charsets.UTF_8)
    return ByteBuffer.allocate(4 + header.size + chunk.pcm.size)
      .putInt(header.size)
      .put(header)
      .put(chunk.pcm)
      .array()
  }
}

/** Server close reasons, as sent in `stream.closed.code` (backend `close_reason`). */
enum class CloseReason(val wire: String, val closeCode: Int?) {
  PROTOCOL_ERROR("protocol_error", 4000),
  AUTH_FAILED("auth_failed", 4001),
  AUTH_EXPIRED("auth_expired", 4002),
  STREAM_NOT_FOUND("stream_not_found", 4004),
  STREAM_ALREADY_ACTIVE("stream_already_active", 4009),
  STREAM_EXPIRED("stream_expired", 4010),
  STREAM_ENDED("stream_ended", 4011),
  TRANSPORT_REPLACED("transport_replaced", 4012),
  SCHEMA_UNSUPPORTED("schema_unsupported", 4013),
  LANGUAGE_UNAVAILABLE("language_unavailable", 4014),
  PROVIDER_UNAVAILABLE("provider_unavailable", 4015),
  INVALID_CONVERSATION("invalid_conversation", 4016),
  /** A new recording needs acknowledgement of the current notices (terminal, not retried). */
  CONSENT_REQUIRED("consent_required", 4017),
  RATE_LIMITED("rate_limited", 4029),
  SERVER_ERROR("server_error", 4500),
  /** Abnormal closure or network failure without a server reason. */
  CONNECTION_LOST("connection_lost", null);

  companion object {
    fun fromWire(code: String?): CloseReason? = entries.firstOrNull { it.wire == code }

    fun fromCloseCode(code: Int): CloseReason =
      if (code == 4003) AUTH_FAILED
      else entries.firstOrNull { it.closeCode == code } ?: CONNECTION_LOST
  }
}

/** Parsed server message. Unknown types are ignored by the client (forward compatibility). */
sealed class ServerMessage {
  data class AuthOk(val expiresAtMs: Long?) : ServerMessage()

  /** Start/resume reply (has [streamStatus]), chunk ack, or control reply (has [inReplyTo]). */
  data class Ack(
    val lastAcceptedSequence: Long?,
    val streamStatus: String?,
    val inReplyTo: String?,
    val conversationId: String?,
  ) : ServerMessage()

  data class Partial(val text: String) : ServerMessage()

  data class Final(
    val messageId: String,
    val conversationId: String,
    val text: String,
    val startedAt: String,
    val endedAt: String,
    val timestampSource: String,
  ) : ServerMessage()

  data class Warning(val code: String, val expectedSeq: Long?) : ServerMessage()

  data class SegmentOpened(val conversationId: String, val source: String) : ServerMessage()

  data class Closed(val reason: CloseReason?, val rawCode: String?) : ServerMessage()

  data object Unknown : ServerMessage()

  companion object {
    fun parse(text: String): ServerMessage {
      val obj =
        try {
          Json.parse(text) as? Map<*, *>
        } catch (_: Json.ParseException) {
          null
        } ?: return Unknown
      @Suppress("UNCHECKED_CAST") val m = obj as Map<String, Any?>
      if (m.long("schema_version") != Protocol.SCHEMA_VERSION.toLong()) return Unknown
      return when (m.str("type")) {
        "stream.auth.ok" -> AuthOk(m.str("expires_at")?.let { Protocol.parseIsoUtcMs(it) })
        "audio.ack" ->
          Ack(m.long("last_accepted_sequence"), m.str("stream_status"), m.str("in_reply_to"), m.str("conversation_id"))
        "transcript.partial" -> m.str("text")?.let { Partial(it) } ?: Unknown
        "transcript.final" -> {
          val id = m.str("message_id")
          val conv = m.str("conversation_id")
          val text = m.str("text")
          val start = m.str("started_at")
          val end = m.str("ended_at")
          val source = m.str("timestamp_source")
          if (id == null || conv == null || text == null || start == null || end == null || source == null) {
            Unknown
          } else {
            Final(id, conv, text, start, end, source)
          }
        }
        "stream.warning" -> m.str("code")?.let { Warning(it, m.long("expected_seq")) } ?: Unknown
        "segment.opened" ->
          m.str("conversation_id")?.let { SegmentOpened(it, m.str("source") ?: "auto_segment") }
            ?: Unknown
        "stream.closed" -> Closed(CloseReason.fromWire(m.str("code")), m.str("code"))
        else -> Unknown
      }
    }
  }
}
