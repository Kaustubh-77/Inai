"""Server-side 400 ms pre-roll through the real WebSocket handler, with a recording provider
double (synthetic audio only). It checks what each provider session actually received: lead-in
order, each chunk exactly once, no audio across sessions, pauses, gaps or reconnects, and
unchanged sequence validation and timestamps."""

import datetime as dt
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from inai_backend.app import create_app
from inai_backend.asr.base import AudioChunk
from inai_backend.asr.fake import FakeAsrConfig, FakeAsrProvider, FakeAsrSession
from inai_backend.clock import ManualClock
from inai_backend.config import Settings
from inai_backend.db.session import Database
from inai_backend.languages.catalog import LanguageCatalog
from tests.api.conftest import TEST_LANGUAGE
from tests.api.support import (
    START,
    FakeDirectory,
    FakeVerifier,
    Harness,
    StreamSocket,
    open_stream,
)


class RecordingProvider(FakeAsrProvider):
    """The fake provider, also recording (seq, capture offset, speech) per session."""

    def __init__(self, config: FakeAsrConfig) -> None:
        super().__init__(config)
        self.sessions: list[list[tuple[int, int, bool]]] = []

    async def open_session(self, provider_locale: str, audio_format: str) -> FakeAsrSession:
        session = await super().open_session(provider_locale, audio_format)
        received: list[tuple[int, int, bool]] = []
        self.sessions.append(received)
        send = session.send_audio

        async def recording_send(chunk: AudioChunk) -> None:
            received.append((chunk.seq, chunk.capture_offset_ms, chunk.vad_speech))
            await send(chunk)

        session.send_audio = recording_send  # type: ignore[method-assign]
        return session


@pytest.fixture
def rec(app_engine: Engine, database_url: str) -> Iterator[tuple[Harness, RecordingProvider]]:
    config = FakeAsrConfig(chunks_per_final=3)
    provider = RecordingProvider(config)
    settings = Settings(
        database_url=database_url,
        asr_provider="fake",
        reconnect_grace_s=30.0,
        ws_auth_timeout_s=0.5,
        max_chunk_bytes=4096,
        message_page_limit=50,
    )
    clock = ManualClock(START)
    verifier = FakeVerifier(clock)
    app = create_app(
        settings,
        db=Database(app_engine),
        verifier=verifier,
        provider=provider,
        clock=clock,
        catalog=LanguageCatalog([TEST_LANGUAGE], "fake", None),
        directory=FakeDirectory(verifier),
        run_sweeper=False,
    )
    with TestClient(app) as client:
        yield (
            Harness(client=client, clock=clock, engine=app_engine, app=app, asr=config),
            provider,
        )


def _send(ws: StreamSocket, stream_id: uuid.UUID, seq: int, **kwargs: Any) -> dict[str, Any]:
    ws.send_chunk(stream_id, seq, **kwargs)
    return ws.recv_until("audio.ack")


def _seqs(session: list[tuple[int, int, bool]]) -> list[int]:
    return [s for s, _, _ in session]


def test_initial_silence_then_speech_sends_400_ms_lead_in_then_speech_once(
    rec: tuple[Harness, RecordingProvider],
) -> None:
    harness, provider = rec
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        for seq in range(1, 6):  # 1 s of silence: no session yet
            _send(ws, stream_id, seq, speech=False)
        assert provider.sessions == []
        for seq in range(6, 9):
            _send(ws, stream_id, seq)
    finally:
        cm.__exit__(None, None, None)
    (session,) = provider.sessions
    assert _seqs(session)[:5] == [4, 5, 6, 7, 8]  # 400 ms lead-in, then the speech chunks
    assert [sp for _, _, sp in session[:3]] == [False, False, True]
    assert len(_seqs(session)) == len(set(_seqs(session)))


def test_first_word_before_detection_is_sent_and_final_timing_is_unchanged(
    rec: tuple[Harness, RecordingProvider],
) -> None:
    harness, provider = rec
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        # Chunk 3 holds the onset the device VAD has not flagged yet; chunk 4 is flagged.
        for seq in (1, 2, 3):
            _send(ws, stream_id, seq, speech=False)
        for seq in (4, 5, 6):
            ws.send_chunk(stream_id, seq)
        final = ws.recv_until("transcript.final")
    finally:
        cm.__exit__(None, None, None)
    assert _seqs(provider.sessions[0])[:2] == [2, 3]  # the onset chunk reached the recogniser
    # The fake utterance starts at the first speech chunk: lead-in shifts provider time by
    # 400 ms, and the timeline maps it back to the same capture time as before.
    started = dt.datetime.fromisoformat(final["started_at"])
    assert started == START + dt.timedelta(milliseconds=600)
    assert final["timestamp_source"] == "provider_offsets"


def test_duplicates_and_out_of_order_chunks_never_enter_the_lead_in(
    rec: tuple[Harness, RecordingProvider],
) -> None:
    harness, provider = rec
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        _send(ws, stream_id, 1, speech=False)
        _send(ws, stream_id, 2, speech=False)
        assert _send(ws, stream_id, 2, speech=False)["last_accepted_sequence"] == 2  # duplicate
        ws.send_chunk(stream_id, 5, speech=False)  # out of order: refused
        assert ws.recv_until("stream.warning")["code"] == "sequence_not_contiguous"
        _send(ws, stream_id, 3)
        _send(ws, stream_id, 4)
    finally:
        cm.__exit__(None, None, None)
    (session,) = provider.sessions
    assert _seqs(session) == [1, 2, 3, 4]  # each accepted chunk exactly once, in order


def test_second_session_after_pause_gets_only_its_own_lead_in(
    rec: tuple[Harness, RecordingProvider],
) -> None:
    harness, provider = rec
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        _send(ws, stream_id, 1, speech=False)
        _send(ws, stream_id, 2)
        _send(ws, stream_id, 3)
        ws.control("stream.pause", stream_id)  # closes session 1
        ws.control("stream.resume", stream_id)
        # After the pause, capture time continues later (the device clock kept running).
        _send(ws, stream_id, 4, speech=False, offset_ms=10_000)
        _send(ws, stream_id, 5, speech=False, offset_ms=10_200)
        _send(ws, stream_id, 6, speech=False, offset_ms=10_400)
        _send(ws, stream_id, 7, offset_ms=10_600)
    finally:
        cm.__exit__(None, None, None)
    first, second = provider.sessions
    assert _seqs(first) == [1, 2, 3]
    assert _seqs(second) == [5, 6, 7]
    assert not set(_seqs(first)) & set(_seqs(second))


def test_lead_in_is_not_joined_across_a_reported_capture_gap(
    rec: tuple[Harness, RecordingProvider],
) -> None:
    harness, provider = rec
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        _send(ws, stream_id, 1, speech=False)
        _send(ws, stream_id, 2, speech=False)
        ws.control(
            "capture.gap",
            stream_id,
            client_gap_id=str(uuid.uuid4()),
            reason="os_interruption",
            start_offset_ms=400,
            end_offset_ms=3000,
        )
        _send(ws, stream_id, 3, speech=False, offset_ms=3000)
        _send(ws, stream_id, 4, offset_ms=3200)
    finally:
        cm.__exit__(None, None, None)
    (session,) = provider.sessions
    assert _seqs(session) == [3, 4]  # nothing from before the gap
    assert harness.scalar("SELECT count(*) FROM capture_gaps") == 1  # gap still recorded


def test_lead_in_is_not_joined_across_a_capture_time_jump(
    rec: tuple[Harness, RecordingProvider],
) -> None:
    harness, provider = rec
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        _send(ws, stream_id, 1, speech=False)
        _send(ws, stream_id, 2, speech=False, offset_ms=5000)  # audio between was not sent
        _send(ws, stream_id, 3, offset_ms=5200)
    finally:
        cm.__exit__(None, None, None)
    assert _seqs(provider.sessions[0]) == [2, 3]


def test_replayed_chunks_after_reconnect_are_sent_once(
    rec: tuple[Harness, RecordingProvider],
) -> None:
    harness, provider = rec
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    _send(ws, stream_id, 1, speech=False)
    _send(ws, stream_id, 2, speech=False)
    cm.__exit__(None, None, None)
    harness.clock.advance(5)
    with harness.client.websocket_connect("/v1/stream") as raw:
        again = StreamSocket(raw)
        again.auth("good:alice")
        again.recv_until("stream.auth.ok")
        again.start(stream_id, resume=True)
        assert again.recv_until("audio.ack")["last_accepted_sequence"] == 2
        # The device replays its unacknowledged window: already-accepted chunks are duplicates.
        _send(again, stream_id, 1, speech=False)
        _send(again, stream_id, 2, speech=False)
        _send(again, stream_id, 3)
    (session,) = provider.sessions
    assert _seqs(session) == [1, 2, 3]


def test_stop_before_speech_opens_no_session_and_stores_nothing(
    rec: tuple[Harness, RecordingProvider],
) -> None:
    harness, provider = rec
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        for seq in range(1, 4):
            _send(ws, stream_id, seq, speech=False)
        ws.send("stream.end", stream_id=str(stream_id))
        ws.recv_until("stream.closed")
    finally:
        cm.__exit__(None, None, None)
    assert provider.sessions == []
    assert harness.scalar("SELECT count(*) FROM transcript_messages") == 0
    assert harness.scalar("SELECT count(*) FROM capture_gaps") == 0
    assert harness.app.state.services.registry.get(harness.user_id("alice"), stream_id) is None


def test_long_silence_keeps_only_the_window(rec: tuple[Harness, RecordingProvider]) -> None:
    harness, provider = rec
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        for seq in range(1, 21):  # 2 s of 100 ms silence chunks
            _send(ws, stream_id, seq, speech=False, duration_ms=100)
        _send(ws, stream_id, 21, duration_ms=100)
    finally:
        cm.__exit__(None, None, None)
    assert _seqs(provider.sessions[0])[:5] == [17, 18, 19, 20, 21]  # 4 x 100 ms, then speech
