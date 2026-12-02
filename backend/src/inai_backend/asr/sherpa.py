"""Local open-source streaming ASR: sherpa-onnx with a streaming Zipformer transducer (English).

Audio is decoded inside this process on the server's CPU. It is never written to disk, logged or
sent to any external service, and no API key or paid service is involved. The model files are
not part of the repository: they are downloaded separately, pinned to a model revision, and
checked here against the checksums published for that revision before they are loaded.

The pinned model was trained on read US English (LibriSpeech). Its accuracy on Indian English and
on conversational speech is not validated, so a catalog entry that offers it must say so.

``sherpa-onnx`` is an optional dependency (``uv sync --extra sherpa``); it is imported only when
the real recognizer is created, so the default backend and CI never need it.
"""

import array
import asyncio
import hashlib
import logging
import sys
import threading
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from inai_backend.asr.base import (
    AsrError,
    AsrResult,
    AudioChunk,
    ProviderCapabilities,
    ResultKind,
)

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
AUDIO_FORMAT = "pcm_s16le@16000"
# Zero padding fed on finish so the recogniser flushes its last frames (as sherpa-onnx documents).
_TAIL_PADDING_S = 0.5
# Output frame of the Zipformer transducer: 10 ms feature shift x subsampling factor 4.
_TOKEN_FRAME_MS = 40


@dataclass(frozen=True)
class ModelFile:
    name: str
    size: int
    # "sha256" for Git LFS files (the published LFS object id) or "git-blob-sha1" for small
    # files stored directly in Git (the published blob id).
    algorithm: str
    digest: str


@dataclass(frozen=True)
class ModelSpec:
    repo: str
    revision: str
    encoder: ModelFile
    decoder: ModelFile
    joiner: ModelFile
    tokens: ModelFile

    @property
    def files(self) -> tuple[ModelFile, ...]:
        return (self.encoder, self.decoder, self.joiner, self.tokens)


# https://huggingface.co/csukuangfj/sherpa-onnx-streaming-zipformer-en-2023-06-26, checksums as
# published by the Hugging Face tree API for this revision (checked 2026-12-01).
ZIPFORMER_EN_2023_06_26 = ModelSpec(
    repo="csukuangfj/sherpa-onnx-streaming-zipformer-en-2023-06-26",
    revision="672fbf1b30579d6585301139bb363f42a0ad4a24",
    encoder=ModelFile(
        "encoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx",
        71_083_163,
        "sha256",
        "563fde436d16cf7607cf408cd6b30909819d03162652ef389c2450ced3f45ac1",
    ),
    decoder=ModelFile(
        "decoder-epoch-99-avg-1-chunk-16-left-128.onnx",
        2_092_621,
        "sha256",
        "7bf787f90b194b307e5a4ad6a34fadb4e748304c35f78a8d66358a05b13ee6ef",
    ),
    joiner=ModelFile(
        "joiner-epoch-99-avg-1-chunk-16-left-128.int8.onnx",
        259_335,
        "sha256",
        "d944208d660d67c8d72cd2acaeac971fa5ceb8c80e76c1968148846fedd6e297",
    ),
    tokens=ModelFile(
        "tokens.txt", 5_048, "git-blob-sha1", "b4d1bf82e68de1354f2a3f5fd51094d61d65c77c"
    ),
)


class ModelVerificationError(RuntimeError):
    """A model file is missing or does not match its published checksum."""


def _digest(path: Path, algorithm: str) -> str:
    if algorithm == "sha256":
        h = hashlib.sha256()
    elif algorithm == "git-blob-sha1":
        h = hashlib.sha1(usedforsecurity=False)
        h.update(f"blob {path.stat().st_size}\0".encode())
    else:
        raise ModelVerificationError(f"unknown checksum algorithm {algorithm!r}")
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


@dataclass(frozen=True)
class ModelPaths:
    encoder: Path
    decoder: Path
    joiner: Path
    tokens: Path


def verify_model(model_dir: Path, spec: ModelSpec = ZIPFORMER_EN_2023_06_26) -> ModelPaths:
    """Checks every model file's size and published checksum; raises before anything is loaded."""
    for f in spec.files:
        path = model_dir / f.name
        if not path.is_file():
            raise ModelVerificationError(f"model file missing: {f.name}")
        if path.stat().st_size != f.size:
            raise ModelVerificationError(f"model file has the wrong size: {f.name}")
        if _digest(path, f.algorithm) != f.digest:
            raise ModelVerificationError(f"model file checksum mismatch: {f.name}")
    return ModelPaths(
        encoder=model_dir / spec.encoder.name,
        decoder=model_dir / spec.decoder.name,
        joiner=model_dir / spec.joiner.name,
        tokens=model_dir / spec.tokens.name,
    )


class RecognizerResult(Protocol):
    @property
    def text(self) -> str: ...

    @property
    def start_time(self) -> float: ...

    @property
    def timestamps(self) -> Sequence[float]: ...


class Recognizer(Protocol):
    """The subset of ``sherpa_onnx.OnlineRecognizer`` used here (a test double implements it)."""

    def create_stream(self) -> Any: ...

    def is_ready(self, s: Any) -> bool: ...

    def decode_stream(self, s: Any) -> None: ...

    def get_result_all(self, s: Any) -> RecognizerResult: ...

    def is_endpoint(self, s: Any) -> bool: ...

    def reset(self, s: Any) -> None: ...


RecognizerFactory = Callable[[ModelPaths, int], Recognizer]


def _load_sherpa(paths: ModelPaths, num_threads: int) -> Recognizer:
    try:
        import sherpa_onnx
    except ImportError as exc:  # pragma: no cover - depends on the optional extra
        raise RuntimeError("sherpa-onnx is not installed (uv sync --extra sherpa)") from exc
    recognizer: Recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=str(paths.tokens),
        encoder=str(paths.encoder),
        decoder=str(paths.decoder),
        joiner=str(paths.joiner),
        num_threads=num_threads,
        sample_rate=SAMPLE_RATE,
        feature_dim=80,
        decoding_method="greedy_search",
        # Endpoints end an utterance: 2.4 s of silence with no speech, 1.2 s of silence after
        # speech, or 20 s of continuous speech (sherpa-onnx defaults).
        enable_endpoint_detection=True,
        rule1_min_trailing_silence=2.4,
        rule2_min_trailing_silence=1.2,
        rule3_min_utterance_length=20.0,
    )
    return recognizer


def pcm16_to_float(payload: bytes) -> list[float]:
    """Little-endian signed 16-bit mono PCM to floats in [-1, 1] (what sherpa-onnx expects)."""
    if len(payload) % 2:
        raise AsrError("invalid_audio")
    samples = array.array("h")
    samples.frombytes(payload)
    if sys.byteorder == "big":
        samples.byteswap()
    return [s / 32768.0 for s in samples]


# The pinned model was trained on LibriSpeech, whose 19th-century source texts write "to-day" as
# TO DAY and "hello" as HULLO/HALLO/HOLLO; the model reproduces those spellings. Whole-word
# corrections only: HALLOW is a real word and is left alone, and no approximation of a product
# name (for example IN E or IN EI for "Inai") is guessed at.
_SPELLING_CORRECTIONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("TO", "DAY"), "TODAY"),
    (("TO", "MORROW"), "TOMORROW"),
    (("TO", "NIGHT"), "TONIGHT"),
    (("HULLO",), "HELLO"),
    (("HALLO",), "HELLO"),
    (("HOLLO",), "HELLO"),
)


def correct_spellings(text: str) -> str:
    """Applies the whole-word corrections above to recogniser output (any letter case).

    Returns upper-case words separated by single spaces, the form the model emits."""
    words = text.upper().split()
    out: list[str] = []
    i = 0
    while i < len(words):
        for source, target in _SPELLING_CORRECTIONS:
            if tuple(words[i : i + len(source)]) == source:
                out.append(target)
                i += len(source)
                break
        else:
            out.append(words[i])
            i += 1
    return " ".join(out)


def sentence_case(text: str) -> str:
    """The model emits upper-case words; captions are easier to read in sentence case."""
    words = text.strip().lower().split()
    if not words:
        return ""
    words = ["I" if w == "i" else ("I" + w[1:] if w.startswith("i'") else w) for w in words]
    first = words[0]
    words[0] = first[:1].upper() + first[1:]
    return " ".join(words)


_DONE = object()


class SherpaAsrSession:
    def __init__(
        self, recognizer: Recognizer, lock: threading.Lock, stream: Any, locale: str
    ) -> None:
        self._rec = recognizer
        self._lock = lock
        self._stream = stream
        self._locale = locale
        self._queue: asyncio.Queue[object] = asyncio.Queue()
        self._ordinal = 0
        self._last_partial = ""
        self._closed = False
        self._finishing = False

    async def send_audio(self, chunk: AudioChunk) -> None:
        if self._closed or self._finishing:
            raise AsrError("session_closed")
        samples = pcm16_to_float(chunk.payload)
        await self._run(samples, final=False)

    async def finish(self) -> None:
        if self._closed or self._finishing:
            return
        self._finishing = True
        await self._run([0.0] * int(_TAIL_PADDING_S * SAMPLE_RATE), final=True)
        self._closed = True
        self._queue.put_nowait(_DONE)

    async def abort(self) -> None:
        self._closed = True
        self._queue.put_nowait(_DONE)

    async def results(self) -> AsyncIterator[AsrResult]:
        while True:
            item = await self._queue.get()
            if item is _DONE:
                return
            if isinstance(item, AsrError):
                raise item
            assert isinstance(item, AsrResult)
            yield item

    async def _run(self, samples: list[float], final: bool) -> None:
        try:
            results = await asyncio.to_thread(self._decode, samples, final)
        except Exception as exc:
            # Type only: never log audio or recognised text. The handler records the
            # unfinalised audio as a capture gap and opens a new session on the next speech.
            log.error("sherpa_decode_failed type=%s", type(exc).__name__)
            self._closed = True
            self._queue.put_nowait(AsrError("provider_internal", retryable=True))
            return
        for result in results:
            self._queue.put_nowait(result)

    def _decode(self, samples: list[float], final: bool) -> list[AsrResult]:
        """Runs in a worker thread. One recogniser is shared, so decoding is serialised."""
        out: list[AsrResult] = []
        with self._lock:
            if samples:
                self._stream.accept_waveform(SAMPLE_RATE, samples)
            if final:
                self._stream.input_finished()
            while self._rec.is_ready(self._stream):
                self._rec.decode_stream(self._stream)
            result = self._rec.get_result_all(self._stream)
            # Same correction for partials and finals, so a final never contradicts its partials.
            text = sentence_case(correct_spellings(result.text))
            if final or self._rec.is_endpoint(self._stream):
                if text:
                    out.append(self._final(text, result))
                if not final:
                    self._rec.reset(self._stream)
                self._last_partial = ""
            elif text and text != self._last_partial:
                self._last_partial = text
                self._ordinal += 1
                out.append(
                    AsrResult(
                        kind=ResultKind.PARTIAL,
                        text=text,
                        result_ordinal=self._ordinal,
                        provider_locale=self._locale,
                    )
                )
        return out

    def _final(self, text: str, result: RecognizerResult) -> AsrResult:
        # start_time: seconds from the start of this stream to the segment; timestamps: token
        # times in seconds from the segment start. Both are provider (session) audio time.
        stamps = list(result.timestamps)
        start_ms = end_ms = None
        if stamps:
            start_ms = round((result.start_time + stamps[0]) * 1000)
            end_ms = round((result.start_time + stamps[-1]) * 1000) + _TOKEN_FRAME_MS
        self._ordinal += 1
        return AsrResult(
            kind=ResultKind.FINAL,
            text=text,
            result_ordinal=self._ordinal,
            start_ms=start_ms,
            end_ms=end_ms,
            confidence=None,  # greedy search gives no calibrated confidence
            provider_locale=self._locale,
        )


@dataclass(frozen=True)
class SherpaConfig:
    model_dir: Path
    num_threads: int = 2
    spec: ModelSpec = ZIPFORMER_EN_2023_06_26


class SherpaAsrProvider:
    def __init__(self, config: SherpaConfig, factory: RecognizerFactory | None = None) -> None:
        paths = verify_model(config.model_dir, config.spec)
        self._recognizer = (factory or _load_sherpa)(paths, config.num_threads)
        self._lock = threading.Lock()

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_id="sherpa",
            supports_partials=True,
            supports_segment_offsets=True,
            audio_formats=(AUDIO_FORMAT,),
            # Local recogniser: no session duration limit and no idle timeout.
            max_session_duration_s=None,
            idle_timeout_s=None,
            rotation_overlap_ms=0,
        )

    async def open_session(self, provider_locale: str, audio_format: str) -> SherpaAsrSession:
        if audio_format != AUDIO_FORMAT:
            raise AsrError("unsupported_audio_format")
        stream = await asyncio.to_thread(self._create_stream)
        return SherpaAsrSession(self._recognizer, self._lock, stream, provider_locale)

    def _create_stream(self) -> Any:
        with self._lock:
            return self._recognizer.create_stream()


def create_sherpa_provider(env: Mapping[str, str]) -> SherpaAsrProvider:
    model_dir = env.get("INAI_SHERPA_MODEL_DIR", "").strip()
    if not model_dir:
        raise ValueError("INAI_SHERPA_MODEL_DIR must point to the verified model directory")
    return SherpaAsrProvider(SherpaConfig(model_dir=Path(model_dir)))
