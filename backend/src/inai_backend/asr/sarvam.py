"""Sarvam AI Realtime Streaming speech-to-text adapter (T5.1; candidate provider, not selected).

Implements the provider-neutral ``AsrProvider``/``AsrSession`` interface against Sarvam's
documented Realtime Streaming WebSocket API (checked 2026-11-30):
https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/realtime-streaming and
https://docs.sarvam.ai/api-reference/speech-to-text/transcribe/realtime/ws

- Endpoint ``/speech-to-text-realtime/ws``; the API key goes in the ``Api-Subscription-Key``
  handshake header only, never in the URL, and is never logged.
- Audio: ``{"event": "audio_input", "audio": <base64>}`` JSON frames, ``linear16`` mono at
  8 or 16 kHz, at most 16,000 bytes per frame (documented cap on ``stream_type=fast``).
- Results: ``transcript.partial`` / ``transcript.final`` with ``utterance_idx`` and ``text``;
  ``start_s``/``end_s`` when ``return_timestamps=true``; ``session.end`` closes the session.
- Errors: ``error`` events (``code``, ``is_fatal``, ``message``) and close codes 1003 (key,
  rate limit, quota), 1008 (inactivity, 60 s), 1011 (internal), 4000 (invalid request).

Privacy: audio bytes are encoded and sent, then dropped; nothing is retained or logged. This
adapter must not receive real user audio until Sarvam's written terms on audio retention,
logging, model training and processing location are verified and recorded (T0.2). The factory
enforces that with an explicit configuration flag. No language is verified by implementing it.
"""

import asyncio
import base64
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from inai_backend.asr.base import (
    AsrError,
    AsrResult,
    AudioChunk,
    ProviderCapabilities,
    ResultKind,
)

log = logging.getLogger(__name__)

SARVAM_BASE_URL = "wss://api.sarvam.ai"
REALTIME_PATH = "/speech-to-text-realtime/ws"
# Documented: 16,000 bytes per audio_input frame on stream_type=fast (500 ms at 16 kHz).
MAX_FRAME_BYTES = 16_000
# Documented: the server closes a session with no audio for 60 s (close 1008).
INACTIVITY_TIMEOUT_S = 60.0
_FORMATS = {"pcm_s16le@16000": 16_000, "pcm_s16le@8000": 8_000}
_MAX_MALFORMED = 20


@dataclass(frozen=True)
class SarvamConfig:
    """Connection settings. ``api_key`` is server-side only and never logged."""

    api_key: str
    base_url: str = SARVAM_BASE_URL
    model: str = "saaras:v4"
    stream_type: str = "balanced"
    connect_timeout_s: float = 10.0
    finish_timeout_s: float = 10.0

    def __repr__(self) -> str:  # never expose the key in logs or tracebacks
        return f"SarvamConfig(base_url={self.base_url!r}, model={self.model!r}, api_key=***)"


def _error_for(code: str | None, status: int | None, close_code: int | None) -> AsrError:
    """Maps a Sarvam error (event code, HTTP-equivalent status or close code) to AsrError."""
    text = (code or "").lower()
    if text == "invalid_subscription_key" or status in (401, 403):
        return AsrError("auth_failed", retryable=False)
    if "rate" in text or "quota" in text or status == 429:
        return AsrError("throttled", retryable=True)
    if text in ("invalid_request", "invalid_model") or status in (400, 413) or close_code == 4000:
        return AsrError("invalid_request", retryable=False)
    if close_code == 1003:
        # Key, rate limit and quota all close with 1003; without an event code, treat as
        # throttling (retryable with backoff) rather than guessing an auth failure.
        return AsrError("throttled", retryable=True)
    if text == "inactivity_timeout" or status == 408 or close_code == 1008:
        return AsrError("inactivity_timeout", retryable=True)
    if (status is not None and status >= 500) or close_code == 1011:
        return AsrError("provider_internal", retryable=True)
    return AsrError("provider_error", retryable=True)


def _seconds_to_ms(value: Any) -> int | None:
    try:
        return round(float(value) * 1000) if value is not None else None
    except (TypeError, ValueError):
        return None


class SarvamAsrSession:
    def __init__(self, ws: ClientConnection, locale: str, config: SarvamConfig) -> None:
        self._ws = ws
        self._locale = locale
        self._config = config
        self._closed = False
        self._finishing = False
        self.request_id: str | None = None

    async def send_audio(self, chunk: AudioChunk) -> None:
        if self._closed or self._finishing:
            raise AsrError("session_closed")
        payload = chunk.payload
        try:
            for start in range(0, len(payload), MAX_FRAME_BYTES):
                piece = payload[start : start + MAX_FRAME_BYTES]
                frame = {"event": "audio_input", "audio": base64.b64encode(piece).decode("ascii")}
                await self._ws.send(json.dumps(frame))
        except ConnectionClosed as exc:
            self._closed = True
            raise AsrError("disconnected", retryable=True) from exc

    async def finish(self) -> None:
        """Asks Sarvam to finalise the pending utterance; results end at ``session.end``."""
        if self._closed or self._finishing:
            return
        self._finishing = True
        with contextlib.suppress(ConnectionClosed):
            await self._ws.send(json.dumps({"event": "end"}))

    async def abort(self) -> None:
        self._closed = True
        with contextlib.suppress(Exception):
            await self._ws.close()

    async def results(self) -> AsyncIterator[AsrResult]:
        malformed = 0
        try:
            while True:
                try:
                    timeout = self._config.finish_timeout_s if self._finishing else None
                    raw = await asyncio.wait_for(self._ws.recv(), timeout)
                except TimeoutError:
                    log.warning("sarvam_finish_timeout")
                    return
                except ConnectionClosed as exc:
                    self._raise_for_close(exc)
                    return
                if self._closed:
                    return
                message = self._parse(raw)
                if message is None:
                    malformed += 1
                    if malformed > _MAX_MALFORMED:
                        raise AsrError("malformed_responses", retryable=True)
                    continue
                event = message.get("event")
                if event == "session.begin":
                    rid = message.get("request_id")
                    self.request_id = rid if isinstance(rid, str) else None
                elif event in ("transcript.partial", "transcript.final"):
                    result = self._result(message)
                    if result is None:
                        malformed += 1
                        if malformed > _MAX_MALFORMED:
                            raise AsrError("malformed_responses", retryable=True)
                        continue
                    yield result
                elif event == "error":
                    if self._on_error(message):
                        return  # provider ended the session (inactivity): not a failure
                elif event == "session.end":
                    return
                # vad.*, config.updated, pong and unknown events carry nothing to persist.
        finally:
            self._closed = True
            with contextlib.suppress(Exception):
                await self._ws.close()

    @staticmethod
    def _parse(raw: str | bytes) -> dict[str, Any] | None:
        if isinstance(raw, bytes):
            return None  # the API sends JSON text frames only
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return value if isinstance(value, dict) else None

    def _result(self, message: dict[str, Any]) -> AsrResult | None:
        text = message.get("text")
        index = message.get("utterance_idx")
        if not isinstance(text, str) or not isinstance(index, int) or isinstance(index, bool):
            return None
        final = message.get("event") == "transcript.final"
        return AsrResult(
            kind=ResultKind.FINAL if final else ResultKind.PARTIAL,
            text=text,
            # Deterministic per provider session: one final per utterance.
            result_ordinal=index + 1,
            start_ms=_seconds_to_ms(message.get("start_s")) if final else None,
            end_ms=_seconds_to_ms(message.get("end_s")) if final else None,
            confidence=None,  # not emitted by this endpoint
            provider_locale=self._locale,
        )

    def _on_error(self, message: dict[str, Any]) -> bool:
        """Raises for fatal errors; returns True for a natural (inactivity) end."""
        code = message.get("code") if isinstance(message.get("code"), str) else None
        status = message.get("status_code")
        status = status if isinstance(status, int) and not isinstance(status, bool) else None
        if message.get("is_fatal") is True:
            if code == "inactivity_timeout":
                return True
            raise _error_for(code, status, None)
        # Non-fatal (for example chunk_too_large): the session stays open.
        log.warning("sarvam_nonfatal_error code=%s", code or "unknown")
        return False

    def _raise_for_close(self, exc: ConnectionClosed) -> None:
        received = exc.rcvd
        code = received.code if received is not None else None
        if code in (1000, 1001) and self._finishing:
            return
        if code == 1008:
            return  # documented inactivity close: the session simply ended
        if code is None:
            raise AsrError("disconnected", retryable=True) from exc
        if code in (1000, 1001):
            raise AsrError("disconnected", retryable=True) from exc
        raise _error_for(None, None, code) from exc


SarvamSession = SarvamAsrSession


class SarvamAsrProvider:
    def __init__(self, config: SarvamConfig) -> None:
        if not config.api_key:
            raise ValueError("a Sarvam API key is required")
        self._config = config

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_id="sarvam",
            supports_partials=self._config.stream_type != "simulated",
            supports_segment_offsets=True,  # return_timestamps=true
            audio_formats=tuple(_FORMATS),
            # No maximum session duration is documented: duration rotation stays off.
            max_session_duration_s=None,
            idle_timeout_s=INACTIVITY_TIMEOUT_S,
            rotation_overlap_ms=0,
        )

    def url(self, provider_locale: str, sample_rate: int) -> str:
        query = urlencode(
            {
                "language_code": provider_locale,
                "model": self._config.model,
                "stream_type": self._config.stream_type,
                "mode": "transcribe",
                "endpointing": "vad",
                "encoding": "linear16",
                "sample_rate": sample_rate,
                "return_timestamps": "true",
            }
        )
        return f"{self._config.base_url}{REALTIME_PATH}?{query}"

    async def open_session(self, provider_locale: str, audio_format: str) -> SarvamSession:
        rate = _FORMATS.get(audio_format)
        if rate is None:
            raise AsrError("unsupported_audio_format")
        try:
            ws = await connect(
                self.url(provider_locale, rate),
                additional_headers={"Api-Subscription-Key": self._config.api_key},
                open_timeout=self._config.connect_timeout_s,
                max_size=1 << 20,
                ping_interval=20,
            )
        except InvalidStatus as exc:
            raise _error_for(None, exc.response.status_code, None) from exc
        except TimeoutError as exc:
            raise AsrError("connect_timeout", retryable=True) from exc
        except (InvalidHandshake, OSError) as exc:
            raise AsrError("connect_failed", retryable=True) from exc
        return SarvamSession(ws, provider_locale, self._config)
