"""Provider-neutral ASR adapter interface (T2.2, design.md section 8).

The server owns provider sessions; device sockets never talk to a provider. Audio bytes are
handed to ``AsrSession.send_audio`` and must not be retained by the caller afterwards.
Capabilities are declared by each adapter. For a real provider they stay ``None`` until verified
(T0.2); nothing in the streaming code assumes a value.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


@dataclass(frozen=True)
class ProviderCapabilities:
    provider_id: str
    supports_partials: bool
    supports_segment_offsets: bool
    audio_formats: tuple[str, ...]
    max_session_duration_s: float | None = None
    idle_timeout_s: float | None = None
    # Audio replayed into a new session after a forced rotation, to avoid cutting words. 0: off.
    rotation_overlap_ms: int = 0


@dataclass(frozen=True)
class AudioChunk:
    """One chunk of the device stream. ``payload`` is transient and never stored."""

    seq: int
    capture_offset_ms: int
    duration_ms: int
    vad_speech: bool
    payload: bytes


class ResultKind(StrEnum):
    PARTIAL = "partial"
    FINAL = "final"


@dataclass(frozen=True)
class AsrResult:
    kind: ResultKind
    text: str
    # Ordinal of the result within its provider session. Finals use it, with the session ordinal,
    # to build the deterministic de-duplication key.
    result_ordinal: int
    # Provider audio time (ms since the start of this provider session), when the provider gives it.
    start_ms: int | None = None
    end_ms: int | None = None
    confidence: float | None = None
    provider_locale: str | None = None


class AsrError(Exception):
    """Provider failure. ``retryable`` distinguishes throttling from hard errors."""

    def __init__(self, code: str, retryable: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class AsrSession(Protocol):
    async def send_audio(self, chunk: AudioChunk) -> None: ...

    async def finish(self) -> None:
        """Signal end of audio. Pending finals are still delivered through ``results``."""
        ...

    async def abort(self) -> None:
        """Close immediately, discarding pending results (expiry, transport loss)."""
        ...

    def results(self) -> AsyncIterator[AsrResult]:
        """Results in order. Ends after ``finish``/``abort``; raises ``AsrError`` on failure."""
        ...


class AsrProvider(Protocol):
    @property
    def capabilities(self) -> ProviderCapabilities: ...

    async def open_session(self, provider_locale: str, audio_format: str) -> AsrSession: ...
