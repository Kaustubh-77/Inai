"""Local sherpa-onnx adapter. The unit tests use a scripted recogniser double (no model, no
sherpa-onnx package, synthetic audio only). The last test decodes the model's own published
sample through the real recogniser and runs only when INAI_SHERPA_MODEL_DIR points at the
checksum-verified model (it is skipped in CI)."""

import asyncio
import hashlib
import os
import wave
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from inai_backend.asr import ProviderNotAllowed, create_provider
from inai_backend.asr.base import AsrError, AsrResult, AudioChunk, ResultKind
from inai_backend.asr.sherpa import (
    AUDIO_FORMAT,
    ZIPFORMER_EN_2023_06_26,
    ModelFile,
    ModelPaths,
    ModelSpec,
    ModelVerificationError,
    SherpaAsrProvider,
    SherpaConfig,
    correct_spellings,
    pcm16_to_float,
    sentence_case,
    verify_model,
)

# --- test doubles -----------------------------------------------------------------------------


@dataclass
class Step:
    """What the double reports after a chunk has been decoded."""

    text: str = ""
    endpoint: bool = False
    start_time: float = 0.0
    timestamps: Sequence[float] = ()


@dataclass
class _Result:
    text: str
    start_time: float
    timestamps: Sequence[float]


@dataclass
class _Stream:
    accepted: list[int] = field(default_factory=list)
    finished: bool = False

    def accept_waveform(self, sample_rate: float, waveform: list[float]) -> None:
        assert sample_rate == 16_000
        assert all(-1.0 <= s <= 1.0 for s in waveform)
        self.accepted.append(len(waveform))

    def input_finished(self) -> None:
        self.finished = True


class ScriptedRecognizer:
    """Replays ``steps`` in order, one per decode call; records resets."""

    def __init__(self, steps: list[Step], fail_on_call: int | None = None) -> None:
        self.steps = steps
        self.calls = 0
        self.resets = 0
        self.fail_on_call = fail_on_call
        self.current = Step()
        self.streams: list[_Stream] = []

    def create_stream(self) -> _Stream:
        stream = _Stream()
        self.streams.append(stream)
        return stream

    def is_ready(self, s: Any) -> bool:
        return bool(s.accepted) and len(s.accepted) > self.calls

    def decode_stream(self, s: Any) -> None:
        self.calls += 1
        if self.fail_on_call is not None and self.calls == self.fail_on_call:
            raise RuntimeError("decoder exploded")
        if self.steps:
            self.current = self.steps.pop(0)

    def get_result_all(self, s: Any) -> _Result:
        return _Result(self.current.text, self.current.start_time, self.current.timestamps)

    def is_endpoint(self, s: Any) -> bool:
        return self.current.endpoint

    def reset(self, s: Any) -> None:
        self.resets += 1
        self.current = Step()


def _spec_for(tmp: Path) -> ModelSpec:
    """A spec whose files exist in ``tmp`` with correct published-style checksums."""
    files = []
    for name in ("enc.onnx", "dec.onnx", "join.onnx"):
        data = name.encode() * 10
        (tmp / name).write_bytes(data)
        files.append(ModelFile(name, len(data), "sha256", hashlib.sha256(data).hexdigest()))
    tokens = b"<blk> 0\n"
    (tmp / "tokens.txt").write_bytes(tokens)
    blob = hashlib.sha1(b"blob %d\0" % len(tokens) + tokens, usedforsecurity=False).hexdigest()
    return ModelSpec("test/repo", "rev", *files, ModelFile("tokens.txt", 8, "git-blob-sha1", blob))


def _provider(tmp: Path, recognizer: ScriptedRecognizer) -> SherpaAsrProvider:
    spec = _spec_for(tmp)
    return SherpaAsrProvider(
        SherpaConfig(model_dir=tmp, spec=spec), factory=lambda paths, threads: recognizer
    )


def _chunk(seq: int, samples: int = 3200) -> AudioChunk:
    return AudioChunk(seq, (seq - 1) * 200, 200, True, b"\x10\x00" * samples)


async def _collect(session: Any) -> list[AsrResult]:
    return [r async for r in session.results()]


# --- audio conversion and text --------------------------------------------------------------


def test_pcm16_is_converted_to_normalised_floats() -> None:
    assert pcm16_to_float(b"\x00\x00\xff\x7f\x00\x80") == [0.0, 32767 / 32768, -1.0]
    with pytest.raises(AsrError) as err:
        pcm16_to_float(b"\x00")
    assert err.value.code == "invalid_audio"


def test_sentence_case_makes_upper_case_model_output_readable() -> None:
    assert sentence_case(" AFTER EARLY NIGHTFALL I'M HERE AND I SAW ") == (
        "After early nightfall I'm here and I saw"
    )
    assert sentence_case("   ") == ""


@pytest.mark.parametrize(
    ("raw", "corrected", "caption"),
    [
        ("TO DAY", "TODAY", "Today"),
        ("TO MORROW", "TOMORROW", "Tomorrow"),
        ("TO NIGHT", "TONIGHT", "Tonight"),
        ("HULLO", "HELLO", "Hello"),
        ("HALLO", "HELLO", "Hello"),
        ("HOLLO", "HELLO", "Hello"),
        ("HALLO HOW ARE YOU TO DAY", "HELLO HOW ARE YOU TODAY", "Hello how are you today"),
        ("SEE YOU TO MORROW OR TO NIGHT", "SEE YOU TOMORROW OR TONIGHT", None),
    ],
)
def test_archaic_spellings_are_corrected(raw: str, corrected: str, caption: str | None) -> None:
    assert correct_spellings(raw) == corrected
    if caption is not None:
        assert sentence_case(correct_spellings(raw)) == caption


def test_corrections_ignore_letter_case_and_extra_spaces() -> None:
    assert correct_spellings("to day") == "TODAY"
    assert correct_spellings("  Hallo   To  Night ") == "HELLO TONIGHT"
    assert correct_spellings("") == ""


@pytest.mark.parametrize(
    "raw",
    [
        "TO DAYS",  # whole words only
        "TODAY",  # already correct
        "INTO DAY",
        "TO",
        "DAY",
        "HALLOW",  # a real word: not mapped
        "HALLOWED GROUND",
        "HALLOWEEN",
        "HOLLOW",
        "HULLOS",
    ],
)
def test_corrections_match_whole_words_only(raw: str) -> None:
    assert correct_spellings(raw) == raw


@pytest.mark.parametrize("raw", ["IN E", "IN EI", "INAY", "IN LIFE", "IN AI", "HELLO IN E HOW"])
def test_product_name_approximations_are_not_guessed(raw: str) -> None:
    assert correct_spellings(raw) == raw


# --- model verification ---------------------------------------------------------------------


def test_verify_model_accepts_matching_files(tmp_path: Path) -> None:
    paths = verify_model(tmp_path, _spec_for(tmp_path))
    assert paths == ModelPaths(
        tmp_path / "enc.onnx",
        tmp_path / "dec.onnx",
        tmp_path / "join.onnx",
        tmp_path / "tokens.txt",
    )


@pytest.mark.parametrize("problem", ["missing", "size", "content"])
def test_verify_model_refuses_missing_resized_or_altered_files(
    tmp_path: Path, problem: str
) -> None:
    spec = _spec_for(tmp_path)
    target = tmp_path / "enc.onnx"
    if problem == "missing":
        target.unlink()
    elif problem == "size":
        target.write_bytes(b"x")
    else:
        data = target.read_bytes()
        target.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    with pytest.raises(ModelVerificationError):
        verify_model(tmp_path, spec)

    def never(paths: ModelPaths, threads: int) -> ScriptedRecognizer:
        raise AssertionError("the recogniser must not load an unverified model")

    with pytest.raises(ModelVerificationError):
        SherpaAsrProvider(SherpaConfig(model_dir=tmp_path, spec=spec), factory=never)


def test_pinned_spec_matches_the_published_revision() -> None:
    spec = ZIPFORMER_EN_2023_06_26
    assert spec.revision == "672fbf1b30579d6585301139bb363f42a0ad4a24"
    assert spec.encoder.digest == "563fde436d16cf7607cf408cd6b30909819d03162652ef389c2450ced3f45ac1"
    assert {f.algorithm for f in spec.files} == {"sha256", "git-blob-sha1"}


# --- factory and capabilities ---------------------------------------------------------------


def test_factory_needs_a_model_dir_and_fake_stays_the_default_choice() -> None:
    with pytest.raises(ProviderNotAllowed):
        create_provider("sherpa", env={})
    with pytest.raises(ModelVerificationError):
        create_provider("sherpa", env={"INAI_SHERPA_MODEL_DIR": "/nonexistent-model-dir"})
    assert create_provider("fake", env={}).capabilities.provider_id == "fake"


def test_capabilities_are_declared(tmp_path: Path) -> None:
    caps = _provider(tmp_path, ScriptedRecognizer([])).capabilities
    assert caps.provider_id == "sherpa"
    assert caps.audio_formats == (AUDIO_FORMAT,) == ("pcm_s16le@16000",)
    assert caps.supports_partials and caps.supports_segment_offsets
    assert caps.max_session_duration_s is None and caps.idle_timeout_s is None


def test_unsupported_audio_format_is_refused(tmp_path: Path) -> None:
    provider = _provider(tmp_path, ScriptedRecognizer([]))
    with pytest.raises(AsrError) as err:
        asyncio.run(provider.open_session("en", "pcm_s16le@8000"))
    assert err.value.code == "unsupported_audio_format"


# --- streaming behaviour ----------------------------------------------------------------------


def test_partials_then_endpoint_final_with_provider_offsets(tmp_path: Path) -> None:
    rec = ScriptedRecognizer(
        [
            Step("HELLO"),
            Step("HELLO"),  # unchanged: no duplicate partial
            Step("HELLO THERE"),
            Step("HELLO THERE", endpoint=True, start_time=1.0, timestamps=[0.2, 0.6, 1.0]),
            Step("SECOND"),
        ]
    )
    provider = _provider(tmp_path, rec)

    async def main() -> list[AsrResult]:
        session = await provider.open_session("en", AUDIO_FORMAT)
        for seq in range(1, 6):
            await session.send_audio(_chunk(seq))
        await session.finish()
        return await _collect(session)

    results = asyncio.run(main())
    kinds = [(r.kind, r.text) for r in results]
    assert kinds == [
        (ResultKind.PARTIAL, "Hello"),
        (ResultKind.PARTIAL, "Hello there"),
        (ResultKind.FINAL, "Hello there"),
        (ResultKind.PARTIAL, "Second"),
        (ResultKind.FINAL, "Second"),  # flushed by finish
    ]
    final = results[2]
    assert (final.start_ms, final.end_ms) == (1200, 2040)  # segment start + token times
    assert final.confidence is None and final.provider_locale == "en"
    assert rec.resets == 1
    ordinals = [r.result_ordinal for r in results]
    assert ordinals == sorted(ordinals) and len(set(ordinals)) == len(ordinals)
    stream = rec.streams[0]
    assert stream.finished and stream.accepted[-1] == 8000  # 0.5 s tail padding on finish


def test_partials_and_finals_are_corrected_the_same_way(tmp_path: Path) -> None:
    rec = ScriptedRecognizer(
        [
            Step("HULLO"),
            Step("HULLO IN E"),
            Step("HULLO IN E HOW ARE YOU TO"),
            Step("HULLO IN E HOW ARE YOU TO DAY"),
            Step("HULLO IN E HOW ARE YOU TO DAY", endpoint=True, timestamps=[0.1, 1.5]),
            Step("HALLOW"),
        ]
    )
    provider = _provider(tmp_path, rec)

    async def main() -> list[AsrResult]:
        session = await provider.open_session("en", AUDIO_FORMAT)
        for seq in range(1, 7):
            await session.send_audio(_chunk(seq))
        await session.finish()
        return await _collect(session)

    assert [(r.kind, r.text) for r in asyncio.run(main())] == [
        (ResultKind.PARTIAL, "Hello"),
        (ResultKind.PARTIAL, "Hello in e"),
        (ResultKind.PARTIAL, "Hello in e how are you to"),
        (ResultKind.PARTIAL, "Hello in e how are you today"),
        (ResultKind.FINAL, "Hello in e how are you today"),
        (ResultKind.PARTIAL, "Hallow"),  # a real word: not mapped
        (ResultKind.FINAL, "Hallow"),
    ]


def test_endpoint_without_text_produces_no_final(tmp_path: Path) -> None:
    rec = ScriptedRecognizer([Step("", endpoint=True)])
    provider = _provider(tmp_path, rec)

    async def main() -> list[AsrResult]:
        session = await provider.open_session("en", AUDIO_FORMAT)
        await session.send_audio(_chunk(1))
        await session.finish()
        return await _collect(session)

    assert asyncio.run(main()) == []
    assert rec.resets == 1


def test_final_without_timestamps_leaves_timing_to_the_server(tmp_path: Path) -> None:
    rec = ScriptedRecognizer([Step("WORDS", endpoint=True)])
    provider = _provider(tmp_path, rec)

    async def main() -> list[AsrResult]:
        session = await provider.open_session("en", AUDIO_FORMAT)
        await session.send_audio(_chunk(1))
        await session.finish()
        return await _collect(session)

    (final,) = asyncio.run(main())
    assert final.kind is ResultKind.FINAL and final.start_ms is None and final.end_ms is None


def test_decoder_failure_surfaces_as_asr_error_for_gap_recording(tmp_path: Path) -> None:
    rec = ScriptedRecognizer([Step("PART")], fail_on_call=2)
    provider = _provider(tmp_path, rec)

    async def main() -> tuple[list[AsrResult], AsrError]:
        session = await provider.open_session("en", AUDIO_FORMAT)
        await session.send_audio(_chunk(1))
        await session.send_audio(_chunk(2))  # decoder raises here
        seen: list[AsrResult] = []
        with pytest.raises(AsrError) as err:
            async for r in session.results():
                seen.append(r)
        with pytest.raises(AsrError):
            await session.send_audio(_chunk(3))  # session is closed after a failure
        return seen, err.value

    seen, error = asyncio.run(main())
    assert [r.text for r in seen] == ["Part"]
    assert error.code == "provider_internal" and error.retryable


def test_abort_ends_results_and_closes_the_session(tmp_path: Path) -> None:
    provider = _provider(tmp_path, ScriptedRecognizer([]))

    async def main() -> list[AsrResult]:
        session = await provider.open_session("en", AUDIO_FORMAT)
        await session.abort()
        with pytest.raises(AsrError) as err:
            await session.send_audio(_chunk(1))
        assert err.value.code == "session_closed"
        await session.finish()  # no-op after abort
        return await _collect(session)

    assert asyncio.run(main()) == []


def test_each_session_gets_its_own_stream(tmp_path: Path) -> None:
    rec = ScriptedRecognizer([])
    provider = _provider(tmp_path, rec)

    async def main() -> None:
        await provider.open_session("en", AUDIO_FORMAT)
        await provider.open_session("en", AUDIO_FORMAT)

    asyncio.run(main())
    assert len(rec.streams) == 2


# --- real model (local only) ----------------------------------------------------------------

MODEL_DIR = os.environ.get("INAI_SHERPA_MODEL_DIR", "")


@pytest.mark.skipif(not MODEL_DIR, reason="INAI_SHERPA_MODEL_DIR not set (real model test)")
def test_real_model_transcribes_its_published_sample() -> None:
    """Decodes the model's own published LibriSpeech sample (test_wavs/0.wav, not user audio)
    in 200 ms chunks, as the device sends them, through the real sherpa-onnx recogniser."""
    model_dir = Path(MODEL_DIR)
    sample = model_dir / "test_wavs" / "0.wav"
    with wave.open(str(sample), "rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 16_000)
        pcm = w.readframes(w.getnframes())
    provider = SherpaAsrProvider(SherpaConfig(model_dir=model_dir))
    step = 6400  # 200 ms of 16 kHz 16-bit mono

    async def main() -> list[AsrResult]:
        session = await provider.open_session("en", AUDIO_FORMAT)
        for i, start in enumerate(range(0, len(pcm), step), start=1):
            piece = pcm[start : start + step]
            await session.send_audio(AudioChunk(i, (i - 1) * 200, len(piece) // 32, True, piece))
        await session.finish()
        return await _collect(session)

    results = asyncio.run(main())
    finals = [r for r in results if r.kind is ResultKind.FINAL]
    partials = [r for r in results if r.kind is ResultKind.PARTIAL]
    text = " ".join(r.text for r in finals).lower()
    print("partials:", len(partials), "finals:", [(r.text, r.start_ms, r.end_ms) for r in finals])
    assert partials, "streaming partials expected"
    assert "after early nightfall the yellow lamps would light up" in text
    for r in finals:  # provider offsets within the 6.6 s sample plus 0.5 s tail padding
        assert r.start_ms is not None and r.end_ms is not None
        assert 0 <= r.start_ms < r.end_ms <= 7200


# --- test server provider selection ---------------------------------------------------------


def test_test_server_defaults_to_the_unchanged_fake_provider() -> None:
    from inai_backend.asr.fake import FakeAsrProvider
    from tests.e2e.fake_stream_server import provider_and_catalog

    provider, catalog = provider_and_catalog("fake")
    assert isinstance(provider, FakeAsrProvider)
    assert provider.config.chunks_per_final == 3
    (entry,) = catalog.verified()
    assert (entry.app_code, entry.provider_id, entry.display_name_en) == ("en", "fake", "English")


def test_sherpa_catalog_entry_is_labelled_as_an_unvalidated_evaluation() -> None:
    from tests.e2e.fake_stream_server import sherpa_catalog

    (entry,) = sherpa_catalog().verified()
    assert (entry.app_code, entry.provider_id, entry.provider_locale) == ("en", "sherpa", "en")
    assert entry.status.value == "verified_limited"
    assert "test model" in entry.display_name_en
    assert "not validated" in entry.limitations and "no audio" in entry.limitations
    assert '"hello"' in entry.limitations and '"today"' in entry.limitations
    assert "product names" in entry.limitations and "misspelled" in entry.limitations


def test_test_server_refuses_sherpa_without_a_verified_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.e2e.fake_stream_server import provider_and_catalog

    monkeypatch.delenv("INAI_SHERPA_MODEL_DIR", raising=False)
    with pytest.raises(ProviderNotAllowed):
        provider_and_catalog("sherpa")
    with pytest.raises(ValueError):
        provider_and_catalog("sarvam")
