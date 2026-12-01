package com.inai.audio.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class StreamClientTest {
  private lateinit var scheduler: FakeScheduler
  private lateinit var backend: FakeBackend
  private lateinit var listener: RecordingListener
  private lateinit var tokens: FakeTokens
  private lateinit var client: StreamClient
  private var offset = 0L

  private val session =
    StreamSession(
      streamId = "s-1",
      conversationId = "c-1",
      localDate = "2026-11-26",
      timezone = "Asia/Kolkata",
      title = null,
      language = "en",
      audioFormat = "fake/any",
      anchorUtcMs = 1_764_150_000_000L,
    )

  private fun newClient(replayBytes: Int = 64_000, maxInFlight: Int = 16) {
    scheduler = FakeScheduler()
    backend = FakeBackend(scheduler)
    listener = RecordingListener()
    tokens = FakeTokens()
    client =
      StreamClient(
        StreamClientConfig(url = "wss://api.test/v1/stream", replayBytes = replayBytes, maxInFlight = maxInFlight),
        scheduler,
        { backend.transport() },
        tokens,
        listener,
        kotlin.random.Random(7),
      )
    offset = 0
  }

  @Before fun setUp() = newClient()

  private fun chunk(speech: Boolean = true): AudioChunk {
    val c = AudioChunk(0, offset, 100, speech, ByteArray(1000) { 1 })
    offset += 100
    return c
  }

  private fun send(n: Int) {
    repeat(n) { client.enqueue(chunk()) }
    scheduler.runUntilIdle()
  }

  private fun stream(id: String = "s-1") = backend.streams.getValue(id)

  private fun startConnected() {
    client.start(session)
    scheduler.runUntilIdle()
  }

  @Test
  fun `authenticates in the first message and never puts the token in the URL`() {
    startConnected()
    val first = backend.connections[0].texts.first()
    assertEquals("stream.auth", first.str("type"))
    assertEquals("tok-1", first.str("token"))
    assertTrue(backend.urls.none { it.contains("tok") || it.contains('?') })
    val start = backend.connections[0].texts[1]
    assertEquals("stream.start", start.str("type"))
    assertEquals(false, start["resume"])
    assertEquals("fake/any", start.str("audio_format"))
    assertEquals(session.anchorUtcMs, start.long("anchor_utc_ms"))
    assertEquals(Connectivity.CONNECTED, listener.connectivity.last())
  }

  @Test
  fun `chunks are framed in sequence, acknowledged and released from memory`() {
    startConnected()
    send(5)
    assertEquals(listOf(1L, 2L, 3L, 4L, 5L), stream().accepted.map { it.first })
    assertEquals(listOf(0L, 100L, 200L, 300L, 400L), stream().accepted.map { it.second })
    val (header, payload) = backend.connections[0].frames.first()
    assertEquals("audio.chunk", header.str("type"))
    assertEquals("s-1", header.str("stream_id"))
    assertEquals(1000, payload.size)
    assertEquals(0, client.bufferedBytes)
  }

  @Test
  fun `in-flight chunks are bounded when acks are slow`() {
    newClient(maxInFlight = 3)
    startConnected()
    backend.withholdAcks = true
    send(10)
    assertEquals(3, backend.connections[0].frames.size)
    backend.current!!.reply("audio.ack", "last_accepted_sequence" to 3L)
    scheduler.runUntilIdle()
    assertEquals(6, backend.connections[0].frames.size)
  }

  @Test
  fun `connection failure reconnects with backoff, resumes and replays only unaccepted audio`() {
    startConnected()
    send(3)
    backend.current!!.drop()
    scheduler.runUntilIdle()
    assertEquals(Connectivity.RECONNECTING, listener.connectivity.last())
    send(4) // captured while offline: buffered in memory
    assertEquals(1, backend.connections.size) // waiting for the backoff timer
    scheduler.advance(1_000)
    assertEquals(2, backend.connections.size)
    val resume = backend.connections[1].texts[1]
    assertEquals(true, resume["resume"])
    assertEquals("fake/any", resume.str("audio_format"))
    assertEquals((1L..7L).toList(), stream().accepted.map { it.first })
    // Chunks 1-3 were not resent: the server's last accepted sequence was 3.
    assertEquals(listOf(4L, 5L, 6L, 7L), backend.connections[1].frames.map { it.first.long("seq") })
    assertEquals(Connectivity.CONNECTED, listener.connectivity.last())
  }

  @Test
  fun `repeated failures back off exponentially and network availability retries at once`() {
    startConnected()
    backend.offline = true
    backend.current!!.drop()
    scheduler.runUntilIdle()
    scheduler.advance(600) // ~500 ms
    scheduler.advance(1_200) // ~1 s
    scheduler.advance(2_400) // ~2 s
    val attempts = backend.connections.size
    assertTrue("attempts=$attempts", attempts in 3..5)
    scheduler.advance(1_000) // next delay is ~4 s: no new attempt yet
    assertEquals(attempts, backend.connections.size)
    backend.offline = false
    client.onNetworkAvailable()
    scheduler.runUntilIdle()
    assertEquals(Connectivity.CONNECTED, listener.connectivity.last())
  }

  @Test
  fun `duplicate delivery is harmless and out-of-order is resent from the expected sequence`() {
    startConnected()
    backend.withholdAcks = true
    send(2)
    // The server only kept chunk 1 (for example a frame lost on a replaced socket).
    stream().lastAccepted = 1
    stream().accepted.removeAt(1)
    backend.current!!.reply("stream.warning", "code" to "sequence_not_contiguous", "expected_seq" to 2L)
    scheduler.runUntilIdle()
    backend.withholdAcks = false
    send(1)
    assertEquals(listOf(1L, 2L, 3L), stream().accepted.map { it.first })
    assertEquals(0, client.bufferedBytes)
    // A duplicate ack for an old sequence changes nothing.
    backend.current!!.reply("audio.ack", "last_accepted_sequence" to 1L)
    scheduler.runUntilIdle()
    send(1)
    assertEquals(listOf(1L, 2L, 3L, 4L), stream().accepted.map { it.first })
  }

  @Test
  fun `audio evicted from the replay window while offline becomes one reported gap`() {
    newClient(replayBytes = 3_000) // three chunks
    startConnected()
    send(2)
    backend.offline = true
    backend.current!!.drop()
    scheduler.runUntilIdle()
    send(5) // chunks at 200..600 ms; the first two are evicted
    assertEquals(1, listener.gapsOpened.size)
    assertTrue(3_000 >= client.bufferedBytes)
    backend.offline = false
    client.onNetworkAvailable()
    scheduler.runUntilIdle()
    assertEquals(1, listener.gapsClosed.size)
    val gap = stream().gaps.values.single()
    assertEquals("network_loss", gap.str("reason"))
    assertEquals(200L, gap.long("start_offset_ms"))
    assertEquals(400L, gap.long("end_offset_ms"))
    // Sequence stays contiguous for the server; only retained audio is sent, at its offsets.
    assertEquals((1L..5L).toList(), stream().accepted.map { it.first })
    assertEquals(listOf(0L, 100L, 400L, 500L, 600L), stream().accepted.map { it.second })
  }

  @Test
  fun `client gap reports are resent until acknowledged and updated with their end`() {
    startConnected()
    backend.offline = true
    backend.current!!.drop()
    scheduler.runUntilIdle()
    client.reportGap(ClientGap("g-1", GapReason.OS_INTERRUPTION, 1_000, null))
    client.reportGap(ClientGap("g-1", GapReason.OS_INTERRUPTION, 1_000, 4_000))
    backend.offline = false
    client.onNetworkAvailable()
    scheduler.runUntilIdle()
    val gap = stream().gaps.getValue("g-1")
    assertEquals(4_000L, gap.long("end_offset_ms"))
    assertEquals(1, backend.connections.last().texts.count { it.str("type") == "capture.gap" })
  }

  @Test
  fun `expired stream starts a visibly separate stream only while capture runs`() {
    startConnected()
    send(3)
    backend.current!!.drop()
    scheduler.runUntilIdle()
    stream().status = "expired"
    send(2)
    scheduler.advance(1_000)
    assertEquals(1, listener.replaced.size)
    val (old, new) = listener.replaced.single()
    assertEquals("s-1", old)
    assertNotEquals("s-1", new)
    val replacement = stream(new)
    assertEquals("s-1", replacement.continues)
    // Fresh anchor at the current capture position, never the stale one.
    assertEquals(session.anchorUtcMs + 500, replacement.anchorUtcMs)
    // Buffered audio from before the new anchor is not back-filled; new audio flows from seq 1.
    assertTrue(replacement.accepted.isEmpty())
    send(1)
    assertEquals(listOf(1L to 0L), replacement.accepted)
    assertEquals(listOf(1L, 2L, 3L), stream("s-1").accepted.map { it.first })
  }

  @Test
  fun `expired stream is not restarted when capture is no longer running`() {
    startConnected()
    listener.captureRunning = false
    backend.current!!.drop()
    scheduler.runUntilIdle()
    stream().status = "expired"
    scheduler.advance(1_000)
    assertEquals(listOf(TerminalReason.EXPIRED), listener.terminal)
    assertTrue(listener.replaced.isEmpty())
    scheduler.advance(60_000)
    assertEquals(2, backend.connections.size) // no further attempts
  }

  @Test
  fun `remote end and already-active are terminal and never retried`() {
    startConnected()
    backend.current!!.serverClose(CloseReason.STREAM_ENDED)
    scheduler.advance(60_000)
    assertEquals(listOf(TerminalReason.ENDED_REMOTELY), listener.terminal)
    assertEquals(1, backend.connections.size)

    newClient()
    backend.rejectStartWith = "stream_already_active"
    startConnected()
    scheduler.advance(60_000)
    assertEquals(listOf(TerminalReason.ALREADY_ACTIVE), listener.terminal)
    assertEquals(1, backend.connections.size)
  }

  @Test
  fun `a start refused for missing consent is terminal and never retried`() {
    backend.rejectStartWith = "consent_required"
    startConnected()
    scheduler.advance(120_000)
    assertEquals(listOf(TerminalReason.CONSENT_REQUIRED), listener.terminal)
    assertEquals(1, backend.connections.size)
    // A bare close code without a stream.closed message maps the same way.
    assertEquals(CloseReason.CONSENT_REQUIRED, CloseReason.fromCloseCode(4017))
  }

  @Test
  fun `auth expiry reconnects with a fresh token and rejected tokens eventually stop`() {
    startConnected()
    backend.current!!.serverClose(CloseReason.AUTH_EXPIRED)
    scheduler.advance(1_000)
    assertEquals(Connectivity.CONNECTED, listener.connectivity.last())
    assertTrue(tokens.requests.last()) // forced refresh after expiry
    assertTrue(listener.terminal.isEmpty())

    // Tokens that the server keeps rejecting: give up after the configured attempts.
    backend.validTokens.clear()
    backend.current!!.serverClose(CloseReason.AUTH_FAILED)
    scheduler.advance(120_000)
    assertEquals(listOf(TerminalReason.AUTH_FAILED), listener.terminal)
  }

  @Test
  fun `no token available keeps buffering without connecting`() {
    startConnected()
    tokens.token = null
    backend.current!!.serverClose(CloseReason.AUTH_EXPIRED)
    scheduler.advance(5_000)
    assertEquals(1, backend.connections.size)
    assertTrue("auth_token_unavailable" in listener.warnings)
    send(2)
    assertEquals(2_000, client.bufferedBytes)
    tokens.token = "tok-1"
    client.onTokenUpdated("tok-1")
    scheduler.runUntilIdle()
    assertEquals(listOf(1L, 2L), stream().accepted.map { it.first })
  }

  @Test
  fun `re-authenticates in band before the token expires`() {
    backend.tokenLifetimeMs = 300_000
    startConnected()
    scheduler.advance(239_000)
    assertTrue(backend.current!!.texts.none { it.str("type") == "stream.reauth" })
    scheduler.advance(2_000)
    val reauth = backend.current!!.texts.single { it.str("type") == "stream.reauth" }
    assertEquals("tok-1", reauth.str("token"))
    assertEquals(1, backend.connections.size) // same socket
  }

  @Test
  fun `pause is sent after buffered audio and resume continues the sequence`() {
    newClient(maxInFlight = 2)
    startConnected()
    backend.withholdAcks = true
    send(4)
    client.pause()
    scheduler.runUntilIdle()
    assertTrue(backend.current!!.texts.none { it.str("type") == "stream.pause" })
    backend.withholdAcks = false
    backend.current!!.reply("audio.ack", "last_accepted_sequence" to 2L)
    scheduler.runUntilIdle()
    val types = backend.current!!.texts.map { it.str("type") }
    assertTrue("stream.pause" in types)
    assertEquals("paused", stream().status)
    assertEquals((1L..4L).toList(), stream().accepted.map { it.first })
    client.resume()
    scheduler.runUntilIdle()
    send(1)
    assertEquals("active", stream().status)
    assertEquals((1L..5L).toList(), stream().accepted.map { it.first })
  }

  @Test
  fun `a paused stream stays paused across a reconnect`() {
    startConnected()
    client.pause()
    scheduler.runUntilIdle()
    backend.current!!.drop()
    scheduler.advance(1_000)
    assertEquals("paused", stream().status)
    assertTrue(backend.current!!.texts.none { it.str("type") == "stream.resume" })
  }

  @Test
  fun `finish waits for an unacknowledged gap report and then ends`() {
    startConnected()
    send(2)
    backend.withholdGapAcks = true
    client.reportGap(ClientGap("g-2", GapReason.OS_INTERRUPTION, 50, 150))
    var result: TerminalReason? = null
    client.finish { result = it }
    scheduler.runUntilIdle()
    assertNull(result) // end is not sent while the gap report is unacknowledged
    backend.withholdGapAcks = false
    backend.current!!.reply("audio.ack", "in_reply_to" to backend.lastGapEventId)
    scheduler.runUntilIdle()
    assertEquals(TerminalReason.ENDED, result)
    assertEquals("ended", stream().status)
  }

  @Test
  fun `finish drains audio and ends the stream`() {
    startConnected()
    send(3)
    var result: TerminalReason? = null
    client.finish { result = it }
    scheduler.runUntilIdle()
    assertEquals(TerminalReason.ENDED, result)
    assertEquals("ended", stream().status)
    assertEquals(listOf(1L, 2L, 3L), stream().accepted.map { it.first })
    assertEquals(0, client.bufferedBytes)
  }

  @Test
  fun `finish while unreachable gives up after the drain timeout and keeps no audio`() {
    startConnected()
    backend.offline = true
    backend.current!!.drop()
    scheduler.runUntilIdle()
    send(2)
    var result: TerminalReason? = null
    client.finish { result = it }
    scheduler.advance(11_000)
    assertEquals(TerminalReason.DRAIN_TIMEOUT, result)
    assertEquals(0, client.bufferedBytes)
  }

  @Test
  fun `an unconfirmed start is resumed, and restarted as new if it never committed`() {
    client.start(session)
    // Drop the connection right after the start was sent, before the server committed it.
    backend.rejectStartWith = "drop"
    scheduler.runUntilIdle()
    assertTrue(backend.streams.isEmpty())
    scheduler.advance(1_000)
    // Second attempt resumed, got stream_not_found, third attempt started as new.
    val starts = backend.sentText.filter { it.str("type") == "stream.start" }.map { it["resume"] }
    assertEquals(listOf(false, true, false), starts)
    assertEquals("active", stream().status)
  }

  @Test
  fun `closing releases all audio and ignores late callbacks`() {
    startConnected()
    send(1)
    client.abort()
    scheduler.runUntilIdle()
    assertEquals(0, client.bufferedBytes)
    backend.connections[0].reply("transcript.final", "message_id" to "m")
    scheduler.runUntilIdle()
    assertTrue(listener.finals.isEmpty())
    assertNull(backend.current)
    assertFalse(backend.connections[0].open)
  }

  @Test
  fun `finals and partials are forwarded with their server ids`() {
    startConnected()
    backend.current!!.reply("transcript.partial", "text" to "hel", "provisional" to true)
    backend.current!!.reply(
      "transcript.final",
      "message_id" to "m-1",
      "conversation_id" to "c-1",
      "text" to "hello",
      "started_at" to "2026-11-26T10:00:00.250000+00:00",
      "ended_at" to "2026-11-26T10:00:01+00:00",
      "timestamp_source" to "provider_offsets",
    )
    scheduler.runUntilIdle()
    assertEquals(listOf("hel"), listener.partials)
    assertEquals("m-1", listener.finals.single().messageId)
  }

  // --- Full-Day (Prompt 12) ----------------------------------------------------------------------

  private val daySession = session.copy(conversationId = null, daySessionId = "d-1")

  private fun startDay() {
    client.start(daySession)
    scheduler.runUntilIdle()
  }

  private fun boundaryTexts() = backend.sentText.filter { it.str("type")?.startsWith("segment.") == true }

  @Test
  fun `full-day start names the day and no conversation`() {
    startDay()
    val start = backend.connections[0].texts.first { it.str("type") == "stream.start" }
    assertEquals("full_day_hybrid", start.str("mode"))
    assertEquals("d-1", start.str("day_session_id"))
    assertNull(start["conversation"])
    assertEquals("d-1", stream().daySessionId)
  }

  @Test
  fun `boundaries are sent with stable event ids and acknowledged once`() {
    startDay()
    send(3)
    client.requestBoundary(manual = true, atOffsetMs = 250)
    client.requestBoundary(manual = false, atOffsetMs = 280)
    scheduler.runUntilIdle()
    val sent = boundaryTexts()
    assertEquals(listOf("segment.new", "segment.suggested"), sent.map { it.str("type") })
    assertEquals(listOf(250L, 280L), sent.map { it.long("at_offset_ms") })
    assertTrue(sent.all { it.str("stream_id") == "s-1" })
    assertEquals(2, stream().boundaries.size)
  }

  @Test
  fun `an unacknowledged boundary is resent after reconnect with the same event id`() {
    startDay()
    backend.withholdBoundaryAcks = true
    client.requestBoundary(manual = true, atOffsetMs = 100)
    scheduler.runUntilIdle()
    val first = boundaryTexts().single().str("event_id")
    backend.withholdBoundaryAcks = false
    backend.current!!.drop()
    scheduler.advance(5_000)
    assertEquals(listOf(first, first), backend.boundaryEvents)
    // Applied once by the server: the resend is a duplicate, not a second boundary.
    assertEquals(1, stream().boundaries.size)
    // Acknowledged now, so a further reconnect does not send it again.
    backend.current!!.drop()
    scheduler.advance(5_000)
    assertEquals(2, backend.boundaryEvents.size)
  }

  @Test
  fun `a boundary requested while offline is sent on reconnect`() {
    startDay()
    backend.offline = true
    backend.current!!.drop()
    scheduler.runUntilIdle()
    client.requestBoundary(manual = false, atOffsetMs = 700)
    scheduler.runUntilIdle()
    assertTrue(backend.boundaryEvents.isEmpty())
    backend.offline = false
    client.onNetworkAvailable()
    scheduler.runUntilIdle()
    assertEquals(1, stream().boundaries.size)
    assertEquals(700L, boundaryTexts().single().long("at_offset_ms"))
  }

  @Test
  fun `stop waits for boundary acknowledgement before ending`() {
    startDay()
    backend.withholdBoundaryAcks = true
    client.requestBoundary(manual = true, atOffsetMs = 100)
    scheduler.runUntilIdle()
    var done: TerminalReason? = null
    client.finish { done = it }
    scheduler.runUntilIdle()
    assertNull(done)
    assertTrue(backend.sentText.none { it.str("type") == "stream.end" })
    backend.current!!.reply("audio.ack", "in_reply_to" to backend.boundaryEvents.single(), "segment" to "applied")
    scheduler.runUntilIdle()
    assertEquals(TerminalReason.ENDED, done)
  }

  @Test
  fun `boundaries are ignored in specific mode`() {
    startConnected()
    client.requestBoundary(manual = true, atOffsetMs = 100)
    scheduler.runUntilIdle()
    assertTrue(boundaryTexts().isEmpty())
  }

  @Test
  fun `a pending boundary moves to the replacement stream after expiry, rebased`() {
    startDay()
    send(5) // capture up to 500 ms
    backend.current!!.drop()
    scheduler.runUntilIdle()
    stream().status = "expired"
    backend.offline = true
    scheduler.advance(1_000)
    client.requestBoundary(manual = true, atOffsetMs = 450)
    scheduler.runUntilIdle()
    backend.offline = false
    client.onNetworkAvailable()
    scheduler.advance(1_000)
    val (_, newId) = listener.replaced.single()
    val replacement = stream(newId)
    // The continued stream inherits the day.
    assertEquals("d-1", replacement.daySessionId)
    val boundary = boundaryTexts().single()
    assertEquals(newId, boundary.str("stream_id"))
    // Offset 450 on the engine clock is before the new anchor (500): clamped to its start.
    assertEquals(0L, boundary.long("at_offset_ms"))
  }

  @Test
  fun `segment opened is forwarded with its conversation and source`() {
    val opened = mutableListOf<Pair<String, String>>()
    client =
      StreamClient(
        StreamClientConfig(url = "wss://api.test/v1/stream", replayBytes = 64_000),
        scheduler,
        { backend.transport() },
        tokens,
        object : StreamClientListener by listener {
          override fun onSegmentOpened(streamId: String, conversationId: String, source: String) {
            opened.add(conversationId to source)
          }
        },
      )
    startDay()
    backend.current!!.reply("segment.opened", "conversation_id" to "c-9", "source" to "manual_segment")
    scheduler.runUntilIdle()
    assertEquals(listOf("c-9" to "manual_segment"), opened)
  }
}

class SegmentDetectorTest {
  private fun feed(d: SegmentDetector, from: Long, frames: Int, speech: Boolean): List<Long> =
    (0 until frames).mapNotNull { i -> d.onFrame(from + i * 20L, 20, speech) }

  @Test
  fun `silence after speech proposes one boundary where the silence began`() {
    val d = SegmentDetector(silenceMs = 2_000)
    assertTrue(feed(d, 0, 50, speech = true).isEmpty())
    val proposed = feed(d, 1_000, 200, speech = false) // 4 s of silence
    assertEquals(listOf(1_000L), proposed)
  }

  @Test
  fun `silence shorter than the threshold or before any speech proposes nothing`() {
    val d = SegmentDetector(silenceMs = 2_000)
    assertTrue(feed(d, 0, 200, speech = false).isEmpty())
    feed(d, 4_000, 10, speech = true)
    assertTrue(feed(d, 4_200, 90, speech = false).isEmpty()) // 1.8 s
    feed(d, 6_000, 10, speech = true)
    assertEquals(listOf(6_200L), feed(d, 6_200, 100, speech = false))
  }

  @Test
  fun `reset discards silence counted before a pause`() {
    val d = SegmentDetector(silenceMs = 2_000)
    feed(d, 0, 10, speech = true)
    feed(d, 200, 90, speech = false) // 1.8 s
    d.reset()
    // After the pause the silence count starts again from the next frame.
    assertTrue(feed(d, 10_000, 90, speech = false).isEmpty())
    assertEquals(listOf(10_000L), feed(d, 11_800, 20, speech = false))
  }
}

class ProtocolTest {
  @Test
  fun `parses python isoformat timestamps with microseconds and offsets`() {
    val base = Protocol.parseIsoUtcMs("2026-11-26T10:00:00+00:00")!!
    assertEquals(base + 123, Protocol.parseIsoUtcMs("2026-11-26T10:00:00.123456+00:00"))
    assertEquals(base, Protocol.parseIsoUtcMs("2026-11-26T15:30:00+05:30"))
    assertEquals(base, Protocol.parseIsoUtcMs("2026-11-26T10:00:00Z"))
    assertNull(Protocol.parseIsoUtcMs("not a time"))
  }

  @Test
  fun `json round trip escapes control characters and unicode`() {
    val text = Json.encode(mapOf("t" to "a\"b\\c\n\u0001\u0BA4"))
    @Suppress("UNCHECKED_CAST") val back = Json.parse(text) as Map<String, Any?>
    assertEquals("a\"b\\c\n\u0001\u0BA4", back["t"])
  }

  @Test
  fun `unknown or wrong-schema messages are ignored`() {
    assertEquals(ServerMessage.Unknown, ServerMessage.parse("{\"schema_version\":2,\"type\":\"audio.ack\"}"))
    assertEquals(ServerMessage.Unknown, ServerMessage.parse("not json"))
    assertEquals(ServerMessage.Unknown, ServerMessage.parse("{\"schema_version\":1,\"type\":\"future.thing\"}"))
  }
}
