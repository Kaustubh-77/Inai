package com.inai.audio.core

/**
 * Capture format derived from the provider adapter's declared audio format identifier. The
 * engine never assumes a format: the identifier comes from `GET /v1/languages` (`audio_formats`).
 *
 * Grammar: `pcm_s16le@<sampleRateHz>` for 16-bit little-endian mono PCM. The development fake
 * provider declares `fake/any`; for it only, the engine captures at [DEV_FAKE_SAMPLE_RATE] so the
 * pipeline can be exercised. Real provider formats are added once verified (T0.2).
 */
data class AudioFormatSpec(val id: String, val sampleRateHz: Int, val channels: Int = 1) {
  val bytesPerSample: Int
    get() = 2

  fun bytesFor(durationMs: Int): Int = sampleRateHz / 1000 * durationMs * channels * bytesPerSample

  fun samplesFor(durationMs: Int): Int = sampleRateHz / 1000 * durationMs * channels

  companion object {
    const val FAKE_FORMAT = "fake/any"
    const val DEV_FAKE_SAMPLE_RATE = 16_000
    private val PCM = Regex("^pcm_s16le@(\\d{4,6})$")

    fun parse(id: String): AudioFormatSpec? {
      if (id == FAKE_FORMAT) return AudioFormatSpec(id, DEV_FAKE_SAMPLE_RATE)
      val match = PCM.matchEntire(id) ?: return null
      val rate = match.groupValues[1].toInt()
      // Only rates that divide into whole samples per millisecond are accepted.
      if (rate < 8_000 || rate > 48_000 || rate % 1000 != 0) return null
      return AudioFormatSpec(id, rate)
    }
  }
}
