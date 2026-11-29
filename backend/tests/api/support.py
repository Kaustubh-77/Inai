"""Helpers for application tests: verifier double, WebSocket helpers, DB access."""

import datetime as dt
import json
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from inai_backend.asr.fake import FakeAsrConfig
from inai_backend.auth.verifier import InvalidToken, VerifiedPrincipal, VerifierUnavailable
from inai_backend.clock import ManualClock
from inai_backend.streaming.protocol import SCHEMA_VERSION, encode_chunk_frame
from inai_backend.text_normalization import SEARCH_NORM_VERSION, normalize_search_text

START = dt.datetime(2026, 11, 26, 10, 0, tzinfo=dt.UTC)
START_MS = int(START.timestamp() * 1000)


class FakeVerifier:
    """Test double for Firebase verification.

    ``good:<subject>`` is valid for one hour of the manual clock; ``short:<subject>:<seconds>``
    expires sooner. Anything else is rejected, standing in for invalid, expired or
    wrong-audience tokens. Subjects in ``revoked`` fail only when ``check_revoked`` is
    requested (as Firebase does); ``unavailable`` simulates an unreachable identity provider.
    """

    def __init__(self, clock: ManualClock) -> None:
        self._clock = clock
        self.revoked: set[str] = set()
        self.unavailable = False
        self.revocation_checks = 0

    def verify(self, id_token: str, *, check_revoked: bool = False) -> VerifiedPrincipal:
        if self.unavailable:
            raise VerifierUnavailable("test")
        parts = id_token.split(":")
        if parts[0] == "good" and len(parts) == 2 and parts[1]:
            principal = VerifiedPrincipal(parts[1], self._clock.now() + dt.timedelta(hours=1))
        elif parts[0] == "short" and len(parts) == 3:
            expiry = self._clock.now() + dt.timedelta(seconds=float(parts[2]))
            principal = VerifiedPrincipal(parts[1], expiry)
        else:
            raise InvalidToken("invalid")
        if check_revoked:
            self.revocation_checks += 1
            if principal.subject in self.revoked:
                raise InvalidToken("revoked")
        return principal


class FakeDirectory:
    """Test double for the Firebase account directory."""

    def __init__(self, verifier: FakeVerifier) -> None:
        self._verifier = verifier
        self.deleted: list[str] = []
        self.fail = False

    def delete_user(self, subject: str) -> None:
        if self.fail:
            raise VerifierUnavailable("test")
        self.deleted.append(subject)
        # Firebase rejects revocation-checked tokens of deleted users.
        self._verifier.revoked.add(subject)


def bearer(subject: str) -> dict[str, str]:
    return {"Authorization": f"Bearer good:{subject}"}


def envelope(msg_type: str, **fields: Any) -> str:
    body = {
        "schema_version": SCHEMA_VERSION,
        "event_id": str(uuid.uuid4()),
        "type": msg_type,
        "sent_at": START.isoformat(),
        **fields,
    }
    return json.dumps(body, default=str)


def chunk(
    stream_id: uuid.UUID,
    seq: int,
    *,
    speech: bool = True,
    duration_ms: int = 200,
    offset_ms: int | None = None,
) -> bytes:
    header = {
        "schema_version": SCHEMA_VERSION,
        "type": "audio.chunk",
        "stream_id": str(stream_id),
        "seq": seq,
        "capture_offset_ms": (seq - 1) * duration_ms if offset_ms is None else offset_ms,
        "duration_ms": duration_ms,
        "vad_speech": speech,
    }
    return encode_chunk_frame(header, b"\x00\x01" * 16)


@dataclass
class Harness:
    client: TestClient
    clock: ManualClock
    engine: Engine
    app: FastAPI
    asr: FakeAsrConfig
    verifier: "FakeVerifier | None" = None
    directory: "FakeDirectory | None" = None

    def rows(self, query: str, **params: Any) -> list[Any]:
        with self.engine.connect() as conn:
            return list(conn.execute(text(query), params).all())

    def scalar(self, query: str, **params: Any) -> Any:
        with self.engine.connect() as conn:
            return conn.execute(text(query), params).scalar()

    def execute(self, query: str, **params: Any) -> None:
        with self.engine.begin() as conn:
            conn.execute(text(query), params)

    def user_id(self, subject: str) -> uuid.UUID:
        self.client.get("/v1/me", headers=bearer(subject))
        value: uuid.UUID = self.scalar("SELECT id FROM users WHERE auth_subject = :s", s=subject)
        return value

    def conversation(self, subject: str, local_date: str = "2026-11-26") -> uuid.UUID:
        body = {"local_date": local_date, "timezone": "Asia/Kolkata"}
        response = self.client.post("/v1/conversations", json=body, headers=bearer(subject))
        assert response.status_code == 201, response.text
        return uuid.UUID(response.json()["id"])

    def message(
        self,
        subject: str,
        conversation_id: uuid.UUID,
        text_value: str,
        at_s: float,
        *,
        stream_id: uuid.UUID | None = None,
        key: str | None = None,
    ) -> uuid.UUID:
        """Seeds a final as the server would persist it (synthetic text only)."""
        user = self.user_id(subject)
        started = START + dt.timedelta(seconds=at_s)
        with self.engine.begin() as conn:
            rev = conn.execute(
                text(
                    "UPDATE users SET sync_counter = sync_counter + 1 WHERE id = :u"
                    " RETURNING sync_counter"
                ),
                {"u": user},
            ).scalar_one()
            message_id: uuid.UUID = conn.execute(
                text(
                    "INSERT INTO transcript_messages (user_id, conversation_id, source_stream_id,"
                    " source_event_key, original_text, search_text, search_norm_version,"
                    " started_at, ended_at, timestamp_source, sequence_number, sync_rev)"
                    " VALUES (:u, :c, :s, :k, :o, :st, :nv, :sa, :ea, 'provider_offsets', :q, :r)"
                    " RETURNING id"
                ),
                {
                    "u": user,
                    "c": conversation_id,
                    "s": stream_id or uuid.uuid4(),
                    "k": key or str(uuid.uuid4()),
                    "o": text_value,
                    "st": normalize_search_text(text_value),
                    "nv": SEARCH_NORM_VERSION,
                    "sa": started,
                    "ea": started + dt.timedelta(seconds=1),
                    "q": int(at_s * 10),
                    "r": rev,
                },
            ).scalar_one()
        return message_id


class StreamSocket:
    """Thin client over a Starlette test WebSocket speaking protocol schema 1."""

    def __init__(self, ws: Any) -> None:
        self.ws = ws

    def send(self, msg_type: str, **fields: Any) -> None:
        self.ws.send_text(envelope(msg_type, **fields))

    def auth(self, token: str) -> None:
        self.send("stream.auth", token=token)

    def start(
        self,
        stream_id: uuid.UUID,
        conversation_id: uuid.UUID | None = None,
        *,
        language: str = "en",
        audio_format: str = "fake/any",
        resume: bool = False,
        day_session_id: uuid.UUID | None = None,
    ) -> None:
        fields: dict[str, Any] = {"stream_id": str(stream_id), "resume": resume}
        if audio_format is not None:
            fields["audio_format"] = audio_format
        if not resume and day_session_id is not None:
            fields.update(
                mode="full_day_hybrid",
                day_session_id=str(day_session_id),
                language=language,
                anchor_utc_ms=START_MS,
            )
        elif not resume:
            fields.update(
                language=language,
                anchor_utc_ms=START_MS,
                conversation={
                    "id": str(conversation_id or uuid.uuid4()),
                    "local_date": "2026-11-26",
                    "timezone": "Asia/Kolkata",
                },
            )
        self.send("stream.start", **fields)

    def send_chunk(self, stream_id: uuid.UUID, seq: int, **kwargs: Any) -> None:
        self.ws.send_bytes(chunk(stream_id, seq, **kwargs))

    def recv(self) -> dict[str, Any]:
        data: dict[str, Any] = self.ws.receive_json()
        return data

    def recv_until(self, msg_type: str, limit: int = 30) -> dict[str, Any]:
        for _ in range(limit):
            message = self.recv()
            if message["type"] == msg_type:
                return message
        raise AssertionError(f"no {msg_type} message within {limit} messages")

    def control(self, msg_type: str, stream_id: uuid.UUID, **fields: Any) -> dict[str, Any]:
        """Send a control message and return the ``audio.ack`` that replies to it."""
        body = envelope(msg_type, stream_id=str(stream_id), **fields)
        event_id = json.loads(body)["event_id"]
        self.ws.send_text(body)
        for _ in range(30):
            message = self.recv()
            if message["type"] == "stream.closed":
                raise AssertionError(f"stream closed while waiting for reply: {message}")
            if message["type"] == "audio.ack" and message.get("in_reply_to") == event_id:
                return message
        raise AssertionError(f"no reply to {msg_type}")

    def expect_closed(self, code: str) -> dict[str, Any]:
        """Read until ``stream.closed`` and return it; its ``code`` must equal ``code``."""
        message = self.recv_until("stream.closed")
        assert message["code"] == code, message
        return message


def open_stream(
    h: Harness, subject: str, stream_id: uuid.UUID, conversation_id: uuid.UUID | None = None
) -> tuple[Any, StreamSocket, dict[str, Any]]:
    """Connect, authenticate and start a new stream. Returns (context, socket, first ack)."""
    cm = h.client.websocket_connect("/v1/stream")
    ws = StreamSocket(cm.__enter__())
    ws.auth(f"good:{subject}")
    ws.recv_until("stream.auth.ok")
    ws.start(stream_id, conversation_id)
    return cm, ws, ws.recv_until("audio.ack")


def open_day_stream(
    h: Harness, subject: str, stream_id: uuid.UUID, day_id: uuid.UUID
) -> tuple[Any, StreamSocket, dict[str, Any]]:
    """Connect, authenticate and start a Full-Day stream into an existing day."""
    cm = h.client.websocket_connect("/v1/stream")
    ws = StreamSocket(cm.__enter__())
    ws.auth(f"good:{subject}")
    ws.recv_until("stream.auth.ok")
    ws.start(stream_id, day_session_id=day_id)
    return cm, ws, ws.recv_until("audio.ack")
