"""Conversation persistence and read models (T1.5 subset for the Specific Conversation slice).

Every query is scoped by the authenticated ``user_id``; a row of another user is reported exactly
like a missing row. Displayed text is ``edited_text`` when present, otherwise ``original_text``.
"""

import base64
import datetime as dt
import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from inai_backend.db.sync import next_sync_rev
from inai_backend.errors import ApiError, not_found


@dataclass(frozen=True)
class NewConversation:
    id: uuid.UUID
    local_date: dt.date
    timezone: str
    title: str | None


_CONVERSATION_COLUMNS = (
    "id, day_session_id, local_date, timezone, title, source, status, language_hint,"
    " started_at, ended_at, sync_rev, updated_at"
)


def _conversation(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "day_session_id": row.day_session_id,
        "local_date": row.local_date,
        "timezone": row.timezone,
        "title": row.title,
        "source": row.source,
        "status": row.status,
        "language": row.language_hint,
        "started_at": row.started_at,
        "ended_at": row.ended_at,
        "sync_rev": row.sync_rev,
        "updated_at": row.updated_at,
    }


def get_conversation_row(session: Session, user_id: uuid.UUID, conversation_id: uuid.UUID) -> Any:
    return session.execute(
        text(
            f"SELECT {_CONVERSATION_COLUMNS} FROM conversations"  # noqa: S608 (fixed columns)
            " WHERE id = :c AND user_id = :u"
        ),
        {"c": conversation_id, "u": user_id},
    ).one_or_none()


def create_specific_conversation(
    session: Session, user_id: uuid.UUID, new: NewConversation, now: dt.datetime
) -> tuple[dict[str, Any], bool]:
    """Create a standalone conversation. A repeat with the same id by the same owner returns the
    existing row (``created`` False); an id owned by someone else gives a generic conflict."""
    inserted = session.execute(
        text(
            "INSERT INTO conversations (id, user_id, local_date, timezone, title, source, status,"
            " started_at, sync_rev)"
            " VALUES (:id, :u, :d, :tz, :title, 'specific', 'active', :t, :rev)"
            " ON CONFLICT (id) DO NOTHING RETURNING id"
        ),
        {
            "id": new.id,
            "u": user_id,
            "d": new.local_date,
            "tz": new.timezone,
            "title": new.title,
            "t": now,
            "rev": next_sync_rev(session, user_id),
        },
    ).first()
    row = get_conversation_row(session, user_id, new.id)
    if row is None:
        raise ApiError(409, "id_conflict", "This identifier cannot be used")
    return _conversation(row), inserted is not None


def _encode_cursor(values: list[Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(values, default=str).encode()).decode()


def _decode_cursor(cursor: str) -> list[Any]:
    """Decodes a conversation-detail cursor and checks every value's type, so a malformed cursor
    is a 400 and never reaches the database as a failing cast."""
    invalid = ApiError(400, "invalid_cursor", "The cursor is not valid")
    try:
        values = json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except (ValueError, json.JSONDecodeError) as exc:
        raise invalid from exc
    if not isinstance(values, list) or len(values) != 4:
        raise invalid
    started, stream, seq, msg_id = values
    if not (isinstance(started, str) and isinstance(stream, str) and isinstance(msg_id, str)):
        raise invalid
    if not isinstance(seq, int) or isinstance(seq, bool) or not 0 <= seq < 2**63:
        raise invalid
    try:
        at = dt.datetime.fromisoformat(started)
        uuid.UUID(stream)
        uuid.UUID(msg_id)
    except ValueError as exc:
        raise invalid from exc
    if at.tzinfo is None:
        raise invalid
    return values


def conversation_detail(
    session: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    """Conversation with one page of messages, plus all capture gaps (gaps are few and the
    timeline needs them in position). Messages are ordered by (started_at, source_stream_id,
    sequence_number, id) as in design.md section 9."""
    row = get_conversation_row(session, user_id, conversation_id)
    if row is None:
        raise not_found()
    params: dict[str, Any] = {"u": user_id, "c": conversation_id, "lim": limit + 1}
    after = ""
    if cursor is not None:
        started, stream, seq, msg_id = _decode_cursor(cursor)
        # Keyset over exactly the ordering key, with NULL-safe values so row comparison is total.
        after = (
            " AND (COALESCE(started_at, created_at), source_stream_id,"
            " COALESCE(sequence_number, 0), id) > (CAST(:a_t AS timestamptz), CAST(:a_s AS uuid),"
            " CAST(:a_q AS bigint), CAST(:a_i AS uuid))"
        )
        params.update({"a_t": started, "a_s": stream, "a_q": seq, "a_i": msg_id})
    messages = session.execute(
        text(
            "SELECT id, source_stream_id, original_text, edited_text, display_text, edited_at,"  # noqa: S608
            " original_language, provider_locale, started_at, ended_at, timestamp_source,"
            " confidence, sequence_number, sync_rev, COALESCE(started_at, created_at) AS order_at"
            " FROM transcript_messages WHERE user_id = :u AND conversation_id = :c"
            + after
            + " ORDER BY COALESCE(started_at, created_at), source_stream_id,"
            " COALESCE(sequence_number, 0), id LIMIT :lim"
        ),
        params,
    ).all()
    has_more = len(messages) > limit
    page = messages[:limit]
    next_cursor = None
    if has_more:
        last = page[-1]
        next_cursor = _encode_cursor(
            [
                last.order_at.isoformat(),
                str(last.source_stream_id),
                int(last.sequence_number or 0),
                str(last.id),
            ]
        )
    gaps = session.execute(
        text(
            "SELECT id, reason, started_at, start_estimated, ended_at, end_estimated,"
            " source_stream_id"
            " FROM capture_gaps WHERE user_id = :u AND conversation_id = :c ORDER BY started_at, id"
        ),
        {"u": user_id, "c": conversation_id},
    ).all()
    return {
        **_conversation(row),
        "messages": [
            {
                "id": m.id,
                "stream_id": m.source_stream_id,
                "text": m.display_text,
                "original_text": m.original_text,
                "edited_text": m.edited_text,
                "edited_at": m.edited_at,
                "language": m.original_language,
                "provider_locale": m.provider_locale,
                "started_at": m.started_at,
                "ended_at": m.ended_at,
                "timestamp_source": m.timestamp_source,
                "confidence": float(m.confidence) if m.confidence is not None else None,
                "sync_rev": m.sync_rev,
            }
            for m in page
        ],
        "gaps": [
            {
                "id": g.id,
                "reason": g.reason,
                "started_at": g.started_at,
                "start_estimated": g.start_estimated,
                "ended_at": g.ended_at,
                "end_estimated": g.end_estimated,
                "stream_id": g.source_stream_id,
            }
            for g in gaps
        ],
        "next_cursor": next_cursor,
    }


def day_history(
    session: Session, user_id: uuid.UUID, date_from: dt.date, date_to: dt.date
) -> list[dict[str, Any]]:
    """Day-wise history by stored ``local_date``: day sessions with their conversations, plus
    standalone conversations under their own date (design.md section 10, Containment)."""
    days = session.execute(
        text(
            "SELECT id, local_date, timezone, status, started_at, ended_at FROM day_sessions"
            " WHERE user_id = :u AND local_date BETWEEN :f AND :t"
            " ORDER BY local_date DESC, started_at"
        ),
        {"u": user_id, "f": date_from, "t": date_to},
    ).all()
    convs = session.execute(
        text(
            f"SELECT {_CONVERSATION_COLUMNS},"  # noqa: S608 (fixed columns)
            " (SELECT count(*) FROM transcript_messages m"
            " WHERE m.conversation_id = c.id) AS message_count"
            " FROM conversations c WHERE user_id = :u AND local_date BETWEEN :f AND :t"
            " ORDER BY local_date DESC, started_at"
        ),
        {"u": user_id, "f": date_from, "t": date_to},
    ).all()
    by_date: dict[dt.date, dict[str, Any]] = {}

    def bucket(day: dt.date) -> dict[str, Any]:
        return by_date.setdefault(day, {"local_date": day, "day_sessions": [], "conversations": []})

    sessions_by_id: dict[uuid.UUID, dict[str, Any]] = {}
    for d in days:
        item = {
            "id": d.id,
            "timezone": d.timezone,
            "status": d.status,
            "started_at": d.started_at,
            "ended_at": d.ended_at,
            "conversations": [],
        }
        sessions_by_id[d.id] = item
        bucket(d.local_date)["day_sessions"].append(item)
    for c in convs:
        summary = {**_conversation(c), "message_count": int(c.message_count)}
        if c.day_session_id is not None and c.day_session_id in sessions_by_id:
            sessions_by_id[c.day_session_id]["conversations"].append(summary)
        else:
            bucket(c.local_date)["conversations"].append(summary)
    return [by_date[k] for k in sorted(by_date, reverse=True)]


def operation_key(name: str, *ids: uuid.UUID) -> str:
    """What an Idempotency-Key is bound to: an operation name and its target IDs. Never content."""
    return ":".join([name, *(str(i) for i in ids)])


def idempotency_key_reused() -> ApiError:
    return ApiError(
        422,
        "idempotency_key_reused",
        "This Idempotency-Key was already used for a different request",
        detail="Use a new Idempotency-Key for each operation.",
    )


def check_processed(
    session: Session, user_id: uuid.UUID, op_id: uuid.UUID, operation: str
) -> int | None:
    """Status of an already processed operation with this key, or None if the key is new.
    Raises ``idempotency_key_reused`` if the key was used for a different operation."""
    row = session.execute(
        text(
            "SELECT response_status, operation FROM processed_operations"
            " WHERE user_id = :u AND op_id = :o"
        ),
        {"u": user_id, "o": op_id},
    ).one_or_none()
    if row is None:
        return None
    # NULL: written before keys were bound to operations (0004); accepted as before.
    if row.operation is not None and row.operation != operation:
        raise idempotency_key_reused()
    return int(row.response_status)


def record_processed(
    session: Session, user_id: uuid.UUID, op_id: uuid.UUID, status: int, operation: str
) -> None:
    """Records the key for ``operation``. If a concurrent request already recorded the same key
    for a different operation, raises ``idempotency_key_reused`` so this transaction rolls back."""
    inserted = session.execute(
        text(
            "INSERT INTO processed_operations (user_id, op_id, response_status, operation)"
            " VALUES (:u, :o, :s, :op) ON CONFLICT (user_id, op_id) DO NOTHING RETURNING op_id"
        ),
        {"u": user_id, "o": op_id, "s": status, "op": operation},
    ).scalar_one_or_none()
    if inserted is not None:
        return
    existing = session.execute(
        text("SELECT operation FROM processed_operations WHERE user_id = :u AND op_id = :o"),
        {"u": user_id, "o": op_id},
    ).scalar_one_or_none()
    if existing is not None and existing != operation:
        raise idempotency_key_reused()
