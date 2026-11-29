package com.inai.audio.core

/** One outgoing chunk. `pcm` lives in memory only and is dropped once acknowledged. */
class AudioChunk(
  val seq: Long,
  val captureOffsetMs: Long,
  val durationMs: Int,
  val vadSpeech: Boolean,
  val pcm: ByteArray,
)

/**
 * Builds fixed-duration chunks from capture frames and stamps them with monotonic sequence numbers
 * and capture offsets (design.md section 9).
 *
 * Gating (A7): in Full-Day mode only speech plus [preRollMs] before it is emitted; the VAD's
 * hangover provides the post-roll. Specific Conversation streams continuously. Skipped audio is
 * discarded immediately and is not a capture gap (it was captured, deliberately not sent).
 */
class Chunker(
  private val format: AudioFormatSpec,
  private val chunkDurationMs: Int,
  private val gated: Boolean,
  private val preRollMs: Int,
  private val emit: (AudioChunk) -> Unit,
) {
  init {
    require(chunkDurationMs in 20..2000) { "chunk duration out of range" }
    require(preRollMs >= 0)
  }

  private val chunkBytes = format.bytesFor(chunkDurationMs)
  private val buffer = ByteArray(chunkBytes)
  private var filled = 0
  private var chunkStartOffsetMs = 0L
  private var chunkHasSpeech = false
  private var nextSeq = 1L

  /** Bounded pre-roll of recent non-speech chunks, kept only while gated and silent. */
  private val preRoll = ArrayDeque<AudioChunk>()
  private val maxPreRollChunks = (preRollMs + chunkDurationMs - 1) / chunkDurationMs

  val lastSequence: Long
    get() = nextSeq - 1

  /**
   * Adds one frame captured at [captureOffsetMs] (relative to the stream anchor).
   * Frames must be contiguous; after a discontinuity call [discontinuity] first.
   */
  fun addFrame(pcm: ShortArray, length: Int, captureOffsetMs: Long, speech: Boolean) {
    var index = 0
    var offsetMs = captureOffsetMs
    while (index < length) {
      if (filled == 0) {
        chunkStartOffsetMs = offsetMs
        chunkHasSpeech = false
      }
      chunkHasSpeech = chunkHasSpeech || speech
      val room = (chunkBytes - filled) / 2
      val take = minOf(room, length - index)
      for (i in 0 until take) {
        val s = pcm[index + i].toInt()
        buffer[filled] = (s and 0xFF).toByte()
        buffer[filled + 1] = ((s shr 8) and 0xFF).toByte()
        filled += 2
      }
      index += take
      offsetMs += take * 1000L / (format.sampleRateHz * format.channels)
      if (filled == chunkBytes) completeChunk()
    }
  }

  /** Drops a partially filled chunk (for example on pause or interruption). */
  fun discontinuity() {
    filled = 0
    preRoll.clear()
  }

  private fun completeChunk() {
    val pcm = buffer.copyOf()
    filled = 0
    if (!gated) {
      emit(AudioChunk(nextSeq++, chunkStartOffsetMs, chunkDurationMs, chunkHasSpeech, pcm))
      return
    }
    if (chunkHasSpeech) {
      while (preRoll.isNotEmpty()) {
        val held = preRoll.removeFirst()
        emit(AudioChunk(nextSeq++, held.captureOffsetMs, held.durationMs, false, held.pcm))
      }
      emit(AudioChunk(nextSeq++, chunkStartOffsetMs, chunkDurationMs, true, pcm))
    } else if (maxPreRollChunks > 0) {
      preRoll.addLast(AudioChunk(0, chunkStartOffsetMs, chunkDurationMs, false, pcm))
      while (preRoll.size > maxPreRollChunks) preRoll.removeFirst()
    }
  }
}
