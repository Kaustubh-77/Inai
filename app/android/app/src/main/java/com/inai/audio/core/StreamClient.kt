package com.inai.audio.core

import java.util.UUID
import kotlin.random.Random

// --- platform seams (implemented per platform; the iOS engine mirrors these) --------------------

/** One WebSocket connection attempt. Callbacks may arrive on any thread. */
interface Transport {
  fun connect(url: String, listener: TransportListener)

  fun sendText(text: String): Boolean

  fun sendBinary(bytes: ByteArray): Boolean

  fun close(code: Int, reason: String)
}

interface TransportListener {
  fun onOpen()

  fun onText(text: String)

  fun onClosed(code: Int, reason: String)

  fun onFailure(error: String)
}

fun interface Cancellable {
  fun cancel()
}

/** Serial executor with timers. All client state is touched only from scheduled tasks. */
interface Scheduler {
  fun post(task: () -> Unit)

  fun schedule(delayMs: Long, task: () -> Unit): Cancellable

  /** Wall-clock epoch milliseconds (for `sent_at` and token expiry). */
  fun nowMs(): Long
}

/**
 * Supplies Firebase ID tokens. Implementations: native Firebase SDK (preferred, works while JS
 * is suspended) or a JS bridge fallback. The callback receives null when no token is available.
 */
interface TokenProvider {
  fun requestToken(forceRefresh: Boolean, callback: (String?) -> Unit)
}

// --- client -----------------------------------------------------------------------------------

data class StreamSession(
  val streamId: String,
  /** Specific Conversation target; null in Full-Day mode (segments are created by the server). */
  val conversationId: String?,
  val localDate: String,
  val timezone: String,
  val title: String?,
  val language: String,
  val audioFormat: String,
  /** UTC epoch ms of capture offset 0 (device clock; the server corrects skew). */
  val anchorUtcMs: Long,
  val continuesStreamId: String? = null,
  /** Full-Day: the day this stream records into. */
  val daySessionId: String? = null,
)

/** A Full-Day boundary request; [eventId] is reused on resend so the server applies it once. */
data class SegmentBoundary(val eventId: String, val manual: Boolean, val atOffsetMs: Long)

data class ClientGap(
  val clientGapId: String,
  val reason: GapReason,
  val startOffsetMs: Long,
  val endOffsetMs: Long?,
)

data class TranscriptFinal(
  val streamId: String,
  val messageId: String,
  val conversationId: String,
  val text: String,
  val startedAt: String,
  val endedAt: String,
  val timestampSource: String,
)

/** Why a stream can no longer continue. */
enum class TerminalReason {
  /** The user's stream was ended (by this client's stop, or remotely by the owner). */
  ENDED,
  ENDED_REMOTELY,
  ALREADY_ACTIVE,
  /** Expired and no new stream may start (capture no longer running under the user action). */
  EXPIRED,
  AUTH_FAILED,
  LANGUAGE_UNAVAILABLE,
  INVALID_CONVERSATION,
  CONSENT_REQUIRED,
  UNSUPPORTED_CLIENT,
  NOT_FOUND,
  REPLACED,
  PROTOCOL_ERROR,
  /** Stop requested while the server could not be reached within the drain timeout. */
  DRAIN_TIMEOUT,
}

interface StreamClientListener {
  fun onConnectivity(status: Connectivity)

  fun onPartial(streamId: String, text: String)

  fun onFinal(final: TranscriptFinal)

  fun onWarning(streamId: String, code: String)

  /** A local gap (audio evicted from the replay window before the server accepted it). */
  fun onGapOpened(streamId: String, gap: ClientGap)

  fun onGapClosed(streamId: String, gap: ClientGap)

  /**
   * The stream expired on the server. Return true only while capture is still running under the
   * user's original explicit action; the client then starts a new, visibly separate stream.
   */
  fun onExpired(streamId: String): Boolean

  fun onStreamReplaced(oldStreamId: String, newStreamId: String)

  fun onTerminal(streamId: String, reason: TerminalReason)

  /** The server reported a conversation id (start/resume ack). */
  fun onConversation(streamId: String, conversationId: String) {}

  /** Full-Day: the server opened the next conversation (on its first speech content). */
  fun onSegmentOpened(streamId: String, conversationId: String, source: String) {}
}

data class StreamClientConfig(
  val url: String,
  /** Replay window budget in bytes (A8: set by measurement; passed in). */
  val replayBytes: Int,
  /** Sent-but-unacknowledged chunks allowed on the socket (backpressure). */
  val maxInFlight: Int = 16,
  val backoffBaseMs: Long = 500,
  val backoffMaxMs: Long = 30_000,
  /** Re-authenticate this long before the token expires. */
  val reauthMarginMs: Long = 60_000,
  val drainTimeoutMs: Long = 10_000,
  /** Fresh tokens rejected this many times in a row: give up (user must sign in again). */
  val maxAuthFailures: Int = 3,
)

/**
 * Platform-neutral stream client (design.md sections 8 and 12).
 *
 * Audio lives only in the bounded in-memory [ReplayBuffer]. Sequence numbers are assigned when a
 * chunk enters the buffer and renumbered at every resynchronisation point: the server accepts
 * chunks strictly in order, so every chunk above its last accepted sequence was never accepted
 * and can be renumbered without creating duplicates. Audio evicted before acceptance becomes a
 * client-reported capture gap; text is never invented for it.
 */
class StreamClient(
  private val config: StreamClientConfig,
  private val scheduler: Scheduler,
  private val transportFactory: () -> Transport,
  private val tokens: TokenProvider,
  private val listener: StreamClientListener,
  private val random: Random = Random.Default,
) {
  private enum class Phase { IDLE, CONNECTING, AUTHENTICATING, STARTING, STREAMING, WAITING, CLOSED }

  private var session: StreamSession? = null
  private var phase = Phase.IDLE
  private var generation = 0
  private var transport: Transport? = null

  /** The server has (or may have) created this stream: reconnects use resume. */
  private var startSent = false
  private var startConfirmed = false
  private var retryAsNewStart = false

  private val buffer = ReplayBuffer(config.replayBytes)
  private var nextSeq = 1L
  private var lastAccepted = 0L
  private var lastSent = 0L

  private var wantPaused = false
  private var serverPaused = false
  private var pendingPauseEvent: String? = null

  private val pendingGaps = LinkedHashMap<String, ClientGap>()
  private val gapEvents = HashMap<String, String>() // eventId -> clientGapId
  private var evictionGap: ClientGap? = null
  private var disconnectReason = GapReason.NETWORK_LOSS

  private var token: String? = null
  private var forceTokenRefresh = false
  private var tokenExpiresAtMs: Long? = null
  private var reauthTimer: Cancellable? = null
  private var retryTimer: Cancellable? = null
  private var attempt = 0
  private var authFailures = 0

  private var finishing = false
  private var finishCallback: ((TerminalReason) -> Unit)? = null
  private var drainTimer: Cancellable? = null
  private var endEventSent = false

  val streamId: String?
    get() = session?.streamId

  // --- public API (thread-safe: everything runs on the scheduler) ------------------------------

  fun start(newSession: StreamSession) =
    scheduler.post {
      check(phase == Phase.IDLE) { "already started" }
      session = newSession
      connect()
    }

  /** A chunk from the native chunker. Its sequence number is assigned here. */
  fun enqueue(chunk: AudioChunk) =
    scheduler.post {
      if (phase == Phase.CLOSED || finishing) return@post
      latestCaptureEndMs = maxOf(latestCaptureEndMs, chunk.captureOffsetMs + chunk.durationMs)
      val offset = chunk.captureOffsetMs - offsetShiftMs
      if (offset < 0) return@post // captured before a replacement stream's anchor
      val numbered = AudioChunk(nextSeq++, offset, chunk.durationMs, chunk.vadSpeech, chunk.pcm)
      buffer.add(numbered)?.let { onEvicted(it) }
      pump()
    }

  fun pause() =
    scheduler.post {
      wantPaused = true
      syncPause()
    }

  fun resume() =
    scheduler.post {
      wantPaused = false
      syncPause()
    }

  /**
   * Full-Day boundary at a capture offset: [manual] for "New conversation", otherwise a VAD
   * silence suggestion. Queued and resent until acknowledged, with a stable event id.
   */
  fun requestBoundary(manual: Boolean, atOffsetMs: Long) =
    scheduler.post {
      if (phase == Phase.CLOSED || session?.daySessionId == null) return@post
      val offset = (atOffsetMs - offsetShiftMs).coerceAtLeast(0)
      val boundary = SegmentBoundary(UUID.randomUUID().toString(), manual, offset)
      pendingBoundaries[boundary.eventId] = boundary
      if (phase == Phase.STREAMING) sendBoundary(boundary)
    }

  private val pendingBoundaries = LinkedHashMap<String, SegmentBoundary>()

  private fun sendBoundary(boundary: SegmentBoundary) {
    val s = session!!
    val type = if (boundary.manual) "segment.new" else "segment.suggested"
    val json =
      Protocol.controlWithId(
        type,
        boundary.eventId,
        scheduler.nowMs(),
        mapOf("stream_id" to s.streamId, "at_offset_ms" to boundary.atOffsetMs),
      )
    transport?.sendText(json)
  }

  /** Reports or updates a capture gap (idempotent by [ClientGap.clientGapId]). Offsets use the
   * engine's capture clock; they are rebased if a replacement stream re-anchored. */
  fun reportGap(gap: ClientGap) =
    scheduler.post {
      if (phase == Phase.CLOSED) return@post
      val start = gap.startOffsetMs - offsetShiftMs
      val end = gap.endOffsetMs?.let { it - offsetShiftMs }
      if (end != null && end <= 0) return@post // entirely before this stream's anchor
      val rebased = gap.copy(startOffsetMs = start.coerceAtLeast(0), endOffsetMs = end)
      pendingGaps[gap.clientGapId] = rebased
      if (phase == Phase.STREAMING) sendGap(rebased)
    }

  /** Sends all buffered audio, then ends the stream. Gives up after the drain timeout. */
  fun finish(onDone: (TerminalReason) -> Unit) =
    scheduler.post {
      if (phase == Phase.CLOSED) {
        onDone(TerminalReason.ENDED)
        return@post
      }
      finishing = true
      finishCallback = onDone
      wantPaused = false
      drainTimer = scheduler.schedule(config.drainTimeoutMs) { terminate(TerminalReason.DRAIN_TIMEOUT) }
      if (phase == Phase.WAITING) retryNow()
      maybeSendEnd()
    }

  /** Closes without ending the stream (the server will expire it after the grace window). */
  fun abort() = scheduler.post { closeLocally() }

  /** Network came back: retry immediately instead of waiting for the backoff timer. */
  fun onNetworkAvailable() = scheduler.post { if (phase == Phase.WAITING) retryNow() }

  /** A fresher token is available (for example pushed by the app). */
  fun onTokenUpdated(newToken: String) =
    scheduler.post {
      token = newToken
      if (phase == Phase.WAITING) retryNow()
    }

  // --- connection ------------------------------------------------------------------------------

  private fun connect() {
    phase = Phase.CONNECTING
    listener.onConnectivity(if (attempt == 0 && !startSent) Connectivity.CONNECTING else Connectivity.RECONNECTING)
    val gen = ++generation
    tokens.requestToken(forceRefresh = forceTokenRefresh || authFailures > 0 || tokenExpired()) { fresh ->
      scheduler.post {
        if (gen != generation || phase != Phase.CONNECTING) return@post
        val t = fresh ?: token?.takeUnless { tokenExpired() || forceTokenRefresh }
        forceTokenRefresh = false
        if (t == null) {
          // No token: keep buffering and retry; eviction gaps are attributed to auth.
          disconnectReason = GapReason.AUTH_EXPIRED
          listener.onWarning(session!!.streamId, "auth_token_unavailable")
          scheduleRetry()
          return@post
        }
        token = t
        val socket = transportFactory()
        transport = socket
        socket.connect(config.url, Listener(gen))
      }
    }
  }

  private fun tokenExpired(): Boolean {
    val exp = tokenExpiresAtMs ?: return false
    return scheduler.nowMs() >= exp - config.reauthMarginMs
  }

  private inner class Listener(private val gen: Int) : TransportListener {
    override fun onOpen() = scheduler.post { if (gen == generation) onOpened() }

    override fun onText(text: String) = scheduler.post { if (gen == generation) onMessage(ServerMessage.parse(text)) }

    override fun onClosed(code: Int, reason: String) =
      scheduler.post { if (gen == generation) onDisconnected(CloseReason.fromCloseCode(code)) }

    override fun onFailure(error: String) =
      scheduler.post { if (gen == generation) onDisconnected(CloseReason.CONNECTION_LOST) }
  }

  private fun onOpened() {
    if (phase != Phase.CONNECTING) return
    phase = Phase.AUTHENTICATING
    val (_, auth) = Protocol.control("stream.auth", scheduler.nowMs(), mapOf("token" to token))
    transport?.sendText(auth)
  }

  private fun sendStart() {
    val s = session!!
    phase = Phase.STARTING
    val resume = startSent && !retryAsNewStart
    val fields = LinkedHashMap<String, Any?>()
    fields["stream_id"] = s.streamId
    fields["resume"] = resume
    fields["audio_format"] = s.audioFormat
    if (!resume) {
      fields["language"] = s.language
      fields["anchor_utc_ms"] = s.anchorUtcMs
      if (s.continuesStreamId != null) {
        fields["mode"] = if (s.daySessionId != null) "full_day_hybrid" else "specific"
        fields["continues_stream_id"] = s.continuesStreamId
      } else if (s.daySessionId != null) {
        fields["mode"] = "full_day_hybrid"
        fields["day_session_id"] = s.daySessionId
      } else {
        fields["mode"] = "specific"
        fields["conversation"] =
          linkedMapOf(
            "id" to s.conversationId,
            "local_date" to s.localDate,
            "timezone" to s.timezone,
            "title" to s.title,
          )
      }
    }
    startSent = true
    retryAsNewStart = false
    transport?.sendText(Protocol.control("stream.start", scheduler.nowMs(), fields).second)
  }

  private fun onMessage(message: ServerMessage) {
    val s = session ?: return
    when (message) {
      is ServerMessage.AuthOk -> {
        authFailures = 0
        tokenExpiresAtMs = message.expiresAtMs
        scheduleReauth()
        if (phase == Phase.AUTHENTICATING) sendStart()
      }
      is ServerMessage.Ack -> onAck(message)
      is ServerMessage.Partial -> listener.onPartial(s.streamId, message.text)
      is ServerMessage.Final ->
        listener.onFinal(
          TranscriptFinal(
            s.streamId,
            message.messageId,
            message.conversationId,
            message.text,
            message.startedAt,
            message.endedAt,
            message.timestampSource,
          )
        )
      is ServerMessage.Warning -> onWarning(message)
      is ServerMessage.SegmentOpened ->
        listener.onSegmentOpened(s.streamId, message.conversationId, message.source)
      is ServerMessage.Closed -> onDisconnected(message.reason ?: CloseReason.CONNECTION_LOST)
      ServerMessage.Unknown -> Unit
    }
  }

  private fun onAck(ack: ServerMessage.Ack) {
    val s = session!!
    if (phase == Phase.STARTING && ack.streamStatus != null && ack.inReplyTo == null) {
      // Start or resume confirmed: resynchronise from the server's last accepted sequence.
      startConfirmed = true
      phase = Phase.STREAMING
      attempt = 0
      ack.conversationId?.let { listener.onConversation(s.streamId, it) }
      serverPaused = ack.streamStatus == "paused"
      listener.onConnectivity(Connectivity.CONNECTED)
      resync(ack.lastAcceptedSequence ?: 0)
      closeEvictionGap()
      disconnectReason = GapReason.NETWORK_LOSS
      pendingGaps.values.toList().forEach { sendGap(it) }
      pendingBoundaries.values.toList().forEach { sendBoundary(it) }
      syncPause()
      maybeSendEnd()
      return
    }
    if (ack.inReplyTo != null) {
      pendingBoundaries.remove(ack.inReplyTo)
      gapEvents.remove(ack.inReplyTo)?.let { id ->
        // Keep an open gap pending until its end is known and acknowledged.
        val gap = pendingGaps[id]
        if (gap != null && gap.endOffsetMs != null) pendingGaps.remove(id)
      }
      if (ack.inReplyTo == pendingPauseEvent) {
        pendingPauseEvent = null
        when (ack.streamStatus) {
          "paused" -> serverPaused = true
          "active" -> serverPaused = false
        }
        syncPause()
        pump()
      }
      // The acknowledged gap or control may have been the last thing a stop was waiting for.
      maybeSendEnd()
      return
    }
    val last = ack.lastAcceptedSequence ?: return
    if (last > lastAccepted) {
      lastAccepted = last
      buffer.acknowledge(last)
    }
    pump()
    maybeSendEnd()
  }

  private fun onWarning(warning: ServerMessage.Warning) {
    val s = session!!
    when (warning.code) {
      "sequence_not_contiguous" -> {
        // The server's last accepted is expectedSeq - 1: resend from there.
        val expected = warning.expectedSeq ?: return
        resync(expected - 1)
      }
      "stream_not_active" -> {
        // Chunk arrived while the server considers the stream paused; it was not accepted.
        serverPaused = true
        resync(lastAccepted)
        syncPause()
      }
      else -> listener.onWarning(s.streamId, warning.code)
    }
  }

  private fun resync(serverLast: Long) {
    lastAccepted = serverLast
    buffer.acknowledge(serverLast)
    val oldest = buffer.oldestSeq()
    if (oldest == null) {
      nextSeq = serverLast + 1
    } else if (oldest != serverLast + 1) {
      // Evicted or never-accepted chunks left a hole: renumber (none of them was accepted).
      nextSeq = buffer.renumberFrom(serverLast + 1)
    }
    lastSent = serverLast
    pump()
  }

  private fun pump() {
    if (phase != Phase.STREAMING || serverPaused || pendingPauseEvent != null) return
    val s = session!!
    while (lastSent - lastAccepted < config.maxInFlight) {
      var chunk = buffer.find(lastSent + 1)
      if (chunk == null) {
        val oldest = buffer.oldestSeq() ?: break
        // An unsent chunk was evicted while connected (server slower than capture). Once
        // nothing is in flight, renumber past the hole and report the eviction gap.
        if (oldest <= lastSent + 1 || lastSent != lastAccepted) break
        nextSeq = buffer.renumberFrom(lastAccepted + 1)
        evictionGap?.let { gap ->
          closeEvictionGap()
          pendingGaps[gap.clientGapId]?.let { sendGap(it) }
        }
        chunk = buffer.find(lastSent + 1) ?: break
      }
      if (transport?.sendBinary(Protocol.encodeChunkFrame(s.streamId, chunk)) != true) break
      lastSent = chunk.seq
    }
    if (wantPaused) syncPause()
  }

  private fun syncPause() {
    if (phase != Phase.STREAMING || pendingPauseEvent != null) return
    val s = session!!
    if (wantPaused && !serverPaused) {
      // Pause only after everything captured before it has been sent.
      if (buffer.lastSeq()?.let { it > lastSent } == true) return
      val (id, json) = Protocol.control("stream.pause", scheduler.nowMs(), mapOf("stream_id" to s.streamId))
      pendingPauseEvent = id
      transport?.sendText(json)
    } else if (!wantPaused && serverPaused) {
      val (id, json) = Protocol.control("stream.resume", scheduler.nowMs(), mapOf("stream_id" to s.streamId))
      pendingPauseEvent = id
      transport?.sendText(json)
    }
  }

  private fun sendGap(gap: ClientGap) {
    val s = session!!
    val fields = linkedMapOf<String, Any?>(
      "stream_id" to s.streamId,
      "client_gap_id" to gap.clientGapId,
      "reason" to gap.reason.wire,
      "start_offset_ms" to gap.startOffsetMs,
    )
    if (gap.endOffsetMs != null) fields["end_offset_ms"] = gap.endOffsetMs
    val (id, json) = Protocol.control("capture.gap", scheduler.nowMs(), fields)
    gapEvents[id] = gap.clientGapId
    transport?.sendText(json)
  }

  private fun maybeSendEnd() {
    if (!finishing || phase != Phase.STREAMING || endEventSent) return
    if (buffer.size > 0 || pendingGaps.isNotEmpty() || pendingBoundaries.isNotEmpty()) return
    endEventSent = true
    val s = session!!
    transport?.sendText(Protocol.control("stream.end", scheduler.nowMs(), mapOf("stream_id" to s.streamId)).second)
  }

  // --- replay window and gaps ------------------------------------------------------------------

  private fun onEvicted(lost: ReplayBuffer.Lost) {
    val s = session!!
    val open = evictionGap
    if (open == null) {
      val gap = ClientGap(UUID.randomUUID().toString(), disconnectReason, lost.fromOffsetMs, null)
      evictionGap = gap
      listener.onGapOpened(s.streamId, gap)
    }
    evictionGap = evictionGap!!.copy(endOffsetMs = lost.toOffsetMs)
    // Reported once complete (on resynchronisation), with its final end.
  }

  private fun closeEvictionGap() {
    val gap = evictionGap ?: return
    evictionGap = null
    val s = session!!
    pendingGaps[gap.clientGapId] = gap
    listener.onGapClosed(s.streamId, gap)
  }

  // --- disconnects and retries -----------------------------------------------------------------

  private fun onDisconnected(reason: CloseReason) {
    if (phase == Phase.CLOSED || phase == Phase.WAITING) return
    generation++ // ignore further callbacks from this socket
    transport?.close(1000, "client_closing")
    transport = null
    reauthTimer?.cancel()
    pendingPauseEvent = null
    gapEvents.clear()
    val wasStarting = phase == Phase.STARTING
    when (reason) {
      CloseReason.STREAM_ENDED ->
        terminate(if (finishing && endEventSent) TerminalReason.ENDED else TerminalReason.ENDED_REMOTELY)
      CloseReason.STREAM_ALREADY_ACTIVE -> terminate(TerminalReason.ALREADY_ACTIVE)
      CloseReason.STREAM_NOT_FOUND ->
        if (wasStarting && !startConfirmed) {
          // A start sent on a dropped connection never committed: start again as new.
          retryAsNewStart = true
          scheduleRetry(immediate = true)
        } else {
          terminate(TerminalReason.NOT_FOUND)
        }
      CloseReason.STREAM_EXPIRED -> onExpired()
      CloseReason.AUTH_EXPIRED -> {
        // Expected when no fresh token could be obtained in time (for example JS suspended):
        // keep buffering and retry with a fresh token; this is not a credential failure.
        disconnectReason = GapReason.AUTH_EXPIRED
        token = null
        forceTokenRefresh = true
        scheduleRetry()
      }
      CloseReason.AUTH_FAILED -> {
        authFailures++
        disconnectReason = GapReason.AUTH_EXPIRED
        token = null
        forceTokenRefresh = true
        if (authFailures >= config.maxAuthFailures) terminate(TerminalReason.AUTH_FAILED)
        else scheduleRetry()
      }
      CloseReason.LANGUAGE_UNAVAILABLE -> terminate(TerminalReason.LANGUAGE_UNAVAILABLE)
      CloseReason.INVALID_CONVERSATION -> terminate(TerminalReason.INVALID_CONVERSATION)
      CloseReason.CONSENT_REQUIRED -> terminate(TerminalReason.CONSENT_REQUIRED)
      CloseReason.SCHEMA_UNSUPPORTED -> terminate(TerminalReason.UNSUPPORTED_CLIENT)
      CloseReason.PROTOCOL_ERROR -> terminate(TerminalReason.PROTOCOL_ERROR)
      CloseReason.TRANSPORT_REPLACED -> terminate(TerminalReason.REPLACED)
      CloseReason.RATE_LIMITED, CloseReason.PROVIDER_UNAVAILABLE, CloseReason.SERVER_ERROR,
      CloseReason.CONNECTION_LOST -> {
        disconnectReason = GapReason.NETWORK_LOSS
        scheduleRetry(slow = reason == CloseReason.RATE_LIMITED)
      }
    }
  }

  private fun onExpired() {
    val old = session!!
    if (finishing || !listener.onExpired(old.streamId)) {
      terminate(TerminalReason.EXPIRED)
      return
    }
    // A new, separate stream continues the conversation (A11). The server derives clock skew by
    // comparing the anchor with its own clock, so the new stream gets a fresh anchor at the
    // current capture position; later offsets are shifted by the same amount. Buffered audio
    // from before the new anchor was never accepted and lies inside the server's expiry gap,
    // which the server closes at this stream's first accepted audio. Nothing is back-filled.
    val shift = latestCaptureEndMs
    val previousShift = offsetShiftMs
    val replacement =
      old.copy(
        streamId = UUID.randomUUID().toString(),
        continuesStreamId = old.streamId,
        anchorUtcMs = old.anchorUtcMs + shift - offsetShiftMs,
      )
    offsetShiftMs = shift
    session = replacement
    // Unacknowledged boundaries carry over to the replacement stream (same event ids, so the
    // server still applies each once), rebased to its anchor.
    val rebase = shift - previousShift
    pendingBoundaries.replaceAll { _, b -> b.copy(atOffsetMs = (b.atOffsetMs - rebase).coerceAtLeast(0)) }
    startSent = false
    startConfirmed = false
    retryAsNewStart = false
    lastAccepted = 0
    lastSent = 0
    buffer.clear()
    nextSeq = 1
    serverPaused = false
    authFailures = 0
    // Unacknowledged gap reports belonged to the old stream; its expiry gap covers them.
    pendingGaps.clear()
    evictionGap = null
    listener.onStreamReplaced(old.streamId, replacement.streamId)
    scheduleRetry(immediate = true)
  }

  /** Capture offset (engine anchor) where the newest enqueued chunk ends. */
  private var latestCaptureEndMs = 0L

  /** Subtracted from engine offsets after a replacement stream re-anchored. */
  private var offsetShiftMs = 0L

  private fun scheduleRetry(immediate: Boolean = false, slow: Boolean = false) {
    phase = Phase.WAITING
    listener.onConnectivity(Connectivity.RECONNECTING)
    val exp = (config.backoffBaseMs shl minOf(attempt, 16)).coerceAtMost(config.backoffMaxMs)
    val base = if (slow) config.backoffMaxMs else exp
    val delay = if (immediate) 0L else (base * (0.8 + 0.4 * random.nextDouble())).toLong()
    attempt++
    retryTimer?.cancel()
    retryTimer = scheduler.schedule(delay) { if (phase == Phase.WAITING) connect() }
  }

  private fun retryNow() {
    retryTimer?.cancel()
    connect()
  }

  private fun scheduleReauth() {
    reauthTimer?.cancel()
    val exp = tokenExpiresAtMs ?: return
    val delay = (exp - config.reauthMarginMs - scheduler.nowMs()).coerceAtLeast(5_000)
    val gen = generation
    reauthTimer =
      scheduler.schedule(delay) {
        tokens.requestToken(forceRefresh = true) { fresh ->
          scheduler.post {
            if (gen != generation || fresh == null) {
              if (gen == generation) {
                // Try again shortly; if the token runs out the server closes with auth_expired.
                reauthTimer = scheduler.schedule(30_000) { scheduleReauth() }
              }
              return@post
            }
            token = fresh
            transport?.sendText(Protocol.control("stream.reauth", scheduler.nowMs(), mapOf("token" to fresh)).second)
          }
        }
      }
  }

  private fun terminate(reason: TerminalReason) {
    if (phase == Phase.CLOSED) return
    val s = session!!
    closeLocally()
    listener.onConnectivity(Connectivity.OFFLINE)
    listener.onTerminal(s.streamId, reason)
    finishCallback?.invoke(reason)
    finishCallback = null
  }

  private fun closeLocally() {
    phase = Phase.CLOSED
    generation++
    transport?.close(1000, "client_closing")
    transport = null
    retryTimer?.cancel()
    reauthTimer?.cancel()
    drainTimer?.cancel()
    buffer.clear()
    pendingGaps.clear()
    pendingBoundaries.clear()
    token = null
  }

  /** For tests and diagnostics: bytes of audio currently held in memory. */
  val bufferedBytes: Int
    get() = buffer.bytes
}
