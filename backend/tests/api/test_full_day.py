"""Full-Day hybrid recording (T6.1-T6.4): day lifecycle, lazy segments, automatic and manual
boundaries, late finals, recovery. Fake provider and synthetic audio only."""

import time
import uuid

from tests.api.support import Harness, StreamSocket, bearer, open_day_stream

A = "alice"
DAY = {"local_date": "2026-11-26", "timezone": "Asia/Kolkata"}


def _day(h: Harness, subject: str = A) -> uuid.UUID:
    response = h.client.post("/v1/day-sessions", json=DAY, headers=bearer(subject))
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


def _status(h: Harness, day_id: uuid.UUID) -> str:
    return str(h.scalar("SELECT status FROM day_sessions WHERE id = :d", d=day_id))


def _conversations(h: Harness, day_id: uuid.UUID) -> list:  # type: ignore[type-arg]
    return h.rows(
        "SELECT id, source, segment_order, status, (SELECT count(*) FROM transcript_messages m"
        " WHERE m.conversation_id = c.id) AS n FROM conversations c WHERE day_session_id = :d"
        " ORDER BY segment_order",
        d=day_id,
    )


# Chunks are 200 ms: seq n covers [(n-1)*200, n*200). Boundaries in these tests sit on chunk edges,
# because speech that starts before a boundary belongs to the previous conversation.
def _speech(ws: StreamSocket, stream_id: uuid.UUID, seqs: range, speech: bool = True) -> None:
    # Fire and forget: chunk acks are skipped by the later recv_until/control calls, so no
    # final or segment.opened message can be consumed by accident.
    for seq in seqs:
        ws.send_chunk(stream_id, seq, speech=speech)


def _reply(ws: StreamSocket, event_id: str) -> dict:  # type: ignore[type-arg]
    for _ in range(50):
        message = ws.recv()
        if message["type"] == "audio.ack" and message.get("in_reply_to") == event_id:
            return message
    raise AssertionError("no reply")


def _wait_disconnected(h: Harness, stream_id: uuid.UUID) -> None:
    for _ in range(100):
        status = h.scalar(
            "SELECT status FROM stream_checkpoints WHERE client_stream_id = :s", s=stream_id
        )
        if status == "reconnect_pending":
            return
        time.sleep(0.05)
    raise AssertionError("disconnect not recorded")


# --- day lifecycle ---------------------------------------------------------------------------


def test_day_lifecycle_and_one_open_day(harness: Harness) -> None:
    c, h = harness.client, bearer(A)
    day_id = uuid.uuid4()
    first = c.post("/v1/day-sessions", json={**DAY, "id": str(day_id)}, headers=h)
    repeat = c.post("/v1/day-sessions", json={**DAY, "id": str(day_id)}, headers=h)
    assert (first.status_code, repeat.status_code) == (201, 200)
    second = c.post("/v1/day-sessions", json=DAY, headers=h)
    assert second.status_code == 409
    assert second.json()["code"] == "day_already_open"
    assert second.json()["day_session_id"] == str(day_id)
    assert c.post(f"/v1/day-sessions/{day_id}/pause", headers=h).json()["status"] == "paused"
    assert c.post(f"/v1/day-sessions/{day_id}/resume", headers=h).json()["status"] == "active"
    ended = c.post(f"/v1/day-sessions/{day_id}/end", headers=h).json()
    assert ended["status"] == "completed" and ended["ended_at"]
    again = c.post(f"/v1/day-sessions/{day_id}/resume", headers=h)
    assert again.status_code == 409
    # After the day ended, a new day can start.
    assert c.post("/v1/day-sessions", json=DAY, headers=h).status_code == 201
    assert c.get(f"/v1/day-sessions/{day_id}", headers=bearer("bob")).status_code == 404


# --- segmentation ----------------------------------------------------------------------------


def test_silence_creates_no_conversation_and_speech_opens_the_first_segment(
    harness: Harness,
) -> None:
    day_id, stream_id = _day(harness), uuid.uuid4()
    cm, ws, ack = open_day_stream(harness, A, stream_id, day_id)
    try:
        assert ack["conversation_id"] is None and ack["day_session_id"] == str(day_id)
        _speech(ws, stream_id, range(1, 6), speech=False)  # silence only
        assert _conversations(harness, day_id) == []
        _speech(ws, stream_id, range(6, 9))
        opened = ws.recv_until("segment.opened")
        final = ws.recv_until("transcript.final")
        assert final["conversation_id"] == opened["conversation_id"]
        assert opened["source"] == "auto_segment"
    finally:
        cm.__exit__(None, None, None)
    rows = _conversations(harness, day_id)
    assert [(r.source, r.segment_order, r.n) for r in rows] == [("auto_segment", 1, 1)]


def test_manual_new_conversation_opens_the_next_segment_on_speech(harness: Harness) -> None:
    day_id, stream_id = _day(harness), uuid.uuid4()
    cm, ws, _ = open_day_stream(harness, A, stream_id, day_id)
    try:
        _speech(ws, stream_id, range(1, 4))
        ws.recv_until("transcript.final")
        reply = ws.control("segment.new", stream_id, at_offset_ms=600)
        assert reply["segment"] == "applied"
        # Nothing is created until speech arrives (no empty segments).
        assert len(_conversations(harness, day_id)) == 1
        _speech(ws, stream_id, range(4, 7))
        assert ws.recv_until("segment.opened")["source"] == "manual_segment"
    finally:
        cm.__exit__(None, None, None)
    rows = _conversations(harness, day_id)
    assert [(r.source, r.segment_order, r.status) for r in rows] == [
        ("auto_segment", 1, "completed"),
        ("manual_segment", 2, "active"),
    ]


def test_repeated_boundary_with_the_same_event_id_applies_once(harness: Harness) -> None:
    day_id, stream_id = _day(harness), uuid.uuid4()
    cm, ws, _ = open_day_stream(harness, A, stream_id, day_id)
    try:
        _speech(ws, stream_id, range(1, 4))
        ws.recv_until("transcript.final")
        event_id = str(uuid.uuid4())
        for expected in ("applied", "duplicate"):
            ws.send("segment.new", stream_id=str(stream_id), at_offset_ms=600, event_id=event_id)
            assert _reply(ws, event_id)["segment"] == expected
        _speech(ws, stream_id, range(4, 7))
        ws.recv_until("transcript.final")
        _speech(ws, stream_id, range(7, 10))
        ws.recv_until("transcript.final")
    finally:
        cm.__exit__(None, None, None)
    assert [r.n for r in _conversations(harness, day_id)] == [1, 2]


def test_automatic_boundary_follows_the_auto_segmentation_setting(harness: Harness) -> None:
    day_id, stream_id = _day(harness), uuid.uuid4()
    cm, ws, _ = open_day_stream(harness, A, stream_id, day_id)
    try:
        _speech(ws, stream_id, range(1, 4))
        ws.recv_until("transcript.final")
        assert ws.control("segment.suggested", stream_id, at_offset_ms=600)["segment"] == "applied"
        _speech(ws, stream_id, range(4, 7))
        ws.recv_until("transcript.final")
        harness.execute(
            "INSERT INTO user_settings (user_id, auto_segmentation_enabled) VALUES (:u, false)",
            u=harness.user_id(A),
        )
        recorded = ws.control("segment.suggested", stream_id, at_offset_ms=1200)
        assert recorded["segment"] == "recorded"
        _speech(ws, stream_id, range(7, 10))
        ws.recv_until("transcript.final")
    finally:
        cm.__exit__(None, None, None)
    assert [(r.source, r.n) for r in _conversations(harness, day_id)] == [
        ("auto_segment", 1),
        ("auto_segment", 2),
    ]
    assert (
        harness.scalar(
            "SELECT count(*) FROM session_events WHERE event_type = 'boundary_suggested'"
        )
        == 2
    )


def test_late_final_for_speech_before_the_boundary_stays_in_the_previous_segment(
    harness: Harness,
) -> None:
    day_id, stream_id = _day(harness), uuid.uuid4()
    cm, ws, _ = open_day_stream(harness, A, stream_id, day_id)
    try:
        _speech(ws, stream_id, range(1, 4))  # 0-600 ms: final in segment 1
        ws.recv_until("transcript.final")
        _speech(ws, stream_id, range(4, 6))  # speech from 600 ms, not finalised yet
        ws.control("segment.new", stream_id, at_offset_ms=1000)
        _speech(ws, stream_id, range(6, 7), speech=False)  # finalises the 600 ms utterance
        late = ws.recv_until("transcript.final")
        _speech(ws, stream_id, range(7, 10))  # new speech after the boundary
        opened = ws.recv_until("segment.opened")
    finally:
        cm.__exit__(None, None, None)
    rows = _conversations(harness, day_id)
    assert late["conversation_id"] == str(rows[0].id)
    assert opened["conversation_id"] == str(rows[1].id)
    assert [r.n for r in rows] == [2, 1]


# --- lifecycle through the stream ------------------------------------------------------------


def test_pause_resume_and_stop_drive_the_day(harness: Harness) -> None:
    day_id, stream_id = _day(harness), uuid.uuid4()
    cm, ws, _ = open_day_stream(harness, A, stream_id, day_id)
    try:
        _speech(ws, stream_id, range(1, 4))
        ws.recv_until("transcript.final")
        ws.control("stream.pause", stream_id)
        assert _status(harness, day_id) == "paused"
        ws.control("stream.resume", stream_id)
        assert _status(harness, day_id) == "active"
        ws.send("stream.end", stream_id=str(stream_id))
        ws.recv_until("stream.closed")
    finally:
        cm.__exit__(None, None, None)
    assert _status(harness, day_id) == "completed"
    assert [r.status for r in _conversations(harness, day_id)] == ["completed"]


def test_ending_the_day_from_rest_ends_the_live_stream(harness: Harness) -> None:
    day_id, stream_id = _day(harness), uuid.uuid4()
    cm, ws, _ = open_day_stream(harness, A, stream_id, day_id)
    try:
        _speech(ws, stream_id, range(1, 4))
        ws.recv_until("transcript.final")
        response = harness.client.post(f"/v1/day-sessions/{day_id}/end", headers=bearer(A))
        assert response.json()["status"] == "completed"
        ws.expect_closed("stream_ended")
    finally:
        cm.__exit__(None, None, None)
    assert (
        harness.scalar(
            "SELECT status FROM stream_checkpoints WHERE client_stream_id = :s", s=stream_id
        )
        == "ended"
    )


def test_expiry_interrupts_the_day_and_a_new_stream_resumes_it(harness: Harness) -> None:
    day_id, first = _day(harness), uuid.uuid4()
    cm, ws, _ = open_day_stream(harness, A, first, day_id)
    _speech(ws, first, range(1, 4))
    ws.recv_until("transcript.final")
    cm.__exit__(None, None, None)
    _wait_disconnected(harness, first)
    harness.clock.advance(31)
    second = uuid.uuid4()
    cm2, ws2, ack = open_day_stream(harness, A, second, day_id)  # start runs the expiry check
    try:
        assert ack["day_session_id"] == str(day_id)
        assert _status(harness, day_id) == "active"
        _speech(ws2, second, range(1, 4))
        ws2.recv_until("transcript.final")
        ws2.control(
            "capture.gap",
            second,
            client_gap_id=str(uuid.uuid4()),
            reason="os_interruption",
            start_offset_ms=700,
            end_offset_ms=900,
        )
    finally:
        cm2.__exit__(None, None, None)
    assert (
        harness.scalar("SELECT status FROM stream_checkpoints WHERE client_stream_id = :s", s=first)
        == "expired"
    )
    # The expiry gap and the client gap both belong to the day.
    assert (
        harness.scalar("SELECT count(*) FROM capture_gaps WHERE day_session_id = :d", d=day_id) == 2
    )
    rows = _conversations(harness, day_id)
    assert [r.n for r in rows] == [1, 1]
    history = harness.client.get(
        "/v1/day-sessions?from=2026-11-26&to=2026-11-26", headers=bearer(A)
    ).json()["days"]
    assert [len(d["conversations"]) for d in history[0]["day_sessions"]] == [2]


def test_invalid_full_day_starts_are_refused(harness: Harness) -> None:
    day_id = _day(harness)
    harness.client.post(f"/v1/day-sessions/{day_id}/end", headers=bearer(A))
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.auth(f"good:{A}")
        ws.recv_until("stream.auth.ok")
        ws.start(uuid.uuid4(), day_session_id=day_id)
        ws.expect_closed("invalid_conversation")
    other_day = _day(harness)
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.auth("good:bob")
        ws.recv_until("stream.auth.ok")
        ws.start(uuid.uuid4(), day_session_id=other_day)
        ws.expect_closed("invalid_conversation")
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.auth(f"good:{A}")
        ws.recv_until("stream.auth.ok")
        ws.send(
            "stream.start",
            stream_id=str(uuid.uuid4()),
            mode="full_day_hybrid",
            language="en",
            audio_format="fake/any",
            anchor_utc_ms=0,
        )
        ws.expect_closed("protocol_error")
