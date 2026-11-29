"""Transcript tools (Prompt 9: T1.5-T1.8): edit/revert, rename, bookmarks, delete, split,
merge, export, search and the sync pull.

Rules (design.md sections 7, 10, 15):
- Every query is scoped by the authenticated ``user_id``; another user's row looks missing.
- ``original_text`` is never written here (the database trigger also forbids it). Edits set
  ``edited_text``; reverting sets it to NULL. ``search_text`` follows the displayed text.
- Text and title changes are compare-and-set against the caller's last known value. A mismatch
  is a 409 carrying the current server value; it is never silently overwritten (A4).
- Every synced row written gets its own ``sync_rev`` from one reserved block, under the per-user
  counter lock, so commit order equals revision order and pages can split anywhere.
- Deletes remove content immediately and leave content-free tombstones (ids only).
- Lock order: stream checkpoints first, then conversations (``FOR NO KEY UPDATE``, which does
  not block the key-share lock taken by a concurrent final's foreign-key check).
"""

import base64
import datetime as dt
import json
import uuid
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from inai_backend.conversations import (
    _CONVERSATION_COLUMNS,
    _conversation,
    _encode_cursor,
)
from inai_backend.errors import ApiError, not_found
from inai_backend.text_normalization import SEARCH_NORM_VERSION, normalize_search_text

SLOT_STATUSES = ("active", "paused", "reconnect_pending")
_ORDER_KEY = "COALESCE(started_at, created_at), source_stream_id, COALESCE(sequence_number, 0), id"
_MESSAGE_COLUMNS = (
    "id, conversation_id, source_stream_id, original_text, edited_text, display_text,"
    " edited_at, original_language, provider_locale, started_at, ended_at, timestamp_source,"
    " confidence, sync_rev"
)
_GAP_COLUMNS = (
    "id, conversation_id, day_session_id, source_stream_id, reason, started_at,"
    " start_estimated, ended_at, end_estimated, sync_rev"
)


# --- shared helpers ---------------------------------------------------------------------------


def reserve_sync_revs(session: Session, user_id: uuid.UUID, count: int) -> int:
    """Reserves ``count`` consecutive revisions; returns the first. Takes the user row lock."""
    last = session.execute(
        text(
            "UPDATE users SET sync_counter = sync_counter + :n WHERE id = :u RETURNING sync_counter"
        ),
        {"n": count, "u": user_id},
    ).scalar_one()
    return int(last) - count + 1


def message_out(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "stream_id": row.source_stream_id,
        "text": row.display_text,
        "original_text": row.original_text,
        "edited_text": row.edited_text,
        "edited_at": row.edited_at,
        "language": row.original_language,
        "provider_locale": row.provider_locale,
        "started_at": row.started_at,
        "ended_at": row.ended_at,
        "timestamp_source": row.timestamp_source,
        "confidence": float(row.confidence) if row.confidence is not None else None,
        "sync_rev": row.sync_rev,
    }


def _gap_out(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "day_session_id": row.day_session_id,
        "stream_id": row.source_stream_id,
        "reason": row.reason,
        "started_at": row.started_at,
        "start_estimated": row.start_estimated,
        "ended_at": row.ended_at,
        "end_estimated": row.end_estimated,
        "sync_rev": row.sync_rev,
    }


def _write_tombstones(
    session: Session,
    user_id: uuid.UUID,
    entries: list[tuple[str, uuid.UUID]],
    first_rev: int,
    merged_into: uuid.UUID | None = None,
) -> None:
    if not entries:
        return
    session.execute(
        text(
            "INSERT INTO sync_tombstones"
            " (user_id, entity_type, entity_id, merged_into_id, sync_rev)"
            " SELECT :u, x.t, x.e, :mi, x.r FROM unnest("
            " CAST(:types AS text[]), CAST(:ids AS uuid[]), CAST(:revs AS bigint[])) AS x(t, e, r)"
            " ON CONFLICT (user_id, entity_type, entity_id) DO UPDATE"
            " SET sync_rev = EXCLUDED.sync_rev, merged_into_id = EXCLUDED.merged_into_id,"
            " deleted_at = now()"
        ),
        {
            "u": user_id,
            "mi": merged_into,
            "types": [t for t, _ in entries],
            "ids": [e for _, e in entries],
            "revs": [first_rev + i for i in range(len(entries))],
        },
    )


def _slot_checkpoint_routes_to(
    session: Session, user_id: uuid.UUID, conversation_ids: list[uuid.UUID]
) -> list[Any]:
    """Locks every checkpoint routing to the conversations (checkpoints before conversations)."""
    return list(
        session.execute(
            text(
                "SELECT id, status, conversation_id FROM stream_checkpoints"
                " WHERE user_id = :u AND conversation_id = ANY(CAST(:c AS uuid[]))"
                " ORDER BY id FOR UPDATE"
            ),
            {"u": user_id, "c": conversation_ids},
        ).all()
    )


def _lock_conversation(session: Session, user_id: uuid.UUID, conversation_id: uuid.UUID) -> Any:
    return session.execute(
        text(
            f"SELECT {_CONVERSATION_COLUMNS}, segment_order FROM conversations"  # noqa: S608
            " WHERE id = :c AND user_id = :u FOR NO KEY UPDATE"
        ),
        {"c": conversation_id, "u": user_id},
    ).one_or_none()


def _conversation_out(session: Session, user_id: uuid.UUID, conversation_id: uuid.UUID) -> Any:
    row = session.execute(
        text(
            f"SELECT {_CONVERSATION_COLUMNS} FROM conversations"  # noqa: S608
            " WHERE id = :c AND user_id = :u"
        ),
        {"c": conversation_id, "u": user_id},
    ).one_or_none()
    return _conversation(row) if row is not None else None


# --- edit, revert, rename -------------------------------------------------------------------


def edit_message(
    session: Session,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    edited_text: str | None,
    expected_edited_text: str | None,
    now: dt.datetime,
) -> dict[str, Any]:
    """Edit (``edited_text`` set) or revert (``None``) with compare-and-set."""
    row = session.execute(
        text(
            f"SELECT {_MESSAGE_COLUMNS} FROM transcript_messages"  # noqa: S608
            " WHERE id = :m AND user_id = :u FOR NO KEY UPDATE"
        ),
        {"m": message_id, "u": user_id},
    ).one_or_none()
    if row is None:
        raise not_found()
    if row.edited_text == edited_text:
        return message_out(row)  # already in the intended state (retry or concurrent twin)
    if row.edited_text != expected_edited_text:
        raise ApiError(
            409,
            "edit_conflict",
            "This text was changed elsewhere",
            extra={
                "current": {
                    "edited_text": row.edited_text,
                    "original_text": row.original_text,
                    "sync_rev": row.sync_rev,
                }
            },
        )
    displayed = edited_text if edited_text is not None else row.original_text
    updated = session.execute(
        text(
            "UPDATE transcript_messages SET edited_text = :e, edited_at = :at,"  # noqa: S608
            " search_text = :st, search_norm_version = :nv, sync_rev = :rev, updated_at = now()"
            f" WHERE id = :m AND user_id = :u RETURNING {_MESSAGE_COLUMNS}"
        ),
        {
            "e": edited_text,
            "at": now if edited_text is not None else None,
            "st": normalize_search_text(displayed),
            "nv": SEARCH_NORM_VERSION,
            "rev": reserve_sync_revs(session, user_id, 1),
            "m": message_id,
            "u": user_id,
        },
    ).one()
    return message_out(updated)


def get_message(session: Session, user_id: uuid.UUID, message_id: uuid.UUID) -> dict[str, Any]:
    row = session.execute(
        text(
            f"SELECT {_MESSAGE_COLUMNS} FROM transcript_messages"  # noqa: S608
            " WHERE id = :m AND user_id = :u"
        ),
        {"m": message_id, "u": user_id},
    ).one_or_none()
    if row is None:
        raise not_found()
    return message_out(row)


def rename_conversation(
    session: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    title: str | None,
    expected_title: str | None,
) -> dict[str, Any]:
    row = _lock_conversation(session, user_id, conversation_id)
    if row is None:
        raise not_found()
    if row.title == title:
        return _conversation(row)
    if row.title != expected_title:
        raise ApiError(
            409,
            "rename_conflict",
            "This title was changed elsewhere",
            extra={"current": {"title": row.title, "sync_rev": row.sync_rev}},
        )
    session.execute(
        text(
            "UPDATE conversations SET title = :t, sync_rev = :rev, updated_at = now()"
            " WHERE id = :c AND user_id = :u"
        ),
        {
            "t": title,
            "rev": reserve_sync_revs(session, user_id, 1),
            "c": conversation_id,
            "u": user_id,
        },
    )
    return _conversation_out(session, user_id, conversation_id)  # type: ignore[no-any-return]


# --- bookmarks -----------------------------------------------------------------------------


def put_bookmark(
    session: Session, user_id: uuid.UUID, message_id: uuid.UUID, note: str | None
) -> dict[str, Any]:
    exists = session.execute(
        text("SELECT 1 FROM transcript_messages WHERE id = :m AND user_id = :u FOR KEY SHARE"),
        {"m": message_id, "u": user_id},
    ).first()
    if exists is None:
        raise not_found()
    row = session.execute(
        text(
            "INSERT INTO transcript_bookmarks (user_id, transcript_message_id, note, sync_rev)"
            " VALUES (:u, :m, :n, :rev)"
            " ON CONFLICT (user_id, transcript_message_id) DO UPDATE"
            " SET note = EXCLUDED.note, sync_rev = EXCLUDED.sync_rev"
            " RETURNING id, transcript_message_id, note, sync_rev, created_at"
        ),
        {"u": user_id, "m": message_id, "n": note, "rev": reserve_sync_revs(session, user_id, 1)},
    ).one()
    return {
        "id": row.id,
        "message_id": row.transcript_message_id,
        "note": row.note,
        "sync_rev": row.sync_rev,
        "created_at": row.created_at,
    }


def delete_bookmark(session: Session, user_id: uuid.UUID, message_id: uuid.UUID) -> None:
    """Idempotent: removing an absent bookmark succeeds; a missing message is 404."""
    exists = session.execute(
        text("SELECT 1 FROM transcript_messages WHERE id = :m AND user_id = :u FOR KEY SHARE"),
        {"m": message_id, "u": user_id},
    ).first()
    if exists is None:
        raise not_found()
    deleted = session.execute(
        text(
            "DELETE FROM transcript_bookmarks WHERE user_id = :u AND transcript_message_id = :m"
            " RETURNING id"
        ),
        {"u": user_id, "m": message_id},
    ).scalar_one_or_none()
    if deleted is not None:
        _write_tombstones(
            session, user_id, [("bookmark", deleted)], reserve_sync_revs(session, user_id, 1)
        )


# --- delete --------------------------------------------------------------------------------


def _children_for_tombstones(
    session: Session, user_id: uuid.UUID, conversation_ids: list[uuid.UUID]
) -> list[tuple[str, uuid.UUID]]:
    params = {"u": user_id, "c": conversation_ids}
    messages = session.execute(
        text(
            "SELECT id FROM transcript_messages"
            " WHERE user_id = :u AND conversation_id = ANY(CAST(:c AS uuid[]))"
        ),
        params,
    ).scalars()
    bookmarks = session.execute(
        text(
            "SELECT b.id FROM transcript_bookmarks b JOIN transcript_messages m"
            " ON m.id = b.transcript_message_id AND m.user_id = b.user_id"
            " WHERE b.user_id = :u AND m.conversation_id = ANY(CAST(:c AS uuid[]))"
        ),
        params,
    ).scalars()
    gaps = session.execute(
        text(
            "SELECT id FROM capture_gaps"
            " WHERE user_id = :u AND conversation_id = ANY(CAST(:c AS uuid[]))"
        ),
        params,
    ).scalars()
    return (
        [("message", m) for m in messages]
        + [("bookmark", b) for b in bookmarks]
        + [("capture_gap", g) for g in gaps]
    )


def _refuse_if_recording(checkpoints: list[Any]) -> None:
    if any(cp.status in SLOT_STATUSES for cp in checkpoints):
        raise ApiError(
            409,
            "conversation_recording",
            "This conversation is still being recorded",
            detail="Stop the recording before deleting, splitting or merging it.",
        )


def delete_conversation(session: Session, user_id: uuid.UUID, conversation_id: uuid.UUID) -> None:
    checkpoints = _slot_checkpoint_routes_to(session, user_id, [conversation_id])
    _refuse_if_recording(checkpoints)
    row = _lock_conversation(session, user_id, conversation_id)
    if row is None:
        raise not_found()
    entries = [
        ("conversation", conversation_id),
        *_children_for_tombstones(session, user_id, [conversation_id]),
    ]
    _write_tombstones(session, user_id, entries, reserve_sync_revs(session, user_id, len(entries)))
    # Cascades to messages, bookmarks, gaps and events; checkpoints keep metadata, routing NULL.
    session.execute(
        text("DELETE FROM conversations WHERE id = :c AND user_id = :u"),
        {"c": conversation_id, "u": user_id},
    )


def delete_day_session(session: Session, user_id: uuid.UUID, day_id: uuid.UUID) -> None:
    conversation_ids = list(
        session.execute(
            text("SELECT id FROM conversations WHERE user_id = :u AND day_session_id = :d"),
            {"u": user_id, "d": day_id},
        ).scalars()
    )
    checkpoints = _slot_checkpoint_routes_to(session, user_id, conversation_ids)
    _refuse_if_recording(checkpoints)
    day = session.execute(
        text("SELECT id FROM day_sessions WHERE id = :d AND user_id = :u FOR UPDATE"),
        {"d": day_id, "u": user_id},
    ).first()
    if day is None:
        raise not_found()
    entries = (
        [("day_session", day_id)]
        + [("conversation", c) for c in conversation_ids]
        + _children_for_tombstones(session, user_id, conversation_ids)
    )
    day_gaps = session.execute(
        text(
            "SELECT id FROM capture_gaps WHERE user_id = :u AND day_session_id = :d"
            " AND conversation_id IS NULL"
        ),
        {"u": user_id, "d": day_id},
    ).scalars()
    entries += [("capture_gap", g) for g in day_gaps]
    _write_tombstones(session, user_id, entries, reserve_sync_revs(session, user_id, len(entries)))
    session.execute(
        text("DELETE FROM day_sessions WHERE id = :d AND user_id = :u"),
        {"d": day_id, "u": user_id},
    )


# --- split and merge (A5) ------------------------------------------------------------------


@dataclass(frozen=True)
class SplitResult:
    conversation: dict[str, Any]
    new_conversation: dict[str, Any]
    moved_messages: int


def split_conversation(
    session: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    at_message_id: uuid.UUID,
    new_conversation_id: uuid.UUID,
    title: str | None,
) -> SplitResult:
    checkpoints = _slot_checkpoint_routes_to(session, user_id, [conversation_id])
    parent = _lock_conversation(session, user_id, conversation_id)
    if parent is None:
        raise not_found()
    at = session.execute(
        text(
            "SELECT COALESCE(started_at, created_at) AS at_time, source_stream_id AS at_stream,"
            " COALESCE(sequence_number, 0) AS at_seq, id FROM transcript_messages"
            " WHERE id = :m AND user_id = :u AND conversation_id = :c"
        ),
        {"m": at_message_id, "u": user_id, "c": conversation_id},
    ).one_or_none()
    if at is None:
        raise ApiError(422, "invalid_split_point", "The message is not in this conversation")
    key_params = {
        "u": user_id,
        "c": conversation_id,
        "t": at.at_time,
        "s": at.at_stream,
        "q": at.at_seq,
        "i": at.id,
    }
    after = (
        f"({_ORDER_KEY}) >= (CAST(:t AS timestamptz), CAST(:s AS uuid),"
        " CAST(:q AS bigint), CAST(:i AS uuid))"
    )
    moved = list(
        session.execute(
            text(
                "SELECT id FROM transcript_messages WHERE user_id = :u AND conversation_id = :c"  # noqa: S608
                f" AND {after} ORDER BY {_ORDER_KEY}"
            ),
            key_params,
        ).scalars()
    )
    remaining = session.execute(
        text(
            "SELECT count(*), max(ended_at) FROM transcript_messages"  # noqa: S608
            f" WHERE user_id = :u AND conversation_id = :c AND NOT {after}"
        ),
        key_params,
    ).one()
    if remaining[0] == 0:
        raise ApiError(
            409, "invalid_split_point", "A conversation cannot be split at its first message"
        )
    taken = session.execute(
        text("SELECT 1 FROM conversations WHERE id = :n"), {"n": new_conversation_id}
    ).first()
    if taken is not None:
        raise ApiError(409, "id_conflict", "This identifier cannot be used")

    moving_gaps = list(
        session.execute(
            text(
                "SELECT id FROM capture_gaps WHERE user_id = :u AND conversation_id = :c"
                " AND started_at >= :t ORDER BY started_at, id"
            ),
            {"u": user_id, "c": conversation_id, "t": at.at_time},
        ).scalars()
    )
    live = [cp for cp in checkpoints if cp.status in SLOT_STATUSES]
    first = reserve_sync_revs(session, user_id, 2 + len(moved) + len(moving_gaps))

    new_order = None
    if parent.day_session_id is not None and parent.segment_order is not None:
        session.execute(
            text(
                "UPDATE conversations SET segment_order = segment_order + 1"
                " WHERE user_id = :u AND day_session_id = :d AND segment_order > :o"
            ),
            {"u": user_id, "d": parent.day_session_id, "o": parent.segment_order},
        )
        new_order = parent.segment_order + 1
    source = "specific" if parent.source == "specific" else "manual_segment"
    session.execute(
        text(
            "INSERT INTO conversations (id, user_id, day_session_id, local_date, timezone, title,"
            " source, status, language_hint, started_at, ended_at, segment_order, sync_rev)"
            " VALUES (:n, :u, :d, :ld, :tz, :title, :src, :st, :lang, :sa, :ea, :o, :rev)"
        ),
        {
            "n": new_conversation_id,
            "u": user_id,
            "d": parent.day_session_id,
            "ld": parent.local_date,
            "tz": parent.timezone,
            "title": title,
            "src": source,
            "st": parent.status,
            "lang": parent.language_hint,
            "sa": at.at_time,
            "ea": parent.ended_at,
            "o": new_order,
            "rev": first,
        },
    )
    # The parent keeps the earlier part. If its live stream moves on, the parent is complete.
    session.execute(
        text(
            "UPDATE conversations SET sync_rev = :rev, updated_at = now(),"
            " status = CASE WHEN :live THEN 'completed' ELSE status END,"
            " ended_at = CASE WHEN :live THEN COALESCE(CAST(:end AS timestamptz), ended_at)"
            " ELSE ended_at END"
            " WHERE id = :c AND user_id = :u"
        ),
        {
            "rev": first + 1,
            "live": bool(live),
            "end": remaining[1],
            "c": conversation_id,
            "u": user_id,
        },
    )
    _move_messages(session, user_id, moved, new_conversation_id, first + 2)
    _move_gaps(session, user_id, moving_gaps, new_conversation_id, first + 2 + len(moved))
    session.execute(
        text(
            "UPDATE session_events SET conversation_id = :n"
            " WHERE user_id = :u AND conversation_id = :c AND occurred_at >= :t"
        ),
        {"n": new_conversation_id, "u": user_id, "c": conversation_id, "t": at.at_time},
    )
    if live:
        # New finals route to the conversation that now holds the live portion.
        session.execute(
            text(
                "UPDATE stream_checkpoints SET conversation_id = :n, updated_at = now()"
                " WHERE id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"n": new_conversation_id, "ids": [cp.id for cp in live]},
        )
    return SplitResult(
        conversation=_conversation_out(session, user_id, conversation_id),
        new_conversation=_conversation_out(session, user_id, new_conversation_id),
        moved_messages=len(moved),
    )


def _move_messages(
    session: Session, user_id: uuid.UUID, ids: list[uuid.UUID], target: uuid.UUID, first_rev: int
) -> None:
    if not ids:
        return
    session.execute(
        text(
            "UPDATE transcript_messages m SET conversation_id = :t, updated_at = now(),"
            " sync_rev = :first + x.ord - 1"
            " FROM unnest(CAST(:ids AS uuid[])) WITH ORDINALITY AS x(id, ord)"
            " WHERE m.id = x.id AND m.user_id = :u"
        ),
        {"t": target, "first": first_rev, "ids": ids, "u": user_id},
    )


def _move_gaps(
    session: Session, user_id: uuid.UUID, ids: list[uuid.UUID], target: uuid.UUID, first_rev: int
) -> None:
    if not ids:
        return
    session.execute(
        text(
            "UPDATE capture_gaps g SET conversation_id = :t, updated_at = now(),"
            " sync_rev = :first + x.ord - 1"
            " FROM unnest(CAST(:ids AS uuid[])) WITH ORDINALITY AS x(id, ord)"
            " WHERE g.id = x.id AND g.user_id = :u"
        ),
        {"t": target, "first": first_rev, "ids": ids, "u": user_id},
    )


@dataclass(frozen=True)
class MergeResult:
    conversation: dict[str, Any]
    merged_conversation_id: uuid.UUID
    other_title: str | None


def merge_conversations(
    session: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, other_id: uuid.UUID
) -> MergeResult:
    if conversation_id == other_id:
        raise ApiError(422, "invalid_merge", "A conversation cannot be merged with itself")
    checkpoints = _slot_checkpoint_routes_to(session, user_id, [conversation_id, other_id])
    rows = session.execute(
        text(
            f"SELECT {_CONVERSATION_COLUMNS}, segment_order FROM conversations"  # noqa: S608
            " WHERE user_id = :u AND id = ANY(CAST(:ids AS uuid[])) ORDER BY id FOR NO KEY UPDATE"
        ),
        {"u": user_id, "ids": [conversation_id, other_id]},
    ).all()
    if len(rows) != 2:
        raise not_found()
    a, b = rows
    same_day = a.day_session_id is not None and a.day_session_id == b.day_session_id
    same_date_standalone = (
        a.day_session_id is None
        and b.day_session_id is None
        and a.source == "specific"
        and b.source == "specific"
        and a.local_date == b.local_date
    )
    if not (same_day or same_date_standalone):
        raise ApiError(
            409,
            "merge_not_allowed",
            "Only conversations of the same day can be merged",
            detail="Merge works within one day session, or between standalone conversations"
            " on the same date.",
        )
    survivor, merged = sorted(rows, key=lambda r: (r.started_at, str(r.id)))
    live_on_merged = [
        cp for cp in checkpoints if cp.conversation_id == merged.id and cp.status in SLOT_STATUSES
    ]
    messages = list(
        session.execute(
            text(
                "SELECT id FROM transcript_messages WHERE user_id = :u AND conversation_id = :c"  # noqa: S608
                f" ORDER BY {_ORDER_KEY}"
            ),
            {"u": user_id, "c": merged.id},
        ).scalars()
    )
    gaps = list(
        session.execute(
            text(
                "SELECT id FROM capture_gaps WHERE user_id = :u AND conversation_id = :c"
                " ORDER BY started_at, id"
            ),
            {"u": user_id, "c": merged.id},
        ).scalars()
    )
    first = reserve_sync_revs(session, user_id, 2 + len(messages) + len(gaps))
    _move_messages(session, user_id, messages, survivor.id, first)
    _move_gaps(session, user_id, gaps, survivor.id, first + len(messages))
    session.execute(
        text(
            "UPDATE session_events SET conversation_id = :s"
            " WHERE user_id = :u AND conversation_id = :m"
        ),
        {"s": survivor.id, "u": user_id, "m": merged.id},
    )
    # Every checkpoint (live or historical) now routes to the survivor.
    session.execute(
        text(
            "UPDATE stream_checkpoints SET conversation_id = :s, updated_at = now()"
            " WHERE user_id = :u AND conversation_id = :m"
        ),
        {"s": survivor.id, "u": user_id, "m": merged.id},
    )
    ended = (
        None
        if survivor.ended_at is None or merged.ended_at is None
        else max(survivor.ended_at, merged.ended_at)
    )
    status = merged.status if live_on_merged else survivor.status
    session.execute(
        text(
            "UPDATE conversations SET status = :st, ended_at = :ea, sync_rev = :rev,"
            " updated_at = now() WHERE id = :s AND user_id = :u"
        ),
        {
            "st": status,
            "ea": ended,
            "rev": first + len(messages) + len(gaps),
            "s": survivor.id,
            "u": user_id,
        },
    )
    session.execute(
        text("DELETE FROM conversations WHERE id = :m AND user_id = :u"),
        {"m": merged.id, "u": user_id},
    )
    _write_tombstones(
        session,
        user_id,
        [("conversation", merged.id)],
        first + len(messages) + len(gaps) + 1,
        merged_into=survivor.id,
    )
    return MergeResult(
        conversation=_conversation_out(session, user_id, survivor.id),
        merged_conversation_id=merged.id,
        other_title=merged.title,
    )


# --- export --------------------------------------------------------------------------------

EXPORT_FORMAT_VERSION = 1
_GAP_REASON_TEXT = {
    "os_interruption": "another app or a call used the microphone",
    "network_loss": "the connection was lost",
    "permission_revoked": "microphone access was turned off",
    "route_change": "the audio device changed",
    "process_terminated": "the app was closed by the system",
    "auth_expired": "the sign-in expired",
    "provider_error": "speech recognition failed",
    "provider_throttle": "speech recognition was busy",
    "rotation_uncertain": "speech recognition restarted",
    "unknown": "unknown reason",
}


def export_conversation(
    session: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, include_original: bool
) -> tuple[str, str]:
    """Plain-text export (format 1, documented in docs/api/export-format.md).

    Uses the displayed text; with ``include_original`` an edited message also lists its
    original. Gaps appear in position and are never filled with text.
    """
    conv = session.execute(
        text(
            f"SELECT {_CONVERSATION_COLUMNS} FROM conversations"  # noqa: S608
            " WHERE id = :c AND user_id = :u"
        ),
        {"c": conversation_id, "u": user_id},
    ).one_or_none()
    if conv is None:
        raise not_found()
    zone = ZoneInfo(conv.timezone)
    messages = session.execute(
        text(
            "SELECT display_text, original_text, edited_text, started_at, created_at,"  # noqa: S608
            " timestamp_source FROM transcript_messages WHERE user_id = :u AND conversation_id = :c"
            f" ORDER BY {_ORDER_KEY}"
        ),
        {"u": user_id, "c": conversation_id},
    ).all()
    gaps = session.execute(
        text(
            "SELECT reason, started_at, ended_at, start_estimated, end_estimated FROM capture_gaps"
            " WHERE user_id = :u AND conversation_id = :c ORDER BY started_at, id"
        ),
        {"u": user_id, "c": conversation_id},
    ).all()

    def clock(value: dt.datetime | None) -> str:
        return value.astimezone(zone).strftime("%H:%M:%S") if value is not None else "--:--:--"

    items: list[tuple[dt.datetime, int, list[str]]] = []
    for m in messages:
        at = m.started_at or m.created_at
        approx = "~" if m.timestamp_source != "provider_offsets" else ""
        edited = " (edited)" if m.edited_text is not None else ""
        lines = [f"[{approx}{clock(m.started_at)}] {m.display_text}{edited}"]
        if include_original and m.edited_text is not None:
            lines.append(f"    Original: {m.original_text}")
        items.append((at, 1, lines))
    for g in gaps:
        start = ("~" if g.start_estimated else "") + clock(g.started_at)
        end = (("~" if g.end_estimated else "") + clock(g.ended_at)) if g.ended_at else "ongoing"
        reason = _GAP_REASON_TEXT.get(g.reason, "unknown reason")
        items.append((g.started_at, 0, [f"[{start} - {end}] -- Not captured: {reason} --"]))
    items.sort(key=lambda item: (item[0], item[1]))

    header = [
        f"Inai transcript export (format {EXPORT_FORMAT_VERSION})",
        f"Title: {conv.title or 'Conversation'}",
        f"Date: {conv.local_date.isoformat()} ({conv.timezone})",
        f'Times are local to {conv.timezone}. "~" marks approximate times.',
        "Automatic transcription can contain mistakes.",
        "",
    ]
    body = [line for _, _, lines in items for line in lines]
    filename = f"inai-{conv.local_date.isoformat()}-{str(conv.id)[:8]}.txt"
    return filename, "\n".join(header + body) + "\n"


# --- search (A10; strategy pending the T1.1 spike) -----------------------------------------


def _like_pattern(query: str) -> str:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def search_messages(
    session: Session,
    user_id: uuid.UUID,
    query: str,
    date_from: dt.date | None,
    date_to: dt.date | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    """Per-user bounded substring scan over ``search_text`` with the shared normalisation.

    This is one of the candidate strategies in design.md section 15. It needs no index and
    handles Indic combining marks exactly as the normalisation does; the T1.1 spike decides
    whether an index (for example trigram) replaces it.
    """
    normalized = normalize_search_text(query)
    if not normalized:
        raise ApiError(422, "invalid_query", "Enter text to search for")
    params: dict[str, Any] = {"u": user_id, "p": _like_pattern(normalized), "lim": limit + 1}
    filters = ""
    if date_from is not None:
        filters += " AND c.local_date >= :f"
        params["f"] = date_from
    if date_to is not None:
        filters += " AND c.local_date <= :t"
        params["t"] = date_to
    if cursor is not None:
        at, message_id = _decode_cursor_pair(cursor)
        filters += (
            " AND (COALESCE(m.started_at, m.created_at), m.id)"
            " < (CAST(:ca AS timestamptz), CAST(:ci AS uuid))"
        )
        params.update({"ca": at, "ci": message_id})
    rows = session.execute(
        text(
            "SELECT m.id, m.conversation_id, m.display_text, m.started_at, m.timestamp_source,"  # noqa: S608
            " COALESCE(m.started_at, m.created_at) AS order_at,"
            " c.title, c.local_date, c.timezone"
            " FROM transcript_messages m JOIN conversations c"
            " ON c.id = m.conversation_id AND c.user_id = m.user_id"
            " WHERE m.user_id = :u AND m.search_text LIKE :p ESCAPE '\\'"
            + filters
            + " ORDER BY COALESCE(m.started_at, m.created_at) DESC, m.id DESC LIMIT :lim"
        ),
        params,
    ).all()
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = (
        _encode_cursor([page[-1].order_at.isoformat(), str(page[-1].id)]) if has_more else None
    )
    return {
        "results": [
            {
                "message_id": r.id,
                "conversation_id": r.conversation_id,
                "conversation_title": r.title,
                "local_date": r.local_date,
                "timezone": r.timezone,
                "text": r.display_text,
                "started_at": r.started_at,
                "timestamp_source": r.timestamp_source,
            }
            for r in page
        ],
        "next_cursor": next_cursor,
    }


def _decode_cursor_pair(cursor: str) -> tuple[str, str]:
    try:
        values = json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except (ValueError, json.JSONDecodeError) as exc:
        raise ApiError(400, "invalid_cursor", "The cursor is not valid") from exc
    if not isinstance(values, list) or len(values) != 2:
        raise ApiError(400, "invalid_cursor", "The cursor is not valid")
    try:
        uuid.UUID(str(values[1]))
        dt.datetime.fromisoformat(str(values[0]))
    except ValueError as exc:
        raise ApiError(400, "invalid_cursor", "The cursor is not valid") from exc
    return str(values[0]), str(values[1])


# --- sync pull (A4) ------------------------------------------------------------------------


def sync_changes(session: Session, user_id: uuid.UUID, cursor: int, limit: int) -> dict[str, Any]:
    floor = session.execute(
        text("SELECT sync_floor_rev FROM users WHERE id = :u"), {"u": user_id}
    ).scalar_one()
    if cursor != 0 and cursor < floor:
        raise ApiError(
            410,
            "cursor_expired",
            "Sync history is no longer available",
            detail="Download everything again with cursor=0.",
        )
    index = session.execute(
        text(
            "SELECT kind, id, rev FROM ("
            " SELECT 'day_session' AS kind, id, sync_rev AS rev FROM day_sessions"
            "  WHERE user_id = :u AND sync_rev > :c"
            " UNION ALL SELECT 'conversation', id, sync_rev FROM conversations"
            "  WHERE user_id = :u AND sync_rev > :c"
            " UNION ALL SELECT 'message', id, sync_rev FROM transcript_messages"
            "  WHERE user_id = :u AND sync_rev > :c"
            " UNION ALL SELECT 'bookmark', id, sync_rev FROM transcript_bookmarks"
            "  WHERE user_id = :u AND sync_rev > :c"
            " UNION ALL SELECT 'capture_gap', id, sync_rev FROM capture_gaps"
            "  WHERE user_id = :u AND sync_rev > :c"
            " UNION ALL SELECT 'tombstone:' || entity_type, entity_id, sync_rev"
            "  FROM sync_tombstones WHERE user_id = :u AND sync_rev > :c"
            ") AS changes ORDER BY rev, kind, id LIMIT :lim"
        ),
        {"u": user_id, "c": cursor, "lim": limit + 1},
    ).all()
    has_more = len(index) > limit
    page = index[:limit]
    wanted: dict[str, list[uuid.UUID]] = {}
    for kind, entity_id, _ in page:
        wanted.setdefault(kind, []).append(entity_id)

    def fetch(sql: str, kind: str) -> list[Any]:
        ids = wanted.get(kind)
        if not ids:
            return []
        return list(session.execute(text(sql), {"u": user_id, "ids": ids}).all())

    any_ids = " AND id = ANY(CAST(:ids AS uuid[])) ORDER BY sync_rev"
    days = fetch(
        "SELECT id, local_date, timezone, mode, status, started_at, ended_at, sync_rev"  # noqa: S608
        " FROM day_sessions WHERE user_id = :u" + any_ids,
        "day_session",
    )
    conversations = fetch(
        f"SELECT {_CONVERSATION_COLUMNS} FROM conversations WHERE user_id = :u" + any_ids,  # noqa: S608
        "conversation",
    )
    messages = fetch(
        f"SELECT {_MESSAGE_COLUMNS} FROM transcript_messages WHERE user_id = :u" + any_ids,  # noqa: S608
        "message",
    )
    bookmarks = fetch(
        "SELECT id, transcript_message_id, note, sync_rev, created_at"  # noqa: S608
        " FROM transcript_bookmarks WHERE user_id = :u" + any_ids,
        "bookmark",
    )
    gaps = fetch(
        f"SELECT {_GAP_COLUMNS} FROM capture_gaps WHERE user_id = :u" + any_ids,  # noqa: S608
        "capture_gap",
    )
    tombstone_ids = [i for kind, i, _ in page if kind.startswith("tombstone:")]
    tombstones = (
        session.execute(
            text(
                "SELECT entity_type, entity_id, merged_into_id, sync_rev FROM sync_tombstones"
                " WHERE user_id = :u AND entity_id = ANY(CAST(:ids AS uuid[])) AND sync_rev > :c"
                " ORDER BY sync_rev"
            ),
            {"u": user_id, "ids": tombstone_ids, "c": cursor},
        ).all()
        if tombstone_ids
        else []
    )
    next_cursor = page[-1].rev if page else cursor
    return {
        "day_sessions": [
            {
                "id": d.id,
                "local_date": d.local_date,
                "timezone": d.timezone,
                "mode": d.mode,
                "status": d.status,
                "started_at": d.started_at,
                "ended_at": d.ended_at,
                "sync_rev": d.sync_rev,
            }
            for d in days
        ],
        "conversations": [_conversation(c) for c in conversations],
        "messages": [message_out(m) for m in messages],
        "bookmarks": [
            {
                "id": b.id,
                "message_id": b.transcript_message_id,
                "note": b.note,
                "sync_rev": b.sync_rev,
                "created_at": b.created_at,
            }
            for b in bookmarks
        ],
        "capture_gaps": [_gap_out(g) for g in gaps],
        "tombstones": [
            {
                "entity_type": t.entity_type,
                "entity_id": t.entity_id,
                "merged_into_id": t.merged_into_id,
                "sync_rev": t.sync_rev,
            }
            for t in tombstones
        ],
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


# --- maintenance ---------------------------------------------------------------------------


def prune_tombstones(session: Session, now: dt.datetime, retention: dt.timedelta) -> int:
    """Deletes tombstones (and idempotency records) older than ``retention`` and raises each
    affected user's ``sync_floor_rev`` so older cursors get ``cursor_expired``."""
    cutoff = now - retention
    pruned = session.execute(
        text(
            "WITH pruned AS (DELETE FROM sync_tombstones WHERE deleted_at < :cut"
            " RETURNING user_id, sync_rev),"
            " floors AS (SELECT user_id, max(sync_rev) AS rev FROM pruned GROUP BY user_id)"
            " UPDATE users u SET sync_floor_rev = GREATEST(u.sync_floor_rev, f.rev)"
            " FROM floors f WHERE u.id = f.user_id RETURNING u.id"
        ),
        {"cut": cutoff},
    ).all()
    session.execute(
        text("DELETE FROM processed_operations WHERE processed_at < :cut"), {"cut": cutoff}
    )
    return len(pruned)
