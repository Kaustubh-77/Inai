"""WebSocket connection and event limits, end to end (Prompt 15, audit S9).

A limit closes the socket with ``rate_limited``. A recording stays resumable: the checkpoint goes
to ``reconnect_pending`` like any other unexpected disconnection, and no audio is invented.
"""

import time
import uuid

import pytest

from inai_backend.streaming.limits import StreamLimitSettings
from tests.api.support import Harness, StreamSocket, open_stream


def _status(h: Harness, stream_id: uuid.UUID) -> str:
    return str(
        h.scalar("SELECT status FROM stream_checkpoints WHERE client_stream_id = :s", s=stream_id)
    )


def _wait_for_pending(h: Harness, count: int) -> None:
    """websocket_connect returns once the server accepts, which can be just before the handler
    takes its pending-auth slot; wait (bounded) for the server-side count instead of guessing."""
    limits = h.app.state.services.limits
    deadline = time.monotonic() + 5.0
    while limits.pending != count:
        assert time.monotonic() < deadline, f"pending auth slots: {limits.pending}, want {count}"
        time.sleep(0.01)


@pytest.mark.parametrize(
    "settings_overrides",
    [{"stream_limits": StreamLimitSettings(max_pending_auth=1), "ws_auth_timeout_s": 5.0}],
)
def test_unauthenticated_sockets_are_bounded(harness: Harness) -> None:
    with harness.client.websocket_connect("/v1/stream") as first_raw:
        first = StreamSocket(first_raw)  # connected, not yet authenticated: holds the slot
        _wait_for_pending(harness, 1)
        with harness.client.websocket_connect("/v1/stream") as second_raw:
            StreamSocket(second_raw).expect_closed("rate_limited")
        first.auth("good:alice")
        first.recv_until("stream.auth.ok")
        _wait_for_pending(harness, 0)
        # Authentication released the slot: the next connection may authenticate.
        with harness.client.websocket_connect("/v1/stream") as third_raw:
            third = StreamSocket(third_raw)
            third.auth("good:bob")
            third.recv_until("stream.auth.ok")


@pytest.mark.parametrize(
    "settings_overrides",
    [{"stream_limits": StreamLimitSettings(max_connections_per_user=1)}],
)
def test_connections_per_user_are_bounded_and_the_first_continues(harness: Harness) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        with harness.client.websocket_connect("/v1/stream") as raw:
            extra = StreamSocket(raw)
            extra.auth("good:alice")
            extra.expect_closed("rate_limited")
        # Another user is not affected.
        with harness.client.websocket_connect("/v1/stream") as raw:
            other = StreamSocket(raw)
            other.auth("good:bob")
            other.recv_until("stream.auth.ok")
        ws.send_chunk(stream_id, 1)
        assert ws.recv_until("audio.ack")["last_accepted_sequence"] == 1
        assert _status(harness, stream_id) == "active"
    finally:
        cm.__exit__(None, None, None)
    # The slot is released when the connection ends.
    alice = harness.user_id("alice")
    limits = harness.app.state.services.limits
    deadline = time.monotonic() + 5.0
    while limits.connections(alice) != 0:
        assert time.monotonic() < deadline, "the connection slot was not released"
        time.sleep(0.01)
    with harness.client.websocket_connect("/v1/stream") as raw:
        again = StreamSocket(raw)
        again.auth("good:alice")
        again.recv_until("stream.auth.ok")


@pytest.mark.parametrize(
    "settings_overrides",
    [{"stream_limits": StreamLimitSettings(user_connects_per_minute=2)}],
)
def test_new_connections_per_user_are_rate_limited(harness: Harness) -> None:
    for _ in range(2):
        with harness.client.websocket_connect("/v1/stream") as raw:
            ws = StreamSocket(raw)
            ws.auth("good:alice")
            ws.recv_until("stream.auth.ok")
    with harness.client.websocket_connect("/v1/stream") as raw:
        ws = StreamSocket(raw)
        ws.auth("good:alice")
        ws.expect_closed("rate_limited")


@pytest.mark.parametrize(
    "settings_overrides",
    [{"stream_limits": StreamLimitSettings(text_burst=3, text_per_s=0.001)}],
)
def test_control_message_flood_closes_the_socket_and_the_stream_stays_resumable(
    harness: Harness,
) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)  # stream.start uses 1 of 3
    test_token = "good:alice"  # noqa: S105 (FakeVerifier test-double token, not a secret)
    try:
        for _ in range(2):
            ws.send("stream.reauth", token=test_token)
            ws.recv_until("stream.auth.ok")
        ws.send("stream.reauth", token=test_token)
        ws.expect_closed("rate_limited")
    finally:
        cm.__exit__(None, None, None)
    assert _status(harness, stream_id) == "reconnect_pending"


@pytest.mark.parametrize(
    "settings_overrides",
    [
        {
            "stream_limits": StreamLimitSettings(
                audio_frames_burst=2, audio_frames_per_s=0.001, audio_bytes_burst=1_000_000
            )
        }
    ],
)
def test_audio_frame_flood_closes_the_socket_without_accepting_the_excess(
    harness: Harness,
) -> None:
    stream_id = uuid.uuid4()
    cm, ws, _ = open_stream(harness, "alice", stream_id)
    try:
        for seq in (1, 2):
            ws.send_chunk(stream_id, seq)
            assert ws.recv_until("audio.ack")["last_accepted_sequence"] == seq
        ws.send_chunk(stream_id, 3)
        ws.expect_closed("rate_limited")
    finally:
        cm.__exit__(None, None, None)
    accepted = harness.scalar(
        "SELECT last_accepted_sequence FROM stream_checkpoints WHERE client_stream_id = :s",
        s=stream_id,
    )
    assert accepted == 2  # the refused chunk was never accepted; the client replays it
    assert _status(harness, stream_id) == "reconnect_pending"
