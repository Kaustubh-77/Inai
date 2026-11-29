"""WebSocket streaming: auth, lifecycle, one-active-stream, resume and expiry (A1, A11)."""

import uuid

from tests.api.support import Harness, StreamSocket, bearer, open_stream


def _status(h: Harness, stream_id: uuid.UUID) -> str:
    return str(
        h.scalar("SELECT status FROM stream_checkpoints WHERE client_stream_id = :s", s=stream_id)
    )


def test_first_message_must_authenticate(harness: Harness) -> None:
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.start(uuid.uuid4())
        ws.expect_closed("auth_failed")


def test_invalid_token_is_rejected_and_not_echoed(harness: Harness) -> None:
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.auth("bad-token-value")
        closed = ws.expect_closed("auth_failed")
        assert "bad-token-value" not in str(closed)


def test_unauthenticated_connection_times_out(harness: Harness) -> None:
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.expect_closed("auth_failed")  # AUTH_TIMEOUT is reported with the auth_failed reason


def test_token_in_url_is_not_used(harness: Harness) -> None:
    with harness.client.websocket_connect("/v1/stream?token=good:alice") as raw:
        ws = StreamSocket(raw)
        ws.expect_closed("auth_failed")


def test_speech_produces_persisted_final_and_acks(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, ws, first = open_stream(harness, "alice", stream_id)
    try:
        assert first["last_accepted_sequence"] == 0
        for seq in (1, 2, 3):
            ws.send_chunk(stream_id, seq)
        final = ws.recv_until("transcript.final")
        assert final["text"].startswith("[fake transcript]")
        assert final["timestamp_source"]
    finally:
        cm.__exit__(None, None, None)
    rows = harness.rows("SELECT original_text, edited_text FROM transcript_messages")
    assert len(rows) == 1
    assert rows[0].edited_text is None
    assert (
        harness.scalar(
            "SELECT last_accepted_sequence FROM stream_checkpoints WHERE client_stream_id = :s",
            s=stream_id,
        )
        == 3
    )


def test_duplicate_chunk_is_acknowledged_but_not_reprocessed(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        ws.send_chunk(stream_id, 1)
        assert ws.recv_until("audio.ack")["last_accepted_sequence"] == 1
        ws.send_chunk(stream_id, 1)
        assert ws.recv_until("audio.ack")["last_accepted_sequence"] == 1
        ws.send_chunk(stream_id, 5)
        warning = ws.recv_until("stream.warning")
        assert warning["code"] == "sequence_not_contiguous"
        assert warning["expected_seq"] == 2
    finally:
        cm.__exit__(None, None, None)


def test_unverified_language_is_refused(harness: Harness) -> None:
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.auth("good:alice")
        ws.recv_until("stream.auth.ok")
        ws.start(uuid.uuid4(), language="ta")
        ws.expect_closed("language_unavailable")


def test_second_stream_is_rejected_and_first_is_untouched(harness: Harness) -> None:
    first_id, second_id = uuid.uuid4(), uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", first_id)
    try:
        with harness.client.websocket_connect("/v1/stream") as raw:
            second = StreamSocket(raw)
            second.auth("good:alice")
            second.recv_until("stream.auth.ok")
            second.start(second_id)
            closed = second.expect_closed("stream_already_active")
            assert "already active" in closed["message"]
        ws.send_chunk(first_id, 1)
        assert ws.recv_until("audio.ack")["last_accepted_sequence"] == 1
        assert _status(harness, first_id) == "active"
        assert harness.scalar("SELECT count(*) FROM stream_checkpoints") == 1
    finally:
        cm.__exit__(None, None, None)


def test_other_users_streams_do_not_conflict(harness: Harness) -> None:
    a_cm, _, _ = open_stream(harness, "alice", uuid.uuid4())
    b_cm, _, ack = open_stream(harness, "bob", uuid.uuid4())
    assert ack["last_accepted_sequence"] == 0
    a_cm.__exit__(None, None, None)
    b_cm.__exit__(None, None, None)


def test_resume_within_grace_continues_same_checkpoint(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    ws.send_chunk(stream_id, 1)
    ws.send_chunk(stream_id, 2)
    ws.recv_until("audio.ack")
    cm.__exit__(None, None, None)

    harness.clock.advance(5)
    with harness.client.websocket_connect("/v1/stream") as raw:
        again = StreamSocket(raw)
        again.auth("good:alice")
        again.recv_until("stream.auth.ok")
        again.start(stream_id, resume=True)
        ack = again.recv_until("audio.ack")
        assert ack["last_accepted_sequence"] == 2
        again.send_chunk(stream_id, 3)
        assert again.recv_until("audio.ack")["last_accepted_sequence"] == 3
    assert harness.scalar("SELECT count(*) FROM stream_checkpoints") == 1


def test_resume_of_foreign_stream_looks_like_unknown_stream(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, _, _ = open_stream(harness, "alice", stream_id)
    cm.__exit__(None, None, None)
    with harness.client.websocket_connect("/v1/stream") as raw:
        bob = StreamSocket(raw)
        bob.auth("good:bob")
        bob.recv_until("stream.auth.ok")
        bob.start(stream_id, resume=True)
        bob.expect_closed("stream_not_found")
    with harness.client.websocket_connect("/v1/stream") as raw:
        bob = StreamSocket(raw)
        bob.auth("good:bob")
        bob.recv_until("stream.auth.ok")
        bob.start(uuid.uuid4(), resume=True)
        bob.expect_closed("stream_not_found")


def test_late_resume_after_grace_receives_stream_expired(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    ws.send_chunk(stream_id, 1)
    ws.recv_until("audio.ack")
    cm.__exit__(None, None, None)

    harness.clock.advance(31)
    with harness.client.websocket_connect("/v1/stream") as raw:
        late = StreamSocket(raw)
        late.auth("good:alice")
        late.recv_until("stream.auth.ok")
        late.start(stream_id, resume=True)
        late.expect_closed("stream_expired")
    assert _status(harness, stream_id) == "expired"
    # The slot is released: a new stream with its own id can start.
    cm2, _, ack = open_stream(harness, "alice", uuid.uuid4())
    assert ack["last_accepted_sequence"] == 0
    cm2.__exit__(None, None, None)


def test_expired_stream_is_never_silently_resumed_by_a_second_attempt(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, _, _ = open_stream(harness, "alice", stream_id)
    cm.__exit__(None, None, None)
    harness.clock.advance(60)
    for _ in range(2):
        with harness.client.websocket_connect("/v1/stream") as raw:
            ws = StreamSocket(raw)
            ws.auth("good:alice")
            ws.recv_until("stream.auth.ok")
            ws.start(stream_id, resume=True)
            ws.expect_closed("stream_expired")


def test_paused_stream_keeps_slot_without_timeout_and_owner_can_end_remotely(
    harness: Harness,
) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    assert ws.control("stream.pause", stream_id)["stream_status"] == "paused"
    cm.__exit__(None, None, None)

    harness.clock.advance(2 * 86400)  # no pause timeout exists
    assert _status(harness, stream_id) == "paused"
    active = harness.client.get("/v1/streams/active", headers=bearer("alice")).json()["stream"]
    assert active is not None

    # Another user cannot end it and learns nothing about it.
    denied = harness.client.post(f"/v1/streams/{stream_id}/end", headers=bearer("bob"))
    assert denied.status_code == 404
    assert _status(harness, stream_id) == "paused"

    ended = harness.client.post(f"/v1/streams/{stream_id}/end", headers=bearer("alice"))
    assert ended.status_code == 200
    assert _status(harness, stream_id) == "ended"
    assert (
        harness.client.get("/v1/streams/active", headers=bearer("alice")).json()["stream"] is None
    )

    with harness.client.websocket_connect("/v1/stream") as raw:
        late = StreamSocket(raw)
        late.auth("good:alice")
        late.recv_until("stream.auth.ok")
        late.start(stream_id, resume=True)
        late.expect_closed("stream_ended")


def test_live_stream_cannot_be_ended_remotely(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        response = harness.client.post(f"/v1/streams/{stream_id}/end", headers=bearer("alice"))
        assert response.status_code == 409
        assert response.json()["code"] == "stream_not_paused"
        assert _status(harness, stream_id) == "active"
        ws.send_chunk(stream_id, 1)
        assert ws.recv_until("audio.ack")["last_accepted_sequence"] == 1
    finally:
        cm.__exit__(None, None, None)


def test_pause_flushes_final_and_is_not_a_capture_gap(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        ws.send_chunk(stream_id, 1)
        assert ws.control("stream.pause", stream_id)["stream_status"] == "paused"
        # The pending utterance is flushed as a final, not discarded.
        assert harness.scalar("SELECT count(*) FROM transcript_messages") == 1
        assert ws.control("stream.resume", stream_id)["stream_status"] == "active"
        assert harness.scalar("SELECT count(*) FROM capture_gaps") == 0
        assert _status(harness, stream_id) == "active"
    finally:
        cm.__exit__(None, None, None)


def test_stream_end_releases_slot(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        ws.send_chunk(stream_id, 1)
        ws.send("stream.end", stream_id=str(stream_id))
        ws.recv_until("stream.closed")
    finally:
        cm.__exit__(None, None, None)
    assert _status(harness, stream_id) == "ended"
    assert (
        harness.client.get("/v1/streams/active", headers=bearer("alice")).json()["stream"] is None
    )


def test_client_gap_reports_are_idempotent_by_client_gap_id(harness: Harness) -> None:
    stream_id, gap_id = uuid.uuid4(), uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        ws.send_chunk(stream_id, 1)
        for _ in range(2):
            ws.control(
                "capture.gap",
                stream_id,
                client_gap_id=str(gap_id),
                reason="os_interruption",
                start_offset_ms=200,
                end_offset_ms=900,
            )
        assert harness.scalar("SELECT count(*) FROM capture_gaps") == 1
        assert harness.scalar("SELECT reason FROM capture_gaps") == "os_interruption"
    finally:
        cm.__exit__(None, None, None)


def test_invalid_chunk_frame_closes_with_protocol_error(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        ws.ws.send_bytes(b"\x00")
        ws.expect_closed("protocol_error")
    finally:
        cm.__exit__(None, None, None)
