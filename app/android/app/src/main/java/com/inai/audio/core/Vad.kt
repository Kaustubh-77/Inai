package com.inai.audio.core

import kotlin.math.log10
import kotlin.math.max
import kotlin.math.sqrt

/**
 * Voice activity detection integration point. The engine depends only on this interface, so a
 * model-based detector can replace the energy detector after the T4.1 evaluation (including
 * false-negative testing with target users) without touching capture or chunking.
 */
interface VoiceActivityDetector {
  /** Classifies one frame of 16-bit PCM; returns true while speech is considered active. */
  fun process(frame: ShortArray, length: Int, frameDurationMs: Int): Boolean

  fun reset()
}

/**
 * Provisional VAD parameters. These are placeholders until T4.1 sets them by measurement; none
 * of them is a verified value.
 */
data class VadConfig(
  /** Speech when frame energy exceeds the tracked noise floor by this many dB. */
  val marginDb: Double = 9.0,
  /** Absolute floor below which nothing counts as speech (dBFS). */
  val minSpeechDbfs: Double = -50.0,
  /** Speech must persist this long before it is reported (debounce). */
  val onsetMs: Int = 60,
  /** Speech is reported for this long after energy drops (hangover / post-roll). */
  val hangoverMs: Int = 400,
  /** Noise floor adaptation rate per frame while not speaking (0..1). */
  val noiseAdaptation: Double = 0.05,
  /** Fraction of [noiseAdaptation] applied while energy is above the speech threshold. */
  val speechAdaptationFactor: Double = 0.02,
)

class EnergyVad(private val config: VadConfig = VadConfig()) : VoiceActivityDetector {
  private var noiseFloorDb = -60.0
  private var aboveMs = 0
  private var belowMs = 0
  private var speaking = false

  override fun process(frame: ShortArray, length: Int, frameDurationMs: Int): Boolean {
    val db = frameDbfs(frame, length)
    val loud = db > max(noiseFloorDb + config.marginDb, config.minSpeechDbfs)
    if (loud) {
      aboveMs += frameDurationMs
      belowMs = 0
      if (!speaking && aboveMs >= config.onsetMs) speaking = true
      // Keep adapting, much more slowly, while "speaking": otherwise steady background noise
      // present from the start would hold the detector in speech forever (and, in Full-Day
      // mode, transmit continuously). Real speech fluctuates far above this slow floor.
      noiseFloorDb += (db - noiseFloorDb) * config.noiseAdaptation * config.speechAdaptationFactor
    } else {
      aboveMs = 0
      if (speaking) {
        belowMs += frameDurationMs
        if (belowMs >= config.hangoverMs) {
          speaking = false
          belowMs = 0
        }
      }
      // Adapt the noise floor only when no speech is active, so speech never raises it.
      if (!speaking) {
        noiseFloorDb += (db - noiseFloorDb) * config.noiseAdaptation
      }
    }
    return speaking
  }

  override fun reset() {
    noiseFloorDb = -60.0
    aboveMs = 0
    belowMs = 0
    speaking = false
  }

  companion object {
    fun frameDbfs(frame: ShortArray, length: Int): Double {
      if (length <= 0) return -120.0
      var sum = 0.0
      for (i in 0 until length) {
        val s = frame[i] / 32768.0
        sum += s * s
      }
      val rms = sqrt(sum / length)
      return if (rms <= 1e-9) -120.0 else 20 * log10(rms)
    }
  }
}
