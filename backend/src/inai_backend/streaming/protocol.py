"""WebSocket protocol, schema version 1 (T2.1, design.md section 12).

Control messages are JSON text frames. Every message carries ``schema_version``, ``event_id``,
``type`` and ``sent_at``, and ``stream_id`` once a stream exists.

Audio framing decision: each ``audio.chunk`` is a single **binary** frame:
``[4-byte big-endian header length][UTF-8 JSON header][audio payload]``. One frame per chunk keeps
the header and its bytes atomic (no pairing of two frames) and avoids base64 overhead. The audio
encoding is not assumed: ``stream.start`` names an ``audio_format`` that must be one of the active
provider adapter's declared formats.

Tokens are only ever carried inside ``stream.auth`` / ``stream.reauth`` message bodies, never in
the URL, and are never logged.
"""

import datetime as dt
import json
import struct
import uuid
from enum import IntEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

SCHEMA_VERSION = 1


class CloseCode(IntEnum):
    """Application close codes (WebSocket private range 4000-4999)."""

    PROTOCOL_ERROR = 4000
    AUTH_FAILED = 4001
    AUTH_EXPIRED = 4002
    AUTH_TIMEOUT = 4003
    STREAM_NOT_FOUND = 4004
    STREAM_ALREADY_ACTIVE = 4009
    STREAM_EXPIRED = 4010
    STREAM_ENDED = 4011
    TRANSPORT_REPLACED = 4012
    SCHEMA_UNSUPPORTED = 4013
    LANGUAGE_UNAVAILABLE = 4014
    PROVIDER_UNAVAILABLE = 4015
    INVALID_CONVERSATION = 4016
    CONSENT_REQUIRED = 4017
    RATE_LIMITED = 4029
    SERVER_ERROR = 4500


CLOSE_MESSAGES: dict[CloseCode, str] = {
    CloseCode.PROTOCOL_ERROR: "The recording connection sent an invalid message.",
    CloseCode.AUTH_FAILED: "Sign-in could not be verified. Please sign in again.",
    CloseCode.AUTH_EXPIRED: "Your sign-in expired during the recording.",
    CloseCode.AUTH_TIMEOUT: "The recording connection did not authenticate in time.",
    CloseCode.STREAM_NOT_FOUND: "This recording could not be found.",
    CloseCode.STREAM_ALREADY_ACTIVE: "Another recording is already active on your account.",
    CloseCode.STREAM_EXPIRED: "This recording was interrupted and has ended.",
    CloseCode.STREAM_ENDED: "This recording has ended.",
    CloseCode.TRANSPORT_REPLACED: "This recording continued on a newer connection.",
    CloseCode.SCHEMA_UNSUPPORTED: "This app version is not supported. Please update.",
    CloseCode.LANGUAGE_UNAVAILABLE: "The selected language is not available for recording.",
    CloseCode.PROVIDER_UNAVAILABLE: "Speech recognition is temporarily unavailable.",
    CloseCode.INVALID_CONVERSATION: "This conversation cannot be recorded into.",
    CloseCode.CONSENT_REQUIRED: "Please read and accept the current notices before recording.",
    CloseCode.RATE_LIMITED: "Too many requests. Please wait and try again.",
    CloseCode.SERVER_ERROR: "Something went wrong on the server.",
}


def close_reason(code: CloseCode) -> str:
    """Stable string code, as used by the native engine and the problem-details payloads."""
    return {
        CloseCode.AUTH_TIMEOUT: "auth_failed",
        CloseCode.SERVER_ERROR: "server_error",
    }.get(code, code.name.lower())


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Envelope(_Strict):
    schema_version: int
    event_id: uuid.UUID
    sent_at: dt.datetime


class StreamAuth(Envelope):
    type: Literal["stream.auth"]
    token: str = Field(min_length=1, repr=False)


class StreamReauth(Envelope):
    type: Literal["stream.reauth"]
    token: str = Field(min_length=1, repr=False)


class ConversationRef(_Strict):
    id: uuid.UUID
    local_date: dt.date
    timezone: str = Field(min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=200)


class StreamStart(Envelope):
    type: Literal["stream.start"]
    stream_id: uuid.UUID
    resume: bool = False
    # New streams only:
    mode: Literal["specific", "full_day_hybrid"] = "specific"
    conversation: ConversationRef | None = None
    # Full-Day: the day the stream records into (created with POST /v1/day-sessions).
    day_session_id: uuid.UUID | None = None
    language: str | None = None
    audio_format: str | None = None
    anchor_utc_ms: int | None = None
    continues_stream_id: uuid.UUID | None = None


class _StreamScoped(Envelope):
    stream_id: uuid.UUID


class StreamPause(_StreamScoped):
    type: Literal["stream.pause"]


class StreamResume(_StreamScoped):
    type: Literal["stream.resume"]


class StreamEnd(_StreamScoped):
    type: Literal["stream.end"]


class SegmentSuggested(_StreamScoped):
    """Native VAD saw sustained silence starting at ``at_offset_ms`` (Full-Day only)."""

    type: Literal["segment.suggested"]
    at_offset_ms: int = Field(ge=0)


class SegmentNew(_StreamScoped):
    """The user asked for a new conversation at ``at_offset_ms`` (Full-Day only)."""

    type: Literal["segment.new"]
    at_offset_ms: int = Field(ge=0)


class CaptureGapReport(_StreamScoped):
    type: Literal["capture.gap"]
    client_gap_id: uuid.UUID
    reason: Literal[
        "os_interruption",
        "network_loss",
        "permission_revoked",
        "route_change",
        "process_terminated",
        "auth_expired",
        "unknown",
    ]
    start_offset_ms: int = Field(ge=0)
    end_offset_ms: int | None = Field(default=None, ge=0)


ClientMessage = Annotated[
    StreamAuth
    | StreamReauth
    | StreamStart
    | StreamPause
    | StreamResume
    | StreamEnd
    | CaptureGapReport
    | SegmentSuggested
    | SegmentNew,
    Field(discriminator="type"),
]
_client_adapter: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)


class ProtocolError(Exception):
    def __init__(self, code: CloseCode, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


# Control messages are small (the largest is stream.auth with an ID token of a few KiB). Larger
# text frames are rejected before JSON parsing. The ASGI server's ws_max_size must also be set
# (deployment), because it bounds what is read into memory in the first place.
MAX_TEXT_MESSAGE_CHARS = 16 * 1024


def parse_client_text(raw: str) -> ClientMessage:
    if len(raw) > MAX_TEXT_MESSAGE_CHARS:
        raise ProtocolError(CloseCode.PROTOCOL_ERROR, "message_too_large")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProtocolError(CloseCode.PROTOCOL_ERROR, "invalid_json") from exc
    if not isinstance(data, dict):
        raise ProtocolError(CloseCode.PROTOCOL_ERROR, "not_an_object")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ProtocolError(CloseCode.SCHEMA_UNSUPPORTED, "schema_unsupported")
    try:
        return _client_adapter.validate_python(data)
    except ValidationError as exc:
        # Field locations only; never echo values (a token may be among them).
        locs = sorted({".".join(str(p) for p in e["loc"]) for e in exc.errors()})
        raise ProtocolError(CloseCode.PROTOCOL_ERROR, "invalid_message:" + ",".join(locs)) from exc


class ChunkHeader(_Strict):
    schema_version: int
    type: Literal["audio.chunk"]
    stream_id: uuid.UUID
    seq: int = Field(ge=1)
    capture_offset_ms: int = Field(ge=0)
    duration_ms: int = Field(gt=0)
    vad_speech: bool


_HEADER_LEN = struct.Struct(">I")
MAX_HEADER_BYTES = 4096


def encode_chunk_frame(header: dict[str, Any], payload: bytes) -> bytes:
    """Client-side encoder (used by tests and as the reference for the native engines)."""
    raw = json.dumps(header, separators=(",", ":")).encode()
    return _HEADER_LEN.pack(len(raw)) + raw + payload


def parse_chunk_frame(frame: bytes, max_payload: int) -> tuple[ChunkHeader, bytes]:
    if len(frame) < _HEADER_LEN.size:
        raise ProtocolError(CloseCode.PROTOCOL_ERROR, "short_frame")
    (header_len,) = _HEADER_LEN.unpack_from(frame)
    if header_len == 0 or header_len > MAX_HEADER_BYTES:
        raise ProtocolError(CloseCode.PROTOCOL_ERROR, "bad_header_length")
    end = _HEADER_LEN.size + header_len
    if len(frame) < end:
        raise ProtocolError(CloseCode.PROTOCOL_ERROR, "truncated_header")
    try:
        data = json.loads(frame[_HEADER_LEN.size : end])
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ProtocolError(CloseCode.PROTOCOL_ERROR, "invalid_chunk_header") from exc
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise ProtocolError(CloseCode.SCHEMA_UNSUPPORTED, "schema_unsupported")
    try:
        header = ChunkHeader.model_validate(data)
    except ValidationError as exc:
        raise ProtocolError(CloseCode.PROTOCOL_ERROR, "invalid_chunk_header") from exc
    payload = frame[end:]
    if not payload or len(payload) > max_payload:
        raise ProtocolError(CloseCode.PROTOCOL_ERROR, "bad_payload_size")
    return header, payload


def server_message(msg_type: str, stream_id: uuid.UUID | None, **fields: Any) -> str:
    body: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "event_id": str(uuid.uuid4()),
        "type": msg_type,
        "sent_at": dt.datetime.now(dt.UTC).isoformat(),
    }
    if stream_id is not None:
        body["stream_id"] = str(stream_id)
    body.update(fields)
    return json.dumps(body, default=str, separators=(",", ":"))
