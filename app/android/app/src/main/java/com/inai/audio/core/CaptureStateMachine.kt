package com.inai.audio.core

/**
 * Authoritative capture lifecycle. Every transition is validated, so the engine can never
 * report, for example, `capturing` after an explicit stop. A user pause and an interruption are
 * distinct states: only interruptions open capture gaps.
 */
class CaptureStateMachine {
  var state: CaptureState = CaptureState.IDLE
    private set

  private val allowed: Map<CaptureState, Set<CaptureState>> =
    mapOf(
      CaptureState.IDLE to setOf(CaptureState.STARTING),
      CaptureState.STOPPED to setOf(CaptureState.STARTING),
      // From FAILED the user can start again, or stop to acknowledge the failure.
      CaptureState.FAILED to setOf(CaptureState.STARTING, CaptureState.STOPPING),
      CaptureState.STARTING to
        setOf(CaptureState.CAPTURING, CaptureState.FAILED, CaptureState.STOPPING),
      CaptureState.CAPTURING to
        setOf(
          CaptureState.PAUSED,
          CaptureState.INTERRUPTED,
          CaptureState.STOPPING,
          CaptureState.FAILED,
        ),
      CaptureState.PAUSED to
        setOf(CaptureState.CAPTURING, CaptureState.STOPPING, CaptureState.FAILED),
      CaptureState.INTERRUPTED to
        setOf(CaptureState.CAPTURING, CaptureState.STOPPING, CaptureState.FAILED),
      CaptureState.STOPPING to setOf(CaptureState.STOPPED),
    )

  fun canMove(to: CaptureState): Boolean = allowed[state]?.contains(to) == true

  /** Applies the transition if valid; returns false (state unchanged) otherwise. */
  fun move(to: CaptureState): Boolean {
    if (!canMove(to)) return false
    state = to
    return true
  }

  val isRunning: Boolean
    get() =
      state == CaptureState.STARTING ||
        state == CaptureState.CAPTURING ||
        state == CaptureState.PAUSED ||
        state == CaptureState.INTERRUPTED
}
