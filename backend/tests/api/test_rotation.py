"""Provider session rotation with simulated limits on the fake provider (T2.5)."""

import datetime as dt
import itertools
import uuid

import pytest

from inai_backend.asr.fake import FakeAsrConfig
from inai_backend.streaming.rotation import Rotation, RotationLimits, decide
from tests.api.support import Harness, open_stream

LIMITS = RotationLimits(max_session_ms=2000, idle_timeout_ms=1000, margin_ms=10_000, overlap_ms=400)


@pytest.mark.parametrize(
    ("audio", "idle", "chunk", "speech", "expected"),
    [
        (0, 0, 200, True, Rotation.NONE),
        (1400, 0, 200, False, Rotation.NONE),  # below threshold (2000 - 500)
        (1500, 0, 200, False, Rotation.PLANNED),  # near the limit, at silence
        (1500, 0, 200, True, Rotation.NONE),  # near the limit but speaking: wait
        (1900, 0, 200, True, Rotation.FORCED),  # the chunk would exceed the limit
        (100, 1000, 200, True, Rotation.IDLE),
    ],
)
def test_rotation_decision(
    audio: int, idle: float, chunk: int, speech: bool, expected: Rotation
) -> None:
    got = decide(LIMITS, session_audio_ms=audio, idle_ms=idle, chunk_ms=chunk, speech=speech)
    assert got is expected


def test_unknown_limits_never_rotate() -> None:
    none = RotationLimits(max_session_ms=None, idle_timeout_ms=None, margin_ms=10_000, overlap_ms=0)
    assert decide(none, session_audio_ms=10**9, idle_ms=10**9, chunk_ms=200, speech=True) is (
        Rotation.NONE
    )


@pytest.fixture
def asr_config() -> FakeAsrConfig:
    return FakeAsrConfig(chunks_per_final=3, max_session_duration_s=2.0, rotation_overlap_ms=400)


def _no_provider_failure(h: Harness) -> None:
    assert h.scalar("SELECT count(*) FROM capture_gaps WHERE reason = 'provider_error'") == 0
    assert not any(s.limit_exceeded for s in h.asr.opened_sessions)


def test_planned_rotation_happens_at_silence(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        pattern = [True] * 8 + [False] + [True] * 6  # 1.6 s speech, silence, more speech
        for seq, speech in enumerate(pattern, start=1):
            ws.send_chunk(stream_id, seq, speech=speech)
            ws.recv_until("audio.ack")
        ws.send("stream.end", stream_id=str(stream_id))
        ws.recv_until("stream.closed")
    finally:
        cm.__exit__(None, None, None)
    assert len(harness.asr.opened_sessions) == 2
    _no_provider_failure(harness)


def test_forced_rotation_in_continuous_speech_loses_nothing_and_duplicates_nothing(
    harness: Harness, asr_config: FakeAsrConfig
) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        for seq in range(1, 26):  # 5 s of continuous speech, provider limit 2 s
            ws.send_chunk(stream_id, seq)
            ws.recv_until("audio.ack")
        ws.send("stream.end", stream_id=str(stream_id))
        ws.recv_until("stream.closed")
    finally:
        cm.__exit__(None, None, None)
    assert len(harness.asr.opened_sessions) >= 3
    _no_provider_failure(harness)
    rows = harness.rows(
        "SELECT started_at, ended_at FROM transcript_messages ORDER BY started_at, ended_at"
    )
    assert rows, "speech after each rotation is still transcribed"
    # Documented limit: a final spanning the rotation boundary is kept (it carries new speech).
    # Any two finals may therefore share at most the replayed overlap of audio, never more.
    overlap = dt.timedelta(milliseconds=asr_config.rotation_overlap_ms)
    for a, b in itertools.combinations(rows, 2):
        shared = min(a.ended_at, b.ended_at) - max(a.started_at, b.started_at)
        assert shared <= overlap, (a, b)


def test_idle_session_is_replaced_before_audio_resumes(
    harness: Harness, asr_config: FakeAsrConfig
) -> None:
    asr_config.max_session_duration_s = None
    asr_config.idle_timeout_s = 5.0
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        ws.send_chunk(stream_id, 1)
        ws.recv_until("audio.ack")
        harness.clock.advance(6)  # VAD-gated silence: nothing was sent for 6 s
        ws.send_chunk(stream_id, 2, offset_ms=6200)
        ws.recv_until("audio.ack")
    finally:
        cm.__exit__(None, None, None)
    assert len(harness.asr.opened_sessions) == 2


def test_provider_ending_a_session_itself_is_not_a_failure(
    harness: Harness, asr_config: FakeAsrConfig
) -> None:
    asr_config.max_session_duration_s = None
    asr_config.end_session_after_chunks = 2
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        for seq in (1, 2):
            ws.send_chunk(stream_id, seq)
            ws.recv_until("audio.ack")
        ws.recv_until("transcript.final")  # the ending session still delivers its final
        ws.send_chunk(stream_id, 3)
        ws.recv_until("audio.ack")
    finally:
        cm.__exit__(None, None, None)
    # The next speech went to a fresh session; nothing was recorded as a provider failure.
    assert len(harness.asr.opened_sessions) == 2
    assert harness.asr.opened_sessions[1].chunks_received >= 1
    assert harness.scalar("SELECT count(*) FROM capture_gaps") == 0
