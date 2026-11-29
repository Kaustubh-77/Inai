package com.inai.audio.core

import java.nio.ByteBuffer

/** Virtual-time serial scheduler for deterministic tests. */
class FakeScheduler(var now: Long = 1_764_150_000_000L) : Scheduler {
  private data class Task(val at: Long, val order: Long, val run: () -> Unit, var cancelled: Boolean = false)

  private val tasks = mutableListOf<Task>()
  private var order = 0L

  override fun post(task: () -> Unit) {
    tasks.add(Task(now, order++, task))
  }

  override fun schedule(delayMs: Long, task: () -> Unit): Cancellable {
    val t = Task(now + delayMs, order++, task)
    tasks.add(t)
    return Cancellable { t.cancelled = true }
  }

  override fun nowMs(): Long = now

  fun runUntilIdle() {
    var guard = 0
    while (true) {
      val next = tasks.filter { !it.cancelled && it.at <= now }.minWithOrNull(compareBy({ it.at }, { it.order })) ?: return
      tasks.remove(next)
      next.run()
      check(++guard < 100_000) { "runaway scheduler" }
    }
  }

  fun advance(ms: Long) {
    val target = now + ms
    while (true) {
      runUntilIdle()
      val next = tasks.filter { !it.cancelled && it.at <= target }.minByOrNull { it.at } ?: break
      now = next.at
    }
    now = target
    runUntilIdle()
  }
}

/** Server-side state of one stream in the fake backend (mirrors service.py semantics). */
class FakeStream(val id: String) {
  var status = "active"
  var lastAccepted = 0L
  val accepted = mutableListOf<Pair<Long, Long>>() // (seq, capture offset)
  var anchorUtcMs = 0L
  var continues: String? = null
  val gaps = LinkedHashMap<String, Map<String, Any?>>()
  var daySessionId: String? = null
  /** Boundary event ids applied once each (server de-duplicates by client_event_id). */
  val boundaries = LinkedHashMap<String, Map<String, Any?>>()
}

/**
 * Scripted backend implementing the subset of protocol schema 1 the client uses. Tests can
 * inject failures and server-side state changes.
 */
class FakeBackend(private val scheduler: FakeScheduler) {
  val streams = LinkedHashMap<String, FakeStream>()
  val connections = mutableListOf<Connection>()
  val validTokens = mutableSetOf("tok-1")
  var tokenLifetimeMs = 3_600_000L
  val sentText = mutableListOf<Map<String, Any?>>()
  val urls = mutableListOf<String>()
  /** When true, new connections fail to open (network down). */
  var offline = false
  /** Set to drop acks for chunks (simulates a slow server). */
  var withholdAcks = false
  /** Set to delay acknowledgement of capture.gap reports. */
  var withholdGapAcks = false
  var lastGapEventId: String? = null
  /** Server responses to make on start: null = normal. */
  var rejectStartWith: String? = null
  /** Set to delay acknowledgement of segment boundaries. */
  var withholdBoundaryAcks = false
  /** Boundary event ids across all streams, in arrival order (duplicates included). */
  val boundaryEvents = mutableListOf<String>()

  fun transport(): Transport = Connection().also { connections.add(it) }

  val current: Connection?
    get() = connections.lastOrNull { it.open }

  inner class Connection : Transport {
    var listener: TransportListener? = null
    var open = false
    var authed = false
    var stream: FakeStream? = null
    val texts = mutableListOf<Map<String, Any?>>()
    val frames = mutableListOf<Pair<Map<String, Any?>, ByteArray>>()

    override fun connect(url: String, listener: TransportListener) {
      urls.add(url)
      this.listener = listener
      if (offline) {
        listener.onFailure("offline")
        return
      }
      open = true
      listener.onOpen()
    }

    @Suppress("UNCHECKED_CAST")
    override fun sendText(text: String): Boolean {
      if (!open) return false
      val m = Json.parse(text) as Map<String, Any?>
      texts.add(m)
      sentText.add(m)
      handle(m)
      return true
    }

    @Suppress("UNCHECKED_CAST")
    override fun sendBinary(bytes: ByteArray): Boolean {
      if (!open) return false
      val buf = ByteBuffer.wrap(bytes)
      val len = buf.int
      val header = Json.parse(String(bytes, 4, len, Charsets.UTF_8)) as Map<String, Any?>
      val payload = bytes.copyOfRange(4 + len, bytes.size)
      frames.add(header to payload)
      val s = stream ?: return true
      val seq = header.long("seq")!!
      if (s.status != "active") {
        reply("stream.warning", "code" to "stream_not_active")
        return true
      }
      when {
        seq <= s.lastAccepted -> if (!withholdAcks) reply("audio.ack", "last_accepted_sequence" to s.lastAccepted)
        seq == s.lastAccepted + 1 -> {
          s.lastAccepted = seq
          s.accepted.add(seq to header.long("capture_offset_ms")!!)
          if (!withholdAcks) reply("audio.ack", "last_accepted_sequence" to seq)
        }
        else -> reply("stream.warning", "code" to "sequence_not_contiguous", "expected_seq" to s.lastAccepted + 1)
      }
      return true
    }

    override fun close(code: Int, reason: String) {
      if (!open) return
      open = false
      stream?.let { if (it.status == "active") it.status = "reconnect_pending" }
    }

    fun reply(type: String, vararg fields: Pair<String, Any?>) {
      val body = linkedMapOf<String, Any?>("schema_version" to 1, "type" to type, "event_id" to "e", "sent_at" to "x")
      body.putAll(fields)
      listener?.onText(Json.encode(body))
    }

    /** Server closes with a reason (sends stream.closed, then closes). */
    fun serverClose(reason: CloseReason) {
      if (!open) return
      reply("stream.closed", "code" to reason.wire)
      open = false
      stream?.let { if (it.status == "active") it.status = "reconnect_pending" }
      listener?.onClosed(reason.closeCode ?: 1006, reason.wire)
    }

    /** Abrupt network drop (no close frame). */
    fun drop() {
      if (!open) return
      open = false
      stream?.let { if (it.status == "active") it.status = "reconnect_pending" }
      listener?.onFailure("reset")
    }

    private fun handle(m: Map<String, Any?>) {
      when (m.str("type")) {
        "stream.auth" -> {
          if (authed || m.str("token") !in validTokens) return serverClose(CloseReason.AUTH_FAILED)
          authed = true
          reply("stream.auth.ok", "expires_at" to Protocol.isoUtc(scheduler.now + tokenLifetimeMs))
        }
        "stream.reauth" -> {
          if (m.str("token") !in validTokens) return serverClose(CloseReason.AUTH_FAILED)
          reply("stream.auth.ok", "expires_at" to Protocol.isoUtc(scheduler.now + tokenLifetimeMs))
        }
        "stream.start" -> start(m)
        "stream.pause" -> {
          stream?.status = "paused"
          reply("audio.ack", "in_reply_to" to m.str("event_id"), "stream_status" to "paused")
        }
        "stream.resume" -> {
          stream?.status = "active"
          reply("audio.ack", "in_reply_to" to m.str("event_id"), "stream_status" to "active")
        }
        "capture.gap" -> {
          stream!!.gaps[m.str("client_gap_id")!!] = m
          lastGapEventId = m.str("event_id")
          if (!withholdGapAcks) reply("audio.ack", "in_reply_to" to m.str("event_id"))
        }
        "segment.new", "segment.suggested" -> {
          val s = stream!!
          val id = m.str("event_id")!!
          boundaryEvents.add(id)
          val outcome = if (s.daySessionId == null) "not_full_day" else if (findBoundary(id)) "duplicate" else "applied"
          if (outcome == "applied") s.boundaries[id] = m
          if (!withholdBoundaryAcks) reply("audio.ack", "in_reply_to" to id, "segment" to outcome)
        }
        "stream.end" -> {
          stream!!.status = "ended"
          reply("stream.closed", "code" to "stream_ended")
          open = false
          listener?.onClosed(1000, "stream_ended")
        }
      }
    }

    private fun findBoundary(id: String): Boolean = streams.values.any { it.boundaries.containsKey(id) }

    private fun start(m: Map<String, Any?>) {
      if (!authed) return serverClose(CloseReason.AUTH_FAILED)
      rejectStartWith?.let { code ->
        rejectStartWith = null
        if (code == "drop") return drop() // connection lost before the start committed
        return serverClose(CloseReason.fromWire(code)!!)
      }
      val id = m.str("stream_id")!!
      if (m["resume"] == true) {
        val s = streams[id] ?: return serverClose(CloseReason.STREAM_NOT_FOUND)
        when (s.status) {
          "expired" -> return serverClose(CloseReason.STREAM_EXPIRED)
          "ended" -> return serverClose(CloseReason.STREAM_ENDED)
          "reconnect_pending" -> s.status = "active"
        }
        stream = s
        reply("audio.ack", "last_accepted_sequence" to s.lastAccepted, "stream_status" to s.status, "conversation_id" to "c1")
        return
      }
      if (streams.containsKey(id)) return serverClose(CloseReason.STREAM_ALREADY_ACTIVE)
      if (streams.values.any { it.status in setOf("active", "paused", "reconnect_pending") }) {
        return serverClose(CloseReason.STREAM_ALREADY_ACTIVE)
      }
      val cont = m.str("continues_stream_id")
      if (cont != null && streams[cont]?.status != "expired") return serverClose(CloseReason.STREAM_NOT_FOUND)
      val s = FakeStream(id).apply {
        anchorUtcMs = m.long("anchor_utc_ms")!!
        continues = cont
        daySessionId = m.str("day_session_id") ?: cont?.let { streams[it]?.daySessionId }
      }
      streams[id] = s
      stream = s
      reply("audio.ack", "last_accepted_sequence" to 0L, "stream_status" to "active", "conversation_id" to "c1")
    }
  }
}

class RecordingListener : StreamClientListener {
  val connectivity = mutableListOf<Connectivity>()
  val finals = mutableListOf<TranscriptFinal>()
  val partials = mutableListOf<String>()
  val warnings = mutableListOf<String>()
  val gapsOpened = mutableListOf<ClientGap>()
  val gapsClosed = mutableListOf<ClientGap>()
  val terminal = mutableListOf<TerminalReason>()
  val replaced = mutableListOf<Pair<String, String>>()
  var captureRunning = true

  override fun onConnectivity(status: Connectivity) {
    connectivity.add(status)
  }

  override fun onPartial(streamId: String, text: String) {
    partials.add(text)
  }

  override fun onFinal(final: TranscriptFinal) {
    finals.add(final)
  }

  override fun onWarning(streamId: String, code: String) {
    warnings.add(code)
  }

  override fun onGapOpened(streamId: String, gap: ClientGap) {
    gapsOpened.add(gap)
  }

  override fun onGapClosed(streamId: String, gap: ClientGap) {
    gapsClosed.add(gap)
  }

  override fun onExpired(streamId: String): Boolean = captureRunning

  override fun onStreamReplaced(oldStreamId: String, newStreamId: String) {
    replaced.add(oldStreamId to newStreamId)
  }

  override fun onTerminal(streamId: String, reason: TerminalReason) {
    terminal.add(reason)
  }
}

/** Token provider whose answer the test controls. */
class FakeTokens(var token: String? = "tok-1") : TokenProvider {
  val requests = mutableListOf<Boolean>()

  override fun requestToken(forceRefresh: Boolean, callback: (String?) -> Unit) {
    requests.add(forceRefresh)
    callback(token)
  }
}
