"""Provider session rotation (T2.5, design.md section 8).

Provider streams have duration and idle limits. The adapter declares them as capabilities; when a
limit is ``None`` (unknown or unlimited) the corresponding rule is off. Nothing here assumes a
provider value.

- Planned: once a session is within the margin of its maximum duration, rotate at the next
  non-speech chunk, so no word is cut.
- Forced: if a chunk would push the session past its maximum during continuous speech, rotate
  now. The new session first receives a bounded in-memory replay of the most recent audio
  (``overlap_ms``), and its finals that end inside that overlap are dropped as duplicates.
- Idle: if no audio was sent for the provider's idle timeout (for example during VAD-gated
  silence), the old session may already be closed by the provider: close it and open a new one
  on the next speech.
"""

from dataclasses import dataclass
from enum import StrEnum


class Rotation(StrEnum):
    NONE = "none"
    PLANNED = "planned"
    FORCED = "forced"
    IDLE = "idle"


@dataclass(frozen=True)
class RotationLimits:
    max_session_ms: int | None
    idle_timeout_ms: int | None
    margin_ms: int
    overlap_ms: int

    @property
    def planned_threshold_ms(self) -> int | None:
        if self.max_session_ms is None:
            return None
        return self.max_session_ms - min(self.margin_ms, self.max_session_ms // 4)


def decide(
    limits: RotationLimits,
    *,
    session_audio_ms: int,
    idle_ms: float,
    chunk_ms: int,
    speech: bool,
) -> Rotation:
    """What to do before sending the next chunk to the current provider session."""
    if limits.idle_timeout_ms is not None and idle_ms >= limits.idle_timeout_ms - min(
        limits.margin_ms, limits.idle_timeout_ms // 4
    ):
        # Replace the session shortly before the provider's own inactivity close.
        return Rotation.IDLE
    if limits.max_session_ms is not None:
        if session_audio_ms + chunk_ms > limits.max_session_ms:
            return Rotation.FORCED
        threshold = limits.planned_threshold_ms
        if threshold is not None and session_audio_ms >= threshold and not speech:
            return Rotation.PLANNED
    return Rotation.NONE
