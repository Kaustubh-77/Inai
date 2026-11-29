"""Day sessions for Full-Day hybrid recording (T6.1, design.md sections 8 and 10).

A day holds the conversations that Full-Day segmentation creates. While a stream records into
the day, the stream drives its status (pause, resume, stop, expiry; see streaming/service.py).
These REST operations cover the day itself: create, read, and explicit pause/resume/end when no
stream is live. "End Day" also ends the day's stream wherever it is.
"""

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from inai_backend.conversations import _CONVERSATION_COLUMNS, _conversation
from inai_backend.db.sync import next_sync_rev
from inai_backend.errors import ApiError, not_found
from inai_backend.streaming import service
from inai_backend.transcripts import reserve_sync_revs

_DAY_COLUMNS = "id, local_date, timezone, mode, status, started_at, ended_at, sync_rev"
OPEN_STATUSES = ("active", "paused", "interrupted")


def _day(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "local_date": row.local_date,
        "timezone": row.timezone,
        "mode": row.mode,
        "status": row.status,
        "started_at": row.started_at,
        "ended_at": row.ended_at,
        "sync_rev": row.sync_rev,
    }


def _get(session: Session, user_id: uuid.UUID, day_id: uuid.UUID, lock: bool = False) -> Any:
    return session.execute(
        text(
            f"SELECT {_DAY_COLUMNS} FROM day_sessions WHERE id = :d AND user_id = :u"  # noqa: S608
            + (" FOR UPDATE" if lock else "")
        ),
        {"d": day_id, "u": user_id},
    ).one_or_none()


def _open_day(session: Session, user_id: uuid.UUID) -> Any:
    return session.execute(
        text(
            f"SELECT {_DAY_COLUMNS} FROM day_sessions"  # noqa: S608
            " WHERE user_id = :u AND status = ANY(CAST(:st AS text[]))"
        ),
        {"u": user_id, "st": list(OPEN_STATUSES)},
    ).one_or_none()


def create_day(
    session: Session,
    user_id: uuid.UUID,
    day_id: uuid.UUID,
    local_date: dt.date,
    timezone: str,
    now: dt.datetime,
) -> tuple[dict[str, Any], bool]:
    """Starts a day (status ``active``). A repeat with the same id returns it; a second open
    day is refused with the open day's id so the client can resume it instead."""
    existing = _get(session, user_id, day_id)
    if existing is not None:
        return _day(existing), False
    try:
        with session.begin_nested():
            session.execute(
                text(
                    "INSERT INTO day_sessions (id, user_id, local_date, timezone, status,"
                    " started_at, sync_rev) VALUES (:d, :u, :ld, :tz, 'active', :now, :rev)"
                ),
                {
                    "d": day_id,
                    "u": user_id,
                    "ld": local_date,
                    "tz": timezone,
                    "now": now,
                    "rev": next_sync_rev(session, user_id),
                },
            )
    except IntegrityError as exc:
        open_day = _open_day(session, user_id)
        if open_day is not None:
            raise ApiError(
                409,
                "day_already_open",
                "A day is already open",
                detail="Resume or end the open day first.",
                extra={"day_session_id": str(open_day.id), "status": open_day.status},
            ) from exc
        raise ApiError(409, "id_conflict", "This identifier cannot be used") from exc
    return _day(_get(session, user_id, day_id)), True


def day_detail(session: Session, user_id: uuid.UUID, day_id: uuid.UUID) -> dict[str, Any]:
    day = _get(session, user_id, day_id)
    if day is None:
        raise not_found()
    conversations = session.execute(
        text(
            f"SELECT {_CONVERSATION_COLUMNS}, segment_order,"  # noqa: S608 (fixed columns)
            " (SELECT count(*) FROM transcript_messages m WHERE m.conversation_id = c.id)"
            " AS message_count FROM conversations c"
            " WHERE user_id = :u AND day_session_id = :d ORDER BY segment_order, started_at"
        ),
        {"u": user_id, "d": day_id},
    ).all()
    return {
        **_day(day),
        "conversations": [
            {
                **_conversation(c),
                "segment_order": c.segment_order,
                "message_count": int(c.message_count),
            }
            for c in conversations
        ],
    }


def _day_checkpoints(session: Session, user_id: uuid.UUID, day_id: uuid.UUID) -> list[Any]:
    return list(
        session.execute(
            text(
                "SELECT client_stream_id, status FROM stream_checkpoints"
                " WHERE user_id = :u AND day_session_id = :d"
                " AND status = ANY(CAST(:st AS text[])) FOR UPDATE"
            ),
            {"u": user_id, "d": day_id, "st": list(service.SLOT_HOLDING)},
        ).all()
    )


def _transition(
    session: Session,
    user_id: uuid.UUID,
    day_id: uuid.UUID,
    allowed_from: tuple[str, ...],
    to: str,
    ended_at: dt.datetime | None = None,
) -> dict[str, Any]:
    day = _get(session, user_id, day_id, lock=True)
    if day is None:
        raise not_found()
    if day.status == to:
        return _day(day)
    if day.status not in allowed_from:
        raise ApiError(409, "invalid_day_transition", f"A {day.status} day cannot become {to}")
    session.execute(
        text(
            "UPDATE day_sessions SET status = :st, ended_at = COALESCE(:e, ended_at),"
            " sync_rev = :rev, updated_at = now() WHERE id = :d AND user_id = :u"
        ),
        {
            "st": to,
            "e": ended_at,
            "rev": next_sync_rev(session, user_id),
            "d": day_id,
            "u": user_id,
        },
    )
    return _day(_get(session, user_id, day_id))


def _refuse_if_live(checkpoints: list[Any]) -> None:
    if any(cp.status in ("active", "reconnect_pending", "paused") for cp in checkpoints):
        raise ApiError(
            409,
            "day_recording",
            "This day is being recorded",
            detail="Use the recording controls to pause or resume.",
        )


def pause_day(session: Session, user_id: uuid.UUID, day_id: uuid.UUID) -> dict[str, Any]:
    _refuse_if_live(_day_checkpoints(session, user_id, day_id))
    return _transition(session, user_id, day_id, ("active",), "paused")


def resume_day(session: Session, user_id: uuid.UUID, day_id: uuid.UUID) -> dict[str, Any]:
    """Explicit "Resume day" (for example after an interruption); recording restarts with a
    new stream on this day."""
    _refuse_if_live(_day_checkpoints(session, user_id, day_id))
    return _transition(session, user_id, day_id, ("paused", "interrupted"), "active")


def end_day(
    session: Session, user_id: uuid.UUID, day_id: uuid.UUID, now: dt.datetime
) -> tuple[dict[str, Any], list[uuid.UUID]]:
    """Ends the day and any stream still recording into it. Returns the ended stream ids so
    their sockets can be closed with ``stream_ended``."""
    checkpoints = _day_checkpoints(session, user_id, day_id)
    ended: list[uuid.UUID] = []
    for cp in checkpoints:
        if service.end_stream(
            session,
            user_id,
            cp.client_stream_id,
            now,
            reason="day_session_end",
            from_statuses=service.SLOT_HOLDING,
        ):
            ended.append(cp.client_stream_id)
    open_ids = list(
        session.execute(
            text(
                "SELECT id FROM conversations WHERE user_id = :u AND day_session_id = :d"
                " AND status <> 'completed' ORDER BY segment_order, id"
            ),
            {"u": user_id, "d": day_id},
        ).scalars()
    )
    if open_ids:
        first = reserve_sync_revs(session, user_id, len(open_ids))
        session.execute(
            text(
                "UPDATE conversations c SET status = 'completed',"
                " ended_at = COALESCE(c.ended_at, :now), sync_rev = :first + x.ord - 1,"
                " updated_at = now()"
                " FROM unnest(CAST(:ids AS uuid[])) WITH ORDINALITY AS x(id, ord)"
                " WHERE c.id = x.id AND c.user_id = :u"
            ),
            {"now": now, "first": first, "ids": open_ids, "u": user_id},
        )
    day = _transition(session, user_id, day_id, OPEN_STATUSES, "completed", ended_at=now)
    return day, ended
