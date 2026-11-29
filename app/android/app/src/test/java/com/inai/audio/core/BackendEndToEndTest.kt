package com.inai.audio.core

import com.inai.audio.transport.ExecutorScheduler
import com.inai.audio.transport.OkHttpTransport
import java.util.UUID
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicBoolean
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test

/**
 * End-to-end: the real [StreamClient] + [OkHttpTransport] against the real backend with the fake
 * ASR provider (`backend/tests/e2e/fake_stream_server.py`). Skipped unless
 * `INAI_E2E_BASE_URL` (for example `http://127.0.0.1:8765`) is set. No real audio and no real
 * provider are involved: payloads are synthetic bytes.
 */
class BackendEndToEndTest {
  private val base: String? = System.getenv("INAI_E2E_BASE_URL")
  private lateinit var scheduler: ExecutorScheduler
  private val subject = "e2e-${UUID.randomUUID()}"
  private val tokenValue get() = "good:$subject"

  /** Simulated network: when false, new connections fail immediately. */
  private val networkUp = AtomicBoolean(true)
  private val transports = CopyOnWriteArrayList<OkHttpTransport>()

  private val finals = CopyOnWriteArrayList<TranscriptFinal>()
  private val terminals = CopyOnWriteArrayList<TerminalReason>()
  private val replaced = CopyOnWriteArrayList<Pair<String, String>>()
  private val connectivity = CopyOnWriteArrayList<Connectivity>()
  private val segmentsOpened = CopyOnWriteArrayList<Pair<String, String>>()
  @Volatile private var capturing = true

  @Before
  fun setUp() {
    assumeTrue("INAI_E2E_BASE_URL not set; backend end-to-end test skipped", base != null)
    scheduler = ExecutorScheduler("e2e-transport")
  }

  @After
  fun tearDown() {
    if (base != null) scheduler.shutdown()
  }

  private fun client(): StreamClient =
    StreamClient(
      StreamClientConfig(
        url = base!!.replace("http", "ws") + "/v1/stream",
        replayBytes = 64_000,
        backoffBaseMs = 200,
        backoffMaxMs = 1_000,
      ),
      scheduler,
      {
        if (networkUp.get()) OkHttpTransport().also { transports.add(it) } else DownTransport()
      },
      object : TokenProvider {
        override fun requestToken(forceRefresh: Boolean, callback: (String?) -> Unit) = callback(tokenValue)
      },
      object : StreamClientListener {
        override fun onConnectivity(status: Connectivity) {
          connectivity.add(status)
        }

        override fun onPartial(streamId: String, text: String) {}

        override fun onFinal(final: TranscriptFinal) {
          finals.add(final)
        }

        override fun onWarning(streamId: String, code: String) {}

        override fun onGapOpened(streamId: String, gap: ClientGap) {}

        override fun onGapClosed(streamId: String, gap: ClientGap) {}

        override fun onExpired(streamId: String): Boolean = capturing

        override fun onStreamReplaced(oldStreamId: String, newStreamId: String) {
          replaced.add(oldStreamId to newStreamId)
        }

        override fun onTerminal(streamId: String, reason: TerminalReason) {
          terminals.add(reason)
        }

        override fun onSegmentOpened(streamId: String, conversationId: String, source: String) {
          segmentsOpened.add(conversationId to source)
        }
      },
    )

  private class DownTransport : Transport {
    override fun connect(url: String, listener: TransportListener) = listener.onFailure("network_down")

    override fun sendText(text: String) = false

    override fun sendBinary(bytes: ByteArray) = false

    override fun close(code: Int, reason: String) {}
  }

  private var offset = 0L

  private fun speech(client: StreamClient, n: Int) {
    repeat(n) {
      client.enqueue(AudioChunk(0, offset, 200, true, ByteArray(640) { 7 }))
      offset += 200
    }
  }

  private fun waitFor(timeoutMs: Long = 10_000, what: String, condition: () -> Boolean) {
    val deadline = System.currentTimeMillis() + timeoutMs
    while (!condition()) {
      if (System.currentTimeMillis() > deadline) throw AssertionError("timed out waiting for $what")
      Thread.sleep(50)
    }
  }

  @Suppress("UNCHECKED_CAST")
  private fun conversation(id: String): Map<String, Any?> {
    val request =
      Request.Builder().url("$base/v1/conversations/$id").header("Authorization", "Bearer $tokenValue").build()
    OkHttpTransport.sharedClient.newCall(request).execute().use { response ->
      assertEquals(200, response.code)
      return Json.parse(response.body!!.string()) as Map<String, Any?>
    }
  }

  @Suppress("UNCHECKED_CAST")
  private fun http(method: String, path: String, body: String? = null): Pair<Int, Map<String, Any?>> {
    val builder = Request.Builder().url("$base$path").header("Authorization", "Bearer $tokenValue")
    if (body != null) builder.method(method, body.toRequestBody("application/json".toMediaType()))
    OkHttpTransport.sharedClient.newCall(builder.build()).execute().use { response ->
      return response.code to (Json.parse(response.body!!.string()) as Map<String, Any?>)
    }
  }

  private fun session(conversationId: String) =
    StreamSession(
      streamId = UUID.randomUUID().toString(),
      conversationId = conversationId,
      localDate = "2026-11-26",
      timezone = "Asia/Kolkata",
      title = null,
      language = "en",
      audioFormat = "fake/any",
      anchorUtcMs = System.currentTimeMillis(),
    )

  @Test
  fun `streams, survives a dropped connection without duplicates, reports a gap and ends`() {
    val conversationId = UUID.randomUUID().toString()
    val c = client()
    c.start(session(conversationId))
    waitFor(what = "connected") { Connectivity.CONNECTED in connectivity }
    speech(c, 3)
    waitFor(what = "first final") { finals.size >= 1 }

    // Drop the socket abruptly; the client must resume the same stream and replay.
    transports.last().close(4999, "test_drop")
    speech(c, 3)
    waitFor(what = "second final") { finals.size >= 2 }
    assertTrue("reconnected", connectivity.count { it == Connectivity.CONNECTED } >= 2)

    c.reportGap(ClientGap(UUID.randomUUID().toString(), GapReason.OS_INTERRUPTION, 1_300, 1_900))
    var done: TerminalReason? = null
    c.finish { done = it }
    waitFor(what = "end") { done != null }
    assertEquals(TerminalReason.ENDED, done)

    val detail = conversation(conversationId)
    val messages = detail["messages"] as List<*>
    assertEquals("one message per final, no duplicates", finals.map { it.messageId }.toSet().size, messages.size)
    assertTrue(messages.size >= 2)
    val gaps = detail["gaps"] as List<*>
    assertEquals(1, gaps.size)
    assertEquals("os_interruption", (gaps[0] as Map<*, *>)["reason"])
    assertEquals("completed", detail["status"])
  }

  @Test
  fun `an expired stream continues as a separate stream in the same conversation`() {
    val conversationId = UUID.randomUUID().toString()
    val c = client()
    c.start(session(conversationId))
    waitFor(what = "connected") { Connectivity.CONNECTED in connectivity }
    speech(c, 3)
    waitFor(what = "first final") { finals.size >= 1 }

    // Network down for longer than the server's grace window (3 s in the test server).
    networkUp.set(false)
    transports.last().close(4999, "test_drop")
    Thread.sleep(5_000)
    networkUp.set(true)
    c.onNetworkAvailable()
    waitFor(what = "replacement stream") { replaced.isNotEmpty() }
    waitFor(what = "connected again") { connectivity.last() == Connectivity.CONNECTED }
    speech(c, 3)
    waitFor(what = "final on new stream") { finals.any { it.streamId == replaced[0].second } }

    var done: TerminalReason? = null
    c.finish { done = it }
    waitFor(what = "end") { done != null }
    assertEquals(TerminalReason.ENDED, done)

    val detail = conversation(conversationId)
    val gaps = detail["gaps"] as List<*>
    assertTrue("expiry gap recorded", gaps.isNotEmpty())
    val streams = (detail["messages"] as List<*>).map { (it as Map<*, *>)["stream_id"] }.toSet()
    assertEquals("messages from both streams in one conversation", 2, streams.size)
  }

  @Test
  fun `a second stream for the same user is rejected and the first continues`() {
    val first = client()
    first.start(session(UUID.randomUUID().toString()))
    waitFor(what = "first connected") { Connectivity.CONNECTED in connectivity }
    val second = client()
    second.start(session(UUID.randomUUID().toString()))
    waitFor(what = "rejection") { TerminalReason.ALREADY_ACTIVE in terminals }
    speech(first, 3)
    waitFor(what = "final on the first stream") { finals.isNotEmpty() }
    var done: TerminalReason? = null
    first.finish { done = it }
    waitFor(what = "end") { done != null }
    assertEquals(TerminalReason.ENDED, done)
  }

  @Test
  fun `full-day stream opens conversations lazily and applies a manual boundary once`() {
    val dayId = UUID.randomUUID().toString()
    val (created, _) =
      http("POST", "/v1/day-sessions", "{\"id\":\"$dayId\",\"local_date\":\"2026-11-26\",\"timezone\":\"Asia/Kolkata\"}")
    assertEquals(201, created)
    val c = client()
    c.start(session(UUID.randomUUID().toString()).copy(conversationId = null, daySessionId = dayId))
    waitFor(what = "connected") { Connectivity.CONNECTED in connectivity }
    speech(c, 3)
    waitFor(what = "first segment and final") { segmentsOpened.size == 1 && finals.size >= 1 }

    // Manual New conversation at the current chunk edge; the next speech opens segment 2.
    c.requestBoundary(manual = true, atOffsetMs = offset)
    speech(c, 3)
    waitFor(what = "second segment and final") { segmentsOpened.size == 2 && finals.size >= 2 }
    assertEquals(listOf("auto_segment", "manual_segment"), segmentsOpened.map { it.second })
    assertEquals(segmentsOpened[1].first, finals.last().conversationId)

    var done: TerminalReason? = null
    c.finish { done = it }
    waitFor(what = "end") { done != null }
    assertEquals(TerminalReason.ENDED, done)

    val (status, day) = http("GET", "/v1/day-sessions/$dayId")
    assertEquals(200, status)
    assertEquals("stopping the stream completes the day", "completed", day["status"])
    val conversations = (day["conversations"] as List<*>).map { it as Map<*, *> }
    assertEquals(segmentsOpened.map { it.first }, conversations.map { it["id"] })
    assertTrue(conversations.all { (it["message_count"] as Number).toInt() >= 1 })
  }
}
