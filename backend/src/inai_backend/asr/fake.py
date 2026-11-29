"""Fake ASR provider for development and tests (T2.2).

It never inspects, stores or forwards audio content: it only reads each chunk's duration and VAD
flag and emits scripted text, clearly marked as fake. It exists so the full streaming path can run
before any real provider is approved (no real audio may be sent to a provider until its retention
and training policy is verified, T0.2).

Behaviour:
- Each speech chunk extends the current utterance and, if partials are enabled, yields a partial.
- An utterance becomes final when a non-speech chunk arrives, when it reaches
  ``chunks_per_final`` chunks, or on ``finish``. Finals carry provider-time offsets.
- ``fail_after_chunks`` makes the session raise ``AsrError`` to exercise failure paths.
"""

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field

from inai_backend.asr.base import (
    AsrError,
    AsrResult,
    AudioChunk,
    ProviderCapabilities,
    ResultKind,
)

DEFAULT_SCRIPT = ("[fake transcript] This text comes from the fake speech provider.",)


@dataclass
class FakeAsrConfig:
    script: Sequence[str] = DEFAULT_SCRIPT
    chunks_per_final: int = 4
    supports_partials: bool = True
    supports_segment_offsets: bool = True
    audio_formats: tuple[str, ...] = ("fake/any",)
    fail_after_chunks: int | None = None
    # Simulated provider limits (T2.5). The fake fails a session that exceeds its maximum
    # duration, as a real provider would; the server must rotate before that happens.
    max_session_duration_s: float | None = None
    idle_timeout_s: float | None = None
    rotation_overlap_ms: int = 0
    # Simulates the provider ending a session on its own (for example an inactivity close)
    # after this many chunks: results end normally, without an error.
    end_session_after_chunks: int | None = None
    opened_sessions: list["FakeAsrSession"] = field(default_factory=list)


_DONE = object()


class FakeAsrSession:
    def __init__(self, config: FakeAsrConfig, provider_locale: str, start_index: int) -> None:
        self._config = config
        self._locale = provider_locale
        self._queue: asyncio.Queue[object] = asyncio.Queue()
        self._provider_ms = 0
        self._utterance_start: int | None = None
        self._utterance_chunks = 0
        self._ordinal = 0
        self._script_index = start_index
        self._received = 0
        self.closed = False
        self.aborted = False
        self.limit_exceeded = False

    @property
    def chunks_received(self) -> int:
        return self._received

    def _text(self, words: int | None = None) -> str:
        line = self._config.script[self._script_index % len(self._config.script)]
        if words is None:
            return line
        parts = line.split()
        return " ".join(parts[: max(1, min(words, len(parts)))])

    def _emit(self, result: AsrResult) -> None:
        self._queue.put_nowait(result)

    def _finalise(self) -> None:
        if self._utterance_start is None:
            return
        self._ordinal += 1
        self._emit(
            AsrResult(
                kind=ResultKind.FINAL,
                text=self._text(),
                result_ordinal=self._ordinal,
                start_ms=self._utterance_start if self._config.supports_segment_offsets else None,
                end_ms=self._provider_ms if self._config.supports_segment_offsets else None,
                confidence=0.5,
                provider_locale=self._locale,
            )
        )
        self._script_index += 1
        self._utterance_start = None
        self._utterance_chunks = 0

    async def send_audio(self, chunk: AudioChunk) -> None:
        if self.closed:
            raise AsrError("session_closed")
        self._received += 1
        if (
            self._config.fail_after_chunks is not None
            and self._received > self._config.fail_after_chunks
        ):
            self._queue.put_nowait(AsrError("fake_failure"))
            self.closed = True
            return
        limit = self._config.max_session_duration_s
        if limit is not None and self._provider_ms + chunk.duration_ms > limit * 1000:
            self.limit_exceeded = True
            self._queue.put_nowait(AsrError("session_limit_exceeded"))
            self.closed = True
            return
        start = self._provider_ms
        self._provider_ms += chunk.duration_ms
        if not chunk.vad_speech:
            self._finalise()
            return
        if self._utterance_start is None:
            self._utterance_start = start
        self._utterance_chunks += 1
        if self._config.supports_partials:
            self._ordinal += 1
            self._emit(
                AsrResult(
                    kind=ResultKind.PARTIAL,
                    text=self._text(self._utterance_chunks * 2),
                    result_ordinal=self._ordinal,
                    provider_locale=self._locale,
                )
            )
        if self._utterance_chunks >= self._config.chunks_per_final:
            self._finalise()
        ending = self._config.end_session_after_chunks
        if ending is not None and self._received >= ending:
            self._finalise()
            self.closed = True
            self._queue.put_nowait(_DONE)

    async def finish(self) -> None:
        if self.closed:
            return
        self._finalise()
        self.closed = True
        self._queue.put_nowait(_DONE)

    async def abort(self) -> None:
        self.closed = True
        self.aborted = True
        self._queue.put_nowait(_DONE)

    async def results(self) -> AsyncIterator[AsrResult]:
        while True:
            item = await self._queue.get()
            if item is _DONE:
                return
            if isinstance(item, AsrError):
                raise item
            assert isinstance(item, AsrResult)
            if self.aborted:
                return
            yield item


class FakeAsrProvider:
    def __init__(self, config: FakeAsrConfig | None = None) -> None:
        self.config = config or FakeAsrConfig()
        self._sessions_opened = 0

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_id="fake",
            supports_partials=self.config.supports_partials,
            supports_segment_offsets=self.config.supports_segment_offsets,
            audio_formats=self.config.audio_formats,
            max_session_duration_s=self.config.max_session_duration_s,
            idle_timeout_s=self.config.idle_timeout_s,
            rotation_overlap_ms=self.config.rotation_overlap_ms,
        )

    async def open_session(self, provider_locale: str, audio_format: str) -> FakeAsrSession:
        if audio_format not in self.config.audio_formats:
            raise AsrError("unsupported_audio_format")
        session = FakeAsrSession(self.config, provider_locale, self._sessions_opened)
        self._sessions_opened += 1
        self.config.opened_sessions.append(session)
        return session
