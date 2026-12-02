"""Server-side pre-roll buffer (no database): bounded size, contiguity, take-once semantics and
clearing when the provider session stops."""

import asyncio
import datetime as dt
import uuid

from inai_backend.streaming.registry import PREROLL_MS, Chunk, PreRoll, StreamRuntime
from inai_backend.streaming.timeline import Anchor


def _chunk(seq: int, duration: int = 200, offset: int | None = None) -> Chunk:
    start = (seq - 1) * duration if offset is None else offset
    return (seq, start, duration, False, bytes([seq % 256]) * (duration * 32))


def test_window_is_400_ms() -> None:
    assert PREROLL_MS == 400


def test_buffer_never_holds_more_than_the_window() -> None:
    buf = PreRoll()
    for seq in range(1, 11):
        buf.add(_chunk(seq))
        assert buf.total_ms <= PREROLL_MS
        assert sum(c[2] for c in buf.chunks) == buf.total_ms
    assert [c[0] for c in buf.chunks] == [9, 10]
    assert sum(len(c[4]) for c in buf.chunks) == 2 * 200 * 32  # 400 ms of 16 kHz s16le


def test_window_with_shorter_chunks() -> None:
    buf = PreRoll()
    for seq in range(1, 9):
        buf.add(_chunk(seq, duration=100))
    assert [c[0] for c in buf.chunks] == [5, 6, 7, 8] and buf.total_ms == 400
    odd = PreRoll()
    for seq in range(1, 6):
        odd.add(_chunk(seq, duration=150))
    assert [c[0] for c in odd.chunks] == [4, 5] and odd.total_ms == 300


def test_chunk_longer_than_the_window_is_not_kept() -> None:
    buf = PreRoll()
    buf.add(_chunk(1))
    buf.add(_chunk(2, duration=500, offset=200))
    assert list(buf.chunks) == [] and buf.total_ms == 0


def test_take_returns_the_lead_in_order_once_and_empties_the_buffer() -> None:
    buf = PreRoll()
    for seq in (1, 2, 3):
        buf.add(_chunk(seq))
    lead = buf.take(4, 600)
    assert [c[0] for c in lead] == [2, 3]
    assert buf.take(4, 600) == [] and buf.total_ms == 0


def test_take_refuses_a_lead_in_that_does_not_end_where_the_chunk_starts() -> None:
    buf = PreRoll()
    buf.add(_chunk(1))
    assert buf.take(3, 400) == []  # sequence gap (chunk 2 missing)
    buf.add(_chunk(1))
    assert buf.take(2, 1000) == []  # capture-time gap
    assert buf.total_ms == 0


def test_discontinuity_drops_older_audio() -> None:
    buf = PreRoll()
    buf.add(_chunk(1))
    buf.add(_chunk(2, offset=5000))  # capture time jumped (for example after a pause)
    assert [c[0] for c in buf.chunks] == [2]
    buf.add(_chunk(4, offset=5200))  # sequence jumped
    assert [c[0] for c in buf.chunks] == [4]


def test_stopping_the_provider_session_clears_the_buffer() -> None:
    runtime = StreamRuntime(
        user_id=uuid.uuid4(),
        stream_id=uuid.uuid4(),
        language="en",
        provider_locale="en",
        audio_format="fake/any",
        anchor=Anchor(utc=dt.datetime(2026, 11, 26, tzinfo=dt.UTC), clock_skew_ms=0),
    )
    runtime.preroll.add(_chunk(1))
    asyncio.run(runtime.stop_provider(flush=True))
    assert runtime.preroll.total_ms == 0 and not runtime.preroll.chunks


def test_each_runtime_has_its_own_buffer() -> None:
    def runtime() -> StreamRuntime:
        return StreamRuntime(
            user_id=uuid.uuid4(),
            stream_id=uuid.uuid4(),
            language="en",
            provider_locale="en",
            audio_format="fake/any",
            anchor=Anchor(utc=dt.datetime(2026, 11, 26, tzinfo=dt.UTC), clock_skew_ms=0),
        )

    a, b = runtime(), runtime()
    a.preroll.add(_chunk(1))
    assert a.preroll.chunks and not b.preroll.chunks
