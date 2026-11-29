"""Stream recovery: expiry/resume compare-and-set race, provider failure gaps (A11, design 8)."""

import datetime as dt
import time
import uuid

from inai_backend.db.session import Database
from inai_backend.streaming import service
from tests.api.support import Harness, StreamSocket, open_stream

GRACE_S = 30.0


def _disconnected_stream(h: Harness) -> tuple[uuid.UUID, uuid.UUID]:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(h, "alice", stream_id)
    ws.send_chunk(stream_id, 1)
    ws.recv_until("audio.ack")
    cm.__exit__(None, None, None)
    user_id = h.scalar(
        "SELECT user_id FROM stream_checkpoints WHERE client_stream_id = :s", s=stream_id
    )
    # The server records the disconnect asynchronously after the socket closes.
    deadline = time.monotonic() + 5
    status = None
    while time.monotonic() < deadline:
        status = h.scalar(
            "SELECT status FROM stream_checkpoints WHERE client_stream_id = :s", s=stream_id
        )
        if status == "reconnect_pending":
            break
        time.sleep(0.05)
    assert status == "reconnect_pending"
    return user_id, stream_id


def test_resume_holding_the_row_wins_over_concurrent_expiry(harness: Harness) -> None:
    user_id, stream_id = _disconnected_stream(harness)
    db = Database(harness.engine)
    inside_grace = harness.clock.now()
    after_grace = inside_grace + dt.timedelta(seconds=GRACE_S + 29)
    with db.transaction() as resuming:
        state = service.resume_stream(resuming, user_id, stream_id, inside_grace, GRACE_S, None)
        assert state.status == "active"
        # The sweeper runs while the resume transaction still holds the row lock.
        assert db.run(lambda s: service.expire_due(s, after_grace, GRACE_S)) == []
    # After the resume committed the stream is active and can no longer be expired.
    assert db.run(lambda s: service.expire_due(s, after_grace, GRACE_S)) == []
    assert (
        harness.scalar(
            "SELECT status FROM stream_checkpoints WHERE client_stream_id = :s", s=stream_id
        )
        == "active"
    )
    assert harness.scalar("SELECT count(*) FROM capture_gaps") == 0


def test_expiry_that_wins_makes_late_resume_see_expired(harness: Harness) -> None:
    user_id, stream_id = _disconnected_stream(harness)
    db = Database(harness.engine)
    harness.clock.advance(GRACE_S + 1)
    now = harness.clock.now()
    assert db.run(lambda s: service.expire_due(s, now, GRACE_S)) == [(user_id, stream_id)]
    state = db.run(lambda s: service.resume_stream(s, user_id, stream_id, now, GRACE_S, None))
    assert state.status == "expired"
    # Expiry records exactly one server gap and keeps persisted transcript data.
    gaps = harness.rows("SELECT reason, reported_by, ended_at FROM capture_gaps")
    assert len(gaps) == 1
    assert gaps[0].reason == "network_loss"
    assert gaps[0].reported_by == "server"
    status = harness.scalar("SELECT status FROM conversations")
    assert status == "interrupted"


def test_new_stream_after_expiry_is_separate_and_history_is_kept(harness: Harness) -> None:
    _, old_id = _disconnected_stream(harness)
    harness.clock.advance(GRACE_S + 1)
    new_id = uuid.uuid4()
    cm, _, ack = open_stream(harness, "alice", new_id)
    try:
        assert ack["last_accepted_sequence"] == 0
    finally:
        cm.__exit__(None, None, None)
    statuses = dict(harness.rows("SELECT client_stream_id, status FROM stream_checkpoints"))
    assert statuses[old_id] == "expired"
    assert new_id in statuses
    assert harness.scalar("SELECT count(*) FROM capture_gaps WHERE source_stream_id = :s", s=old_id)


def test_provider_failure_records_gap_and_never_invents_text(harness: Harness) -> None:
    harness.asr.fail_after_chunks = 1
    harness.asr.chunks_per_final = 10
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        ws.send_chunk(stream_id, 1)
        ws.send_chunk(stream_id, 2)
        warning = ws.recv_until("stream.warning")
        assert warning["code"] == "provider_error"
    finally:
        cm.__exit__(None, None, None)
    gaps = harness.rows("SELECT reason, reported_by FROM capture_gaps")
    assert [(g.reason, g.reported_by) for g in gaps] == [("provider_error", "server")]
    assert harness.scalar("SELECT count(*) FROM transcript_messages") == 0


def test_transport_replaced_by_resume_from_new_socket(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, old, _ = open_stream(harness, "alice", stream_id)
    try:
        with harness.client.websocket_connect("/v1/stream") as raw:
            new = StreamSocket(raw)
            new.auth("good:alice")
            new.recv_until("stream.auth.ok")
            new.start(stream_id, resume=True)
            assert new.recv_until("audio.ack")["last_accepted_sequence"] == 0
            old.expect_closed("transport_replaced")
            new.send_chunk(stream_id, 1)
            assert new.recv_until("audio.ack")["last_accepted_sequence"] == 1
    finally:
        cm.__exit__(None, None, None)
    assert harness.scalar("SELECT count(*) FROM stream_checkpoints") == 1
