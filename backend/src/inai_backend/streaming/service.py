"""Stream lifecycle persistence (T2.1, T2.4, T2.6; design.md section 8 and 12).

Every checkpoint status change is a database compare-and-set (``UPDATE ... WHERE status = ...``
or a ``SELECT ... FOR UPDATE`` followed by a re-check), so resume and expiry can never both win,
even across server instances. Functions here are synchronous and take an open transaction.

Lock order: stream checkpoint row first, then the user's sync counter.
Nothing here stores audio; checkpoints hold IDs, sequence numbers and timing metadata only.
"""

import datetime as dt
import json
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from inai_backend.db.sync import next_sync_rev
from inai_backend.streaming.gaps import record_server_gap
from inai_backend.streaming.protocol import CloseCode, ConversationRef
from inai_backend.streaming.timeline import MessageTiming
from inai_backend.text_normalization import SEARCH_NORM_VERSION, normalize_search_text

SLOT_HOLDING = ("active", "paused", "reconnect_pending")


class StreamRejected(Exception):
    """The stream cannot start or resume. ``code`` is sent to the client as a close code."""

    def __init__(self, code: CloseCode, extra: dict[str, Any] | None = None) -> None:
        super().__init__(code.name)
        self.code = code
        self.extra = extra or {}


@dataclass(frozen=True)
class StreamState:
    checkpoint_id: uuid.UUID
    stream_id: uuid.UUID
    status: str
    conversation_id: uuid.UUID | None
    last_accepted_sequence: int
    anchor_utc: dt.datetime | None
    clock_skew_ms: int | None
    provider_id: str | None
    provider_locale: str | None
    provider_session_count: int
    language: str | None
    day_session_id: uuid.UUID | None = None


def _event(
    session: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    event_type: str,
    at: dt.datetime,
    metadata: dict[str, Any] | None = None,
) -> None:
    # Safe metadata only: identifiers, counters and reason codes. Never text or audio.
    session.execute(
        text(
            "INSERT INTO session_events"
            " (user_id, conversation_id, event_type, occurred_at, metadata)"
            " VALUES (:u, :c, :t, :at, CAST(:m AS jsonb))"
        ),
        {
            "u": user_id,
            "c": conversation_id,
            "t": event_type,
            "at": at,
            "m": json.dumps(metadata or {}),
        },
    )


def _set_conversation_status(
    session: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    status: str,
    ended_at: dt.datetime | None = None,
) -> None:
    if conversation_id is None:
        return
    session.execute(
        text(
            "UPDATE conversations SET status = :st, ended_at = COALESCE(:e, ended_at),"
            " sync_rev = :rev, updated_at = now() WHERE id = :c AND user_id = :u"
        ),
        {
            "st": status,
            "e": ended_at,
            "rev": next_sync_rev(session, user_id),
            "c": conversation_id,
            "u": user_id,
        },
    )


_STATE_COLUMNS = (
    "id, client_stream_id, status, conversation_id, last_accepted_sequence, anchor_utc,"
    " clock_skew_ms, provider_id, provider_locale, provider_session_count, grace_expires_at,"
    " day_session_id, segment_pending, previous_conversation_id, boundary_at"
)


def _set_day_status(
    session: Session,
    user_id: uuid.UUID,
    day_id: uuid.UUID | None,
    status: str,
    ended_at: dt.datetime | None = None,
) -> None:
    """Day session status follows its stream (design.md section 8, state table)."""
    if day_id is None:
        return
    session.execute(
        text(
            "UPDATE day_sessions SET status = :st, ended_at = COALESCE(:e, ended_at),"
            " sync_rev = :rev, updated_at = now()"
            " WHERE id = :d AND user_id = :u AND status <> 'completed' AND status <> :st"
        ),
        {
            "st": status,
            "e": ended_at,
            "rev": next_sync_rev(session, user_id),
            "d": day_id,
            "u": user_id,
        },
    )


def _state(row: Any, language: str | None = None) -> StreamState:
    return StreamState(
        checkpoint_id=row.id,
        stream_id=row.client_stream_id,
        status=row.status,
        conversation_id=row.conversation_id,
        last_accepted_sequence=int(row.last_accepted_sequence),
        anchor_utc=row.anchor_utc,
        clock_skew_ms=row.clock_skew_ms,
        provider_id=row.provider_id,
        provider_locale=row.provider_locale,
        provider_session_count=int(row.provider_session_count),
        language=language,
        day_session_id=row.day_session_id,
    )


def _lock(session: Session, user_id: uuid.UUID, stream_id: uuid.UUID) -> Any:
    return session.execute(
        text(
            f"SELECT {_STATE_COLUMNS} FROM stream_checkpoints"  # noqa: S608 (fixed columns)
            " WHERE user_id = :u AND client_stream_id = :s FOR UPDATE"
        ),
        {"u": user_id, "s": stream_id},
    ).one_or_none()


def _language_of(session: Session, conversation_id: uuid.UUID | None) -> str | None:
    if conversation_id is None:
        return None
    value = session.execute(
        text("SELECT language_hint FROM conversations WHERE id = :c"), {"c": conversation_id}
    ).scalar_one_or_none()
    return str(value) if value is not None else None


# --- expiry ---------------------------------------------------------------------------------


def _expire_locked(
    session: Session,
    user_id: uuid.UUID,
    row: Any,
    now: dt.datetime,
    grace_s: float,
    last_audio_end: dt.datetime | None,
) -> bool:
    """Expire a locked checkpoint if its grace window has passed. Returns True if it expired."""
    updated = session.execute(
        text(
            "UPDATE stream_checkpoints SET status = 'expired', grace_expires_at = NULL,"
            " updated_at = now() WHERE id = :id AND status = 'reconnect_pending'"
            " AND grace_expires_at <= :now RETURNING id"
        ),
        {"id": row.id, "now": now},
    ).first()
    if updated is None:
        return False
    _set_conversation_status(session, user_id, row.conversation_id, "interrupted")
    _set_day_status(session, user_id, row.day_session_id, "interrupted")
    # Start bound: end of the last accepted audio when known; otherwise the disconnect time.
    start_bound = last_audio_end or (row.grace_expires_at - dt.timedelta(seconds=grace_s))
    record_server_gap(
        session,
        user_id,
        row.client_stream_id,
        server_gap_key=f"expiry:{row.id}",
        reason="network_loss",
        start_bound=start_bound,
    )
    _event(
        session, user_id, row.conversation_id, "stream_expired", now, {"checkpoint_id": str(row.id)}
    )
    return True


def expire_due(
    session: Session,
    now: dt.datetime,
    grace_s: float,
    last_audio_end: dict[uuid.UUID, dt.datetime] | None = None,
    user_id: uuid.UUID | None = None,
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Expire every reconnect-pending stream whose grace window has passed.

    Returns ``(user_id, client_stream_id)`` of streams that expired in this transaction.
    ``SKIP LOCKED`` lets a concurrent resume that holds the row lock win or lose on its own terms.
    """
    params: dict[str, Any] = {"now": now}
    user_filter = ""
    if user_id is not None:
        user_filter = " AND user_id = :u"
        params["u"] = user_id
    rows = session.execute(
        text(
            f"SELECT user_id, {_STATE_COLUMNS} FROM stream_checkpoints"  # noqa: S608
            " WHERE status = 'reconnect_pending' AND grace_expires_at <= :now"
            f"{user_filter} FOR UPDATE SKIP LOCKED"
        ),
        params,
    ).all()
    expired = []
    for row in rows:
        end = (last_audio_end or {}).get(row.client_stream_id)
        if _expire_locked(session, row.user_id, row, now, grace_s, end):
            expired.append((row.user_id, row.client_stream_id))
    return expired


# --- start and resume -----------------------------------------------------------------------


def active_stream(session: Session, user_id: uuid.UUID) -> dict[str, Any] | None:
    row = session.execute(
        text(
            "SELECT client_stream_id, status, conversation_id, paused_at FROM stream_checkpoints"
            " WHERE user_id = :u AND status IN ('active', 'paused', 'reconnect_pending')"
        ),
        {"u": user_id},
    ).one_or_none()
    if row is None:
        return None
    return {
        "client_stream_id": str(row.client_stream_id),
        "status": row.status,
        "conversation_id": str(row.conversation_id) if row.conversation_id else None,
        "paused_at": row.paused_at.isoformat() if row.paused_at else None,
    }


def _prepare_conversation(
    session: Session, user_id: uuid.UUID, ref: ConversationRef, language: str, now: dt.datetime
) -> uuid.UUID:
    existing = session.execute(
        text("SELECT user_id, source, status FROM conversations WHERE id = :c FOR UPDATE"),
        {"c": ref.id},
    ).one_or_none()
    if existing is not None:
        # Recording into an existing conversation is only allowed for the owner's own fresh,
        # standalone conversation (for example one created through POST /v1/conversations).
        if (
            existing.user_id != user_id
            or existing.source != "specific"
            or existing.status != "active"
        ):
            raise StreamRejected(CloseCode.INVALID_CONVERSATION)
        routed = session.execute(
            text("SELECT 1 FROM stream_checkpoints WHERE user_id = :u AND conversation_id = :c"),
            {"u": user_id, "c": ref.id},
        ).first()
        if routed is not None:
            raise StreamRejected(CloseCode.INVALID_CONVERSATION)
        session.execute(
            text(
                "UPDATE conversations SET language_hint = :l, sync_rev = :rev, updated_at = now()"
                " WHERE id = :c"
            ),
            {"l": language, "rev": next_sync_rev(session, user_id), "c": ref.id},
        )
        return ref.id
    inserted = session.execute(
        text(
            "INSERT INTO conversations (id, user_id, local_date, timezone, title, source, status,"
            " language_hint, started_at, sync_rev)"
            " VALUES (:id, :u, :d, :tz, :title, 'specific', 'active', :l, :t, :rev)"
            " ON CONFLICT (id) DO NOTHING RETURNING id"
        ),
        {
            "id": ref.id,
            "u": user_id,
            "d": ref.local_date,
            "tz": ref.timezone,
            "title": ref.title,
            "l": language,
            "t": now,
            "rev": next_sync_rev(session, user_id),
        },
    ).first()
    if inserted is None:
        raise StreamRejected(CloseCode.INVALID_CONVERSATION)
    return ref.id


def start_stream(
    session: Session,
    user_id: uuid.UUID,
    *,
    stream_id: uuid.UUID,
    conversation: ConversationRef | None,
    continues_stream_id: uuid.UUID | None,
    language: str,
    provider_id: str,
    provider_locale: str,
    anchor_utc: dt.datetime,
    clock_skew_ms: int,
    now: dt.datetime,
    mode: str = "specific",
    day_session_id: uuid.UUID | None = None,
) -> StreamState:
    """Create a new stream. Raises ``StreamRejected``; the caller's transaction then rolls back,
    so a rejected stream leaves no checkpoint, conversation or event behind."""
    existing = _lock(session, user_id, stream_id)
    if existing is not None:
        code = {
            "expired": CloseCode.STREAM_EXPIRED,
            "ended": CloseCode.STREAM_ENDED,
        }.get(existing.status, CloseCode.STREAM_ALREADY_ACTIVE)
        raise StreamRejected(code)

    continued = None
    if continues_stream_id is not None:
        continued = _lock(session, user_id, continues_stream_id)
        if continued is None or continued.status != "expired":
            # Identical response for unknown, not owned and not expired.
            raise StreamRejected(CloseCode.STREAM_NOT_FOUND)

    # Claim the user's single active-stream slot first (partial unique index). A concurrent
    # start blocks here until the other transaction finishes, then fails.
    try:
        with session.begin_nested():
            checkpoint_id = session.execute(
                text(
                    "INSERT INTO stream_checkpoints (user_id, client_stream_id, status, anchor_utc,"
                    " clock_skew_ms, provider_id, provider_locale)"
                    " VALUES (:u, :s, 'active', :a, :k, :p, :pl) RETURNING id"
                ),
                {
                    "u": user_id,
                    "s": stream_id,
                    "a": anchor_utc,
                    "k": clock_skew_ms,
                    "p": provider_id,
                    "pl": provider_locale,
                },
            ).scalar_one()
    except IntegrityError as exc:
        raise StreamRejected(CloseCode.STREAM_ALREADY_ACTIVE) from exc

    day_id: uuid.UUID | None = None
    segment_pending: str | None = None
    previous_id: uuid.UUID | None = None
    boundary_at: dt.datetime | None = None
    if continued is not None and continued.day_session_id is not None:
        # A continued full-day stream keeps the day and its segment routing (A11).
        day_id = continued.day_session_id
        conversation_id = continued.conversation_id
        segment_pending = continued.segment_pending or (
            None if conversation_id is not None else "auto_segment"
        )
        previous_id = continued.previous_conversation_id
        boundary_at = continued.boundary_at
        _set_conversation_status(session, user_id, conversation_id, "active")
        _set_day_status(session, user_id, day_id, "active")
    elif continued is not None and continued.conversation_id is not None:
        conversation_id = continued.conversation_id
        _set_conversation_status(session, user_id, conversation_id, "active")
    elif mode == "full_day_hybrid":
        day = session.execute(
            text("SELECT id, status FROM day_sessions WHERE id = :d AND user_id = :u FOR UPDATE"),
            {"d": day_session_id, "u": user_id},
        ).one_or_none()
        if day is None or day.status == "completed":
            raise StreamRejected(CloseCode.INVALID_CONVERSATION)
        day_id = day.id
        # No conversation yet: the first accepted speech content creates one (no empty
        # segments).
        conversation_id = None
        segment_pending = "auto_segment"
        _set_day_status(session, user_id, day_id, "active")
    elif conversation is not None:
        conversation_id = _prepare_conversation(session, user_id, conversation, language, now)
    else:
        raise StreamRejected(CloseCode.INVALID_CONVERSATION)

    session.execute(
        text(
            "UPDATE stream_checkpoints SET conversation_id = :c, day_session_id = :d,"
            " segment_pending = :sp, previous_conversation_id = :pc, boundary_at = :ba"
            " WHERE id = :id"
        ),
        {
            "c": conversation_id,
            "d": day_id,
            "sp": segment_pending,
            "pc": previous_id,
            "ba": boundary_at,
            "id": checkpoint_id,
        },
    )
    _event(
        session,
        user_id,
        conversation_id,
        "stream_started",
        now,
        {"checkpoint_id": str(checkpoint_id), "continues": continued is not None},
    )
    row = _lock(session, user_id, stream_id)
    return _state(row, language)


def resume_stream(
    session: Session,
    user_id: uuid.UUID,
    stream_id: uuid.UUID,
    now: dt.datetime,
    grace_s: float,
    last_audio_end: dt.datetime | None,
) -> StreamState:
    """Resume an existing stream after reconnect. Expiry, if due, is committed before rejecting,
    so this function returns a ``StreamState`` whose status may be ``expired``."""
    row = _lock(session, user_id, stream_id)
    if row is None:
        raise StreamRejected(CloseCode.STREAM_NOT_FOUND)
    if row.status == "reconnect_pending":
        if row.grace_expires_at <= now:
            _expire_locked(session, user_id, row, now, grace_s, last_audio_end)
            row = _lock(session, user_id, stream_id)
        else:
            session.execute(
                text(
                    "UPDATE stream_checkpoints SET status = 'active', grace_expires_at = NULL,"
                    " updated_at = now() WHERE id = :id AND status = 'reconnect_pending'"
                ),
                {"id": row.id},
            )
            _event(
                session,
                user_id,
                row.conversation_id,
                "stream_resumed",
                now,
                {"checkpoint_id": str(row.id)},
            )
            row = _lock(session, user_id, stream_id)
    return _state(row, _language_of(session, row.conversation_id))


# --- per-connection transitions -------------------------------------------------------------


class ChunkOutcome(StrEnum):
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    OUT_OF_ORDER = "out_of_order"
    NOT_ACTIVE = "not_active"


def accept_chunk(
    session: Session, user_id: uuid.UUID, stream_id: uuid.UUID, seq: int
) -> tuple[ChunkOutcome, int]:
    """Accept ``seq`` only if it is exactly the next sequence number of an active stream.

    Returns the outcome and the checkpoint's ``last_accepted_sequence`` afterwards.
    Duplicates (at or below the last accepted) are acknowledged but not processed again.
    """
    accepted = session.execute(
        text(
            "UPDATE stream_checkpoints SET last_accepted_sequence = :seq, updated_at = now()"
            " WHERE user_id = :u AND client_stream_id = :s AND status = 'active'"
            " AND last_accepted_sequence = :seq - 1 RETURNING last_accepted_sequence"
        ),
        {"u": user_id, "s": stream_id, "seq": seq},
    ).first()
    if accepted is not None:
        return ChunkOutcome.ACCEPTED, seq
    row = session.execute(
        text(
            "SELECT status, last_accepted_sequence FROM stream_checkpoints"
            " WHERE user_id = :u AND client_stream_id = :s"
        ),
        {"u": user_id, "s": stream_id},
    ).one()
    last = int(row.last_accepted_sequence)
    if seq <= last:
        return ChunkOutcome.DUPLICATE, last
    if row.status != "active":
        return ChunkOutcome.NOT_ACTIVE, last
    return ChunkOutcome.OUT_OF_ORDER, last


def open_provider_session(session: Session, user_id: uuid.UUID, stream_id: uuid.UUID) -> int:
    """Increment and return the provider session ordinal for this stream."""
    value = session.execute(
        text(
            "UPDATE stream_checkpoints SET provider_session_count = provider_session_count + 1,"
            " updated_at = now() WHERE user_id = :u AND client_stream_id = :s"
            " RETURNING provider_session_count"
        ),
        {"u": user_id, "s": stream_id},
    ).scalar_one()
    return int(value)


def pause_stream(
    session: Session, user_id: uuid.UUID, stream_id: uuid.UUID, now: dt.datetime
) -> bool:
    row = session.execute(
        text(
            "UPDATE stream_checkpoints SET status = 'paused', paused_at = :now, updated_at = now()"
            " WHERE user_id = :u AND client_stream_id = :s AND status = 'active'"
            " RETURNING id, conversation_id, day_session_id"
        ),
        {"u": user_id, "s": stream_id, "now": now},
    ).first()
    if row is None:
        return False
    _set_conversation_status(session, user_id, row.conversation_id, "paused")
    _set_day_status(session, user_id, row.day_session_id, "paused")
    _event(session, user_id, row.conversation_id, "pause", now, {"checkpoint_id": str(row.id)})
    return True


def resume_paused(
    session: Session, user_id: uuid.UUID, stream_id: uuid.UUID, now: dt.datetime
) -> bool:
    row = session.execute(
        text(
            "UPDATE stream_checkpoints SET status = 'active', paused_at = NULL, updated_at = now()"
            " WHERE user_id = :u AND client_stream_id = :s AND status = 'paused'"
            " RETURNING id, conversation_id, day_session_id"
        ),
        {"u": user_id, "s": stream_id},
    ).first()
    if row is None:
        return False
    _set_conversation_status(session, user_id, row.conversation_id, "active")
    _set_day_status(session, user_id, row.day_session_id, "active")
    _event(session, user_id, row.conversation_id, "resume", now, {"checkpoint_id": str(row.id)})
    return True


def end_stream(
    session: Session,
    user_id: uuid.UUID,
    stream_id: uuid.UUID,
    now: dt.datetime,
    *,
    reason: str,
    from_statuses: tuple[str, ...],
) -> bool:
    """CAS to ``ended``. Returns True if this call ended the stream."""
    row = session.execute(
        text(
            "UPDATE stream_checkpoints SET status = 'ended', ended_reason = :r, paused_at = NULL,"
            " grace_expires_at = NULL, updated_at = now()"
            " WHERE user_id = :u AND client_stream_id = :s AND status = ANY(:from_statuses)"
            " RETURNING id, conversation_id, day_session_id"
        ),
        {"u": user_id, "s": stream_id, "r": reason, "from_statuses": list(from_statuses)},
    ).first()
    if row is None:
        return False
    _set_conversation_status(session, user_id, row.conversation_id, "completed", ended_at=now)
    # In Full-Day mode, stopping the stream ends the day ("End Day").
    _set_day_status(session, user_id, row.day_session_id, "completed", ended_at=now)
    event = "stream_ended_remotely" if reason == "remote_user_end" else "stream_ended"
    _event(session, user_id, row.conversation_id, event, now, {"checkpoint_id": str(row.id)})
    return True


def mark_disconnected(
    session: Session, user_id: uuid.UUID, stream_id: uuid.UUID, now: dt.datetime, grace_s: float
) -> bool:
    """Unexpected disconnect: an active stream holds its slot for the grace window.
    A paused stream stays paused (no timer)."""
    row = session.execute(
        text(
            "UPDATE stream_checkpoints SET status = 'reconnect_pending', grace_expires_at = :g,"
            " updated_at = now() WHERE user_id = :u AND client_stream_id = :s AND status = 'active'"
            " RETURNING id, conversation_id"
        ),
        {"u": user_id, "s": stream_id, "g": now + dt.timedelta(seconds=grace_s)},
    ).first()
    if row is None:
        return False
    _event(
        session,
        user_id,
        row.conversation_id,
        "stream_disconnected",
        now,
        {"checkpoint_id": str(row.id)},
    )
    return True


class RemoteEndOutcome(StrEnum):
    ENDED = "ended"
    ALREADY_ENDED = "already_ended"
    ALREADY_EXPIRED = "already_expired"
    NOT_PAUSED = "not_paused"
    NOT_FOUND = "not_found"


def end_paused_remotely(
    session: Session, user_id: uuid.UUID, stream_id: uuid.UUID, now: dt.datetime
) -> tuple[RemoteEndOutcome, uuid.UUID | None]:
    row = _lock(session, user_id, stream_id)
    if row is None:
        return RemoteEndOutcome.NOT_FOUND, None
    if row.status == "ended":
        return RemoteEndOutcome.ALREADY_ENDED, row.conversation_id
    if row.status == "expired":
        return RemoteEndOutcome.ALREADY_EXPIRED, row.conversation_id
    if row.status != "paused":
        return RemoteEndOutcome.NOT_PAUSED, row.conversation_id
    end_stream(
        session, user_id, stream_id, now, reason="remote_user_end", from_statuses=("paused",)
    )
    return RemoteEndOutcome.ENDED, row.conversation_id


# --- transcript finals ----------------------------------------------------------------------


@dataclass(frozen=True)
class PersistedFinal:
    message_id: uuid.UUID
    conversation_id: uuid.UUID
    created: bool
    # Set when this final opened a new Full-Day conversation (sent as segment.opened).
    opened_source: str | None = None


class BoundaryOutcome(StrEnum):
    APPLIED = "applied"
    RECORDED = "recorded"  # automatic suggestion while auto-segmentation is off
    PENDING = "pending"  # a boundary is already waiting for the next speech
    DUPLICATE = "duplicate"
    NOT_FULL_DAY = "not_full_day"


def _auto_segmentation_enabled(session: Session, user_id: uuid.UUID) -> bool:
    value = session.execute(
        text("SELECT auto_segmentation_enabled FROM user_settings WHERE user_id = :u"),
        {"u": user_id},
    ).scalar_one_or_none()
    return True if value is None else bool(value)


def _apply_boundary_locked(
    session: Session, user_id: uuid.UUID, checkpoint: Any, source: str, at: dt.datetime
) -> None:
    """Closes the current segment at ``at``; the next speech opens a new conversation."""
    session.execute(
        text(
            "UPDATE stream_checkpoints SET previous_conversation_id = conversation_id,"
            " conversation_id = NULL, segment_pending = :src, boundary_at = :at,"
            " updated_at = now() WHERE id = :id"
        ),
        {"src": source, "at": at, "id": checkpoint.id},
    )
    _set_conversation_status(session, user_id, checkpoint.conversation_id, "completed", ended_at=at)


def apply_boundary(
    session: Session,
    user_id: uuid.UUID,
    stream_id: uuid.UUID,
    *,
    source: str,
    at: dt.datetime,
    client_event_id: uuid.UUID,
    now: dt.datetime,
) -> BoundaryOutcome:
    """Segment boundary from native VAD (``auto_segment``) or the user (``manual_segment``).

    Idempotent by the client's event id (retries after a reconnect apply once). An automatic
    suggestion is applied only while auto-segmentation is enabled; otherwise it is recorded.
    """
    checkpoint = _lock(session, user_id, stream_id)
    if checkpoint is None or checkpoint.day_session_id is None:
        return BoundaryOutcome.NOT_FULL_DAY
    fresh = session.execute(
        text(
            "INSERT INTO session_events (user_id, day_session_id, conversation_id,"
            " client_event_id, event_type, occurred_at, metadata)"
            " VALUES (:u, :d, :c, :e, :t, :at, CAST(:m AS jsonb))"
            " ON CONFLICT (user_id, client_event_id) DO NOTHING RETURNING id"
        ),
        {
            "u": user_id,
            "d": checkpoint.day_session_id,
            "c": checkpoint.conversation_id,
            "e": client_event_id,
            "t": "boundary_manual" if source == "manual_segment" else "boundary_suggested",
            "at": at,
            "m": json.dumps({"checkpoint_id": str(checkpoint.id)}),
        },
    ).first()
    if fresh is None:
        return BoundaryOutcome.DUPLICATE
    if source == "auto_segment" and not _auto_segmentation_enabled(session, user_id):
        return BoundaryOutcome.RECORDED
    if checkpoint.conversation_id is None:
        if source == "manual_segment":
            session.execute(
                text("UPDATE stream_checkpoints SET segment_pending = :s WHERE id = :id"),
                {"s": source, "id": checkpoint.id},
            )
        return BoundaryOutcome.PENDING
    _apply_boundary_locked(session, user_id, checkpoint, source, at)
    return BoundaryOutcome.APPLIED


def _open_segment(
    session: Session,
    user_id: uuid.UUID,
    checkpoint: Any,
    started_at: dt.datetime,
    language: str | None,
) -> tuple[uuid.UUID, str]:
    """Creates the next conversation of the day on its first final (no empty segments)."""
    day = session.execute(
        text("SELECT local_date, timezone FROM day_sessions WHERE id = :d AND user_id = :u"),
        {"d": checkpoint.day_session_id, "u": user_id},
    ).one()
    source = checkpoint.segment_pending or "auto_segment"
    conversation_id = session.execute(
        text(
            "INSERT INTO conversations (user_id, day_session_id, local_date, timezone, source,"
            " status, language_hint, started_at, segment_order, sync_rev)"
            " SELECT :u, :d, :ld, :tz, :src, 'active', :lang, :sa,"
            " COALESCE(max(segment_order), 0) + 1, :rev"
            " FROM conversations WHERE user_id = :u AND day_session_id = :d"
            " RETURNING id"
        ),
        {
            "u": user_id,
            "d": checkpoint.day_session_id,
            "ld": day.local_date,
            "tz": day.timezone,
            "src": source,
            "lang": language,
            "sa": started_at,
            "rev": next_sync_rev(session, user_id),
        },
    ).scalar_one()
    session.execute(
        text(
            "UPDATE stream_checkpoints SET conversation_id = :c, segment_pending = NULL,"
            " updated_at = now() WHERE id = :id"
        ),
        {"c": conversation_id, "id": checkpoint.id},
    )
    _event(session, user_id, conversation_id, "segment_opened", started_at, {"source": source})
    return conversation_id, source


def persist_final(
    session: Session,
    user_id: uuid.UUID,
    stream_id: uuid.UUID,
    *,
    source_event_key: str,
    original_text: str,
    timing: MessageTiming,
    language: str | None,
    provider_locale: str | None,
    confidence: float | None,
    max_segment: dt.timedelta | None = None,
) -> PersistedFinal | None:
    """Persist a final result into the stream's *current* routing target, exactly once.

    Full-Day routing: a final for speech that started before the last boundary goes to the
    previous conversation; otherwise a pending boundary opens a new conversation now. Returns
    ``None`` if the stream no longer routes anywhere (its conversation was deleted).
    """
    checkpoint = _lock(session, user_id, stream_id)
    if checkpoint is None:
        return None
    existing = session.execute(
        text(
            "SELECT id, conversation_id FROM transcript_messages"
            " WHERE user_id = :u AND source_stream_id = :s AND source_event_key = :k"
        ),
        {"u": user_id, "s": stream_id, "k": source_event_key},
    ).one_or_none()
    if existing is not None:
        return PersistedFinal(existing.id, existing.conversation_id, created=False)

    target = checkpoint.conversation_id
    opened: str | None = None
    if checkpoint.day_session_id is not None:
        late = (
            checkpoint.previous_conversation_id is not None
            and checkpoint.boundary_at is not None
            and timing.started_at < checkpoint.boundary_at
        )
        if late:
            target = checkpoint.previous_conversation_id
        elif target is not None and max_segment is not None:
            began = session.execute(
                text("SELECT started_at FROM conversations WHERE id = :c AND user_id = :u"),
                {"c": target, "u": user_id},
            ).scalar_one_or_none()
            if began is not None and timing.started_at - began >= max_segment:
                # Configured maximum segment duration: close it at this final's start.
                _apply_boundary_locked(
                    session, user_id, checkpoint, "auto_segment", timing.started_at
                )
                checkpoint = _lock(session, user_id, stream_id)
                target = None
        if target is None and not late:
            target, opened = _open_segment(
                session, user_id, checkpoint, timing.started_at, language
            )
    if target is None:
        return None
    message_id = session.execute(
        text(
            "INSERT INTO transcript_messages (user_id, conversation_id, source_stream_id,"
            " source_event_key, original_text, search_text, search_norm_version,"
            " original_language, provider_locale, started_at, ended_at, timestamp_source,"
            " confidence, sequence_number, sync_rev)"
            " VALUES (:u, :c, :s, :k, :o, :st, :nv, :lang, :pl, :sa, :ea, :ts, :conf, :seq, :rev)"
            " RETURNING id"
        ),
        {
            "u": user_id,
            "c": target,
            "s": stream_id,
            "k": source_event_key,
            "o": original_text,
            "st": normalize_search_text(original_text),
            "nv": SEARCH_NORM_VERSION,
            "lang": language,
            "pl": provider_locale,
            "sa": timing.started_at,
            "ea": timing.ended_at,
            "ts": timing.source.value,
            "conf": confidence,
            "seq": timing.sequence_number,
            "rev": next_sync_rev(session, user_id),
        },
    ).scalar_one()
    return PersistedFinal(message_id, target, created=True, opened_source=opened)
