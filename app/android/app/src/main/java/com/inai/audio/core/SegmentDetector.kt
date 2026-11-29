package com.inai.audio.core

/**
 * Proposes Full-Day conversation boundaries from native VAD (design.md section 10, T6.2).
 *
 * Fed with every capture frame (before Full-Day gating drops silence). After speech, a silence
 * lasting [silenceMs] proposes one boundary, placed where the silence began. Further silence
 * proposes nothing until speech returns, so one pause yields at most one boundary. The server
 * decides whether to apply it (auto-segmentation setting) and creates the next conversation only
 * when speech content arrives, so empty segments never exist.
 *
 * [silenceMs] is provisional (design: initial test range 1.5-2.5 s, default 2 s) until the
 * T4.1/T6.2 evaluation with target users.
 */
class SegmentDetector(private val silenceMs: Long = DEFAULT_SILENCE_MS) {
  init {
    require(silenceMs > 0)
  }

  private var speechSinceBoundary = false
  private var silenceStartMs: Long? = null

  /** Returns the boundary capture offset when one is proposed on this frame, else null. */
  fun onFrame(offsetMs: Long, durationMs: Int, speech: Boolean): Long? {
    if (speech) {
      speechSinceBoundary = true
      silenceStartMs = null
      return null
    }
    if (!speechSinceBoundary) return null
    val start = silenceStartMs ?: offsetMs.also { silenceStartMs = it }
    if (offsetMs + durationMs - start >= silenceMs) {
      speechSinceBoundary = false
      silenceStartMs = null
      return start
    }
    return null
  }

  /** A pause or interruption: silence across it does not count towards a boundary. */
  fun reset() {
    silenceStartMs = null
  }

  companion object {
    const val DEFAULT_SILENCE_MS = 2_000L
  }
}
