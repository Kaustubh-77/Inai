package com.inai.audio.core

import kotlin.math.PI
import kotlin.math.sin
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureStateMachineTest {
  @Test
  fun `normal lifecycle`() {
    val m = CaptureStateMachine()
    assertTrue(m.move(CaptureState.STARTING))
    assertTrue(m.move(CaptureState.CAPTURING))
    assertTrue(m.move(CaptureState.PAUSED))
    assertTrue(m.move(CaptureState.CAPTURING))
    assertTrue(m.move(CaptureState.INTERRUPTED))
    assertTrue(m.move(CaptureState.CAPTURING))
    assertTrue(m.move(CaptureState.STOPPING))
    assertTrue(m.move(CaptureState.STOPPED))
    assertFalse(m.isRunning)
  }

  @Test
  fun `capture never resumes after an explicit stop`() {
    val m = CaptureStateMachine()
    m.move(CaptureState.STARTING)
    m.move(CaptureState.CAPTURING)
    m.move(CaptureState.STOPPING)
    m.move(CaptureState.STOPPED)
    assertFalse(m.move(CaptureState.CAPTURING))
    assertFalse(m.move(CaptureState.PAUSED))
    assertEquals(CaptureState.STOPPED, m.state)
  }

  @Test
  fun `invalid transitions leave state unchanged`() {
    val m = CaptureStateMachine()
    assertFalse(m.move(CaptureState.CAPTURING))
    assertFalse(m.move(CaptureState.PAUSED))
    assertEquals(CaptureState.IDLE, m.state)
    m.move(CaptureState.STARTING)
    assertFalse(m.move(CaptureState.PAUSED))
  }

  @Test
  fun `failure can be acknowledged by stop or retried by start`() {
    val m = CaptureStateMachine()
    m.move(CaptureState.STARTING)
    assertTrue(m.move(CaptureState.FAILED))
    assertTrue(m.move(CaptureState.STOPPING))
    assertTrue(m.move(CaptureState.STOPPED))
    assertTrue(m.move(CaptureState.STARTING))
  }
}

class AudioFormatSpecTest {
  @Test
  fun `parses pcm formats and the development fake`() {
    assertEquals(16_000, AudioFormatSpec.parse("pcm_s16le@16000")!!.sampleRateHz)
    assertEquals(48_000, AudioFormatSpec.parse("pcm_s16le@48000")!!.sampleRateHz)
    assertEquals(AudioFormatSpec.DEV_FAKE_SAMPLE_RATE, AudioFormatSpec.parse("fake/any")!!.sampleRateHz)
  }

  @Test
  fun `rejects unknown or unsafe formats`() {
    assertNull(AudioFormatSpec.parse("opus@16000"))
    assertNull(AudioFormatSpec.parse("pcm_s16le@22050"))
    assertNull(AudioFormatSpec.parse("pcm_s16le@96000"))
    assertNull(AudioFormatSpec.parse(""))
  }

  @Test
  fun `computes sizes`() {
    val f = AudioFormatSpec.parse("pcm_s16le@16000")!!
    assertEquals(6400, f.bytesFor(200))
    assertEquals(320, f.samplesFor(20))
  }
}

private const val RATE = 16_000
private const val FRAME = 320 // 20 ms

private fun tone(amplitude: Double): ShortArray =
  ShortArray(FRAME) { i -> (amplitude * 32767 * sin(2 * PI * 440 * i / RATE)).toInt().toShort() }

private fun silence(): ShortArray = ShortArray(FRAME)

class EnergyVadTest {
  @Test
  fun `silence is not speech`() {
    val vad = EnergyVad()
    repeat(50) { assertFalse(vad.process(silence(), FRAME, 20)) }
  }

  @Test
  fun `speech needs onset and is held for the hangover`() {
    val vad = EnergyVad(VadConfig(onsetMs = 60, hangoverMs = 100))
    repeat(25) { vad.process(tone(0.001), FRAME, 20) } // learn a quiet noise floor
    assertFalse(vad.process(tone(0.3), FRAME, 20))
    assertFalse(vad.process(tone(0.3), FRAME, 20))
    assertTrue(vad.process(tone(0.3), FRAME, 20))
    // Hangover: still speech for 100 ms after energy drops, then not.
    assertTrue(vad.process(silence(), FRAME, 20))
    repeat(3) { vad.process(silence(), FRAME, 20) }
    assertFalse(vad.process(silence(), FRAME, 20))
  }

  @Test
  fun `a single click is debounced`() {
    val vad = EnergyVad(VadConfig(onsetMs = 60))
    repeat(25) { vad.process(silence(), FRAME, 20) }
    assertFalse(vad.process(tone(0.5), FRAME, 20))
    assertFalse(vad.process(silence(), FRAME, 20))
  }

  @Test
  fun `steady background noise from the start does not hold the detector in speech`() {
    val vad = EnergyVad(VadConfig(onsetMs = 60, noiseAdaptation = 0.2))
    // Noise present from the first frame initially looks like speech...
    repeat(10) { vad.process(tone(0.02), FRAME, 20) }
    // ...but within a bounded time (here 20 s of frames) the floor catches up.
    repeat(1000) { vad.process(tone(0.02), FRAME, 20) }
    var late = 0
    repeat(50) { if (vad.process(tone(0.02), FRAME, 20)) late++ }
    assertEquals(0, late)
    // Speech well above that noise is still detected.
    repeat(5) { vad.process(tone(0.4), FRAME, 20) }
    assertTrue(vad.process(tone(0.4), FRAME, 20))
  }
}

class ChunkerTest {
  private val format = AudioFormatSpec.parse("pcm_s16le@16000")!!

  @Test
  fun `continuous mode emits every chunk with monotonic sequence and offsets`() {
    val out = mutableListOf<AudioChunk>()
    val chunker = Chunker(format, 100, gated = false, preRollMs = 0) { out.add(it) }
    for (i in 0 until 15) chunker.addFrame(silence(), FRAME, i * 20L, speech = false)
    assertEquals(3, out.size)
    assertEquals(listOf(1L, 2L, 3L), out.map { it.seq })
    assertEquals(listOf(0L, 100L, 200L), out.map { it.captureOffsetMs })
    assertTrue(out.all { it.pcm.size == format.bytesFor(100) && it.durationMs == 100 })
  }

  @Test
  fun `gated mode sends speech with pre-roll and drops other silence`() {
    val out = mutableListOf<AudioChunk>()
    val chunker = Chunker(format, 100, gated = true, preRollMs = 200) { out.add(it) }
    var t = 0L
    fun feed(frames: Int, speech: Boolean) {
      repeat(frames) {
        chunker.addFrame(if (speech) tone(0.3) else silence(), FRAME, t, speech)
        t += 20
      }
    }
    feed(25, speech = false) // 500 ms silence: 5 chunks, only the last 2 kept as pre-roll
    assertTrue(out.isEmpty())
    feed(10, speech = true) // 200 ms speech
    assertEquals(4, out.size)
    assertEquals(listOf(300L, 400L, 500L, 600L), out.map { it.captureOffsetMs })
    assertEquals(listOf(1L, 2L, 3L, 4L), out.map { it.seq })
    assertEquals(listOf(false, false, true, true), out.map { it.vadSpeech })
    feed(10, speech = false)
    assertEquals(4, out.size)
  }

  @Test
  fun `discontinuity drops a partial chunk`() {
    val out = mutableListOf<AudioChunk>()
    val chunker = Chunker(format, 100, gated = false, preRollMs = 0) { out.add(it) }
    repeat(3) { chunker.addFrame(silence(), FRAME, it * 20L, false) }
    chunker.discontinuity()
    repeat(5) { chunker.addFrame(silence(), FRAME, 1000L + it * 20L, false) }
    assertEquals(1, out.size)
    assertEquals(1000L, out[0].captureOffsetMs)
  }

  @Test
  fun `pcm is little endian`() {
    val out = mutableListOf<AudioChunk>()
    val chunker = Chunker(format, 20, gated = false, preRollMs = 0) { out.add(it) }
    val frame = ShortArray(FRAME) { 0x0102 }
    chunker.addFrame(frame, FRAME, 0, true)
    assertEquals(0x02.toByte(), out[0].pcm[0])
    assertEquals(0x01.toByte(), out[0].pcm[1])
  }
}

class ReplayBufferTest {
  private fun chunk(seq: Long) = AudioChunk(seq, (seq - 1) * 100, 100, true, ByteArray(100))

  @Test
  fun `acknowledgement frees chunks and replay returns the rest in order`() {
    val buffer = ReplayBuffer(1000)
    (1L..5L).forEach { assertNull(buffer.add(chunk(it))) }
    buffer.acknowledge(2)
    assertEquals(3, buffer.size)
    assertEquals(listOf(4L, 5L), buffer.unacknowledgedAfter(3).map { it.seq })
    assertEquals(300, buffer.bytes)
  }

  @Test
  fun `overflow evicts the oldest and reports the lost interval`() {
    val buffer = ReplayBuffer(300)
    (1L..3L).forEach { assertNull(buffer.add(chunk(it))) }
    val lost = buffer.add(chunk(4))
    assertNotNull(lost)
    assertEquals(0L, lost!!.fromOffsetMs)
    assertEquals(100L, lost.toOffsetMs)
    assertEquals(1L, lost.lastSeq)
    assertEquals(2L, buffer.oldestSeq())
    assertTrue(buffer.bytes <= 300)
  }

  @Test
  fun `clear releases everything`() {
    val buffer = ReplayBuffer(1000)
    buffer.add(chunk(1))
    buffer.clear()
    assertEquals(0, buffer.size)
    assertEquals(0, buffer.bytes)
  }
}

class EngineStatusTest {
  @Test
  fun `status map uses the JS wire names`() {
    val map =
      EngineStatus(
          captureState = CaptureState.INTERRUPTED,
          connectivity = Connectivity.RECONNECTING,
          streamId = "s1",
          mode = RecordingMode.FULL_DAY_HYBRID,
          interruption = InterruptionReason.OS_INTERRUPTION,
          resumeRequiresUserAction = true,
        )
        .toMap()
    assertEquals("interrupted", map["captureState"])
    assertEquals("reconnecting", map["connectivity"])
    assertEquals("full_day_hybrid", map["mode"])
    assertEquals("os_interruption", map["interruption"])
    assertEquals(true, map["resumeRequiresUserAction"])
  }

  @Test
  fun `gap events carry no audio`() {
    val map = EngineEvent.GapOpened("s1", "g1", GapReason.OS_INTERRUPTION, "t").toMap()
    assertEquals(setOf("type", "streamId", "clientGapId", "reason", "startedAt"), map.keys)
  }
}
