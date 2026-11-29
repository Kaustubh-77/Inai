"""Capture-gap reconciliation (design.md section 8, "Capture-gap reconciliation").

One canonical ``capture_gaps`` row per real gap, whichever of client report, server detection,
closure and retries arrives first. Canonical boundaries are a pure function of the stored inputs.
Every write runs after locking the originating stream's checkpoint row, then bumps ``sync_rev``
(lock order: checkpoint, then user counter). Gaps never carry text.
"""

import datetime as dt
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from inai_backend.db.sync import next_sync_rev

log = logging.getLogger(__name__)

GENERIC_SERVER_REASONS = frozenset({"network_loss", "unknown"})


@dataclass(frozen=True)
class GapInputs:
    client_start: dt.datetime | None
    client_end: dt.datetime | None
    server_start_bound: dt.datetime | None
    server_end_bound: dt.datetime | None


@dataclass(frozen=True)
class Canonical:
    started_at: dt.datetime
    start_estimated: bool
    ended_at: dt.datetime | None
    end_estimated: bool
    conflict: bool = False


def canonical(inputs: GapInputs) -> Canonical:
    cs, ce = inputs.client_start, inputs.client_end
    ss, se = inputs.server_start_bound, inputs.server_end_bound
    if cs is None and ss is None:
        raise ValueError("a gap needs a client start or a server start bound")

    if cs is None:
        assert ss is not None
        started, start_est = ss, True
    elif ss is None:
        started, start_est = cs, False
    else:
        started, start_est = max(cs, ss), cs < ss

    ended: dt.datetime | None
    if ce is None and se is None:
        ended, end_est = None, False
    elif ce is None:
        ended, end_est = se, True
    elif se is None:
        ended, end_est = ce, False
    else:
        ended, end_est = min(ce, se), ce > se

    if ended is not None and ended <= started:
        # Inconsistent inputs: fall back to the server bounds, both marked estimated.
        fb_start = ss if ss is not None else started
        fb_end = se
        if fb_end is not None and fb_end > fb_start:
            return Canonical(fb_start, True, fb_end, True, conflict=True)
        # No consistent end can be established; keep the gap open rather than invent one.
        return Canonical(fb_start, True, None, False, conflict=True)
    return Canonical(started, start_est, ended, end_est)


def overlaps(
    a_start: dt.datetime, a_end: dt.datetime | None, b_start: dt.datetime, b_end: dt.datetime | None
) -> bool:
    """Strict overlap with open ends; intervals that only touch do not overlap."""
    a_before_b_end = b_end is None or a_start < b_end
    b_before_a_end = a_end is None or b_start < a_end
    return a_before_b_end and b_before_a_end


def merged_reason(
    existing: str, existing_by_server: bool, incoming: str, incoming_by_server: bool
) -> str | None:
    """Canonical reason if compatible, else ``None`` (never merge)."""
    if existing == incoming:
        return existing
    if existing_by_server and not incoming_by_server and existing in GENERIC_SERVER_REASONS:
        return incoming
    if incoming_by_server and not existing_by_server and incoming in GENERIC_SERVER_REASONS:
        return existing
    return None


class StreamNotFound(Exception):
    pass


def _lock_checkpoint(session: Session, user_id: uuid.UUID, stream_id: uuid.UUID) -> Any:
    row = session.execute(
        text(
            "SELECT id, conversation_id, anchor_utc FROM stream_checkpoints"
            " WHERE user_id = :u AND client_stream_id = :s FOR UPDATE"
        ),
        {"u": user_id, "s": stream_id},
    ).one_or_none()
    if row is None:
        raise StreamNotFound
    return row


_GAP_COLUMNS = (
    "id, client_gap_id, server_gap_key, reason, reported_by, client_start, client_end,"
    " server_start_bound, server_end_bound, started_at, start_estimated, ended_at, end_estimated"
)


def _write(session: Session, user_id: uuid.UUID, gap_id: uuid.UUID, fields: dict[str, Any]) -> None:
    fields = dict(fields)
    fields["sync_rev"] = next_sync_rev(session, user_id)
    assignments = ", ".join(f"{name} = :{name}" for name in fields)
    session.execute(
        text(f"UPDATE capture_gaps SET {assignments}, updated_at = now() WHERE id = :gap_id"),  # noqa: S608 (fixed column names)
        {**fields, "gap_id": gap_id},
    )


def _apply(
    session: Session,
    user_id: uuid.UUID,
    row: Any,
    *,
    inputs: GapInputs,
    extra: dict[str, Any],
) -> uuid.UUID:
    result = canonical(inputs)
    if result.conflict:
        log.warning("gap_reconciliation_conflict")
    new = {
        "client_start": inputs.client_start,
        "client_end": inputs.client_end,
        "server_start_bound": inputs.server_start_bound,
        "server_end_bound": inputs.server_end_bound,
        "started_at": result.started_at,
        "start_estimated": result.start_estimated,
        "ended_at": result.ended_at,
        "end_estimated": result.end_estimated,
        **extra,
    }
    current = {name: getattr(row, name) for name in new}
    if current != new:  # idempotent: re-applying the same inputs changes nothing
        _write(session, user_id, row.id, new)
    gap_id: uuid.UUID = row.id
    return gap_id


def _insert(
    session: Session,
    user_id: uuid.UUID,
    stream_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    *,
    reason: str,
    reported_by: str,
    client_gap_id: uuid.UUID | None,
    server_gap_key: str | None,
    inputs: GapInputs,
) -> uuid.UUID:
    result = canonical(inputs)
    if result.conflict:
        log.warning("gap_reconciliation_conflict")
    gap_id: uuid.UUID = session.execute(
        text(
            "INSERT INTO capture_gaps (user_id, source_stream_id, conversation_id, client_gap_id,"
            " server_gap_key, reason, reported_by, client_start, client_end, server_start_bound,"
            " server_end_bound, started_at, start_estimated, ended_at, end_estimated, sync_rev,"
            " day_session_id)"
            " VALUES (:u, :s, :c, :cg, :sk, :r, :by, :cs, :ce, :ss, :se, :st, :ste, :en, :ene,"
            " :rev, (SELECT day_session_id FROM stream_checkpoints"
            " WHERE user_id = :u AND client_stream_id = :s))"
            " RETURNING id"
        ),
        {
            "u": user_id,
            "s": stream_id,
            "c": conversation_id,
            "cg": client_gap_id,
            "sk": server_gap_key,
            "r": reason,
            "by": reported_by,
            "cs": inputs.client_start,
            "ce": inputs.client_end,
            "ss": inputs.server_start_bound,
            "se": inputs.server_end_bound,
            "st": result.started_at,
            "ste": result.start_estimated,
            "en": result.ended_at,
            "ene": result.end_estimated,
            "rev": next_sync_rev(session, user_id),
        },
    ).scalar_one()
    return gap_id


def _candidates(
    session: Session,
    user_id: uuid.UUID,
    stream_id: uuid.UUID,
    start: dt.datetime,
    end: dt.datetime | None,
    reason: str,
    incoming_by_server: bool,
) -> list[tuple[Any, str]]:
    rows = session.execute(
        text(
            f"SELECT {_GAP_COLUMNS} FROM capture_gaps WHERE user_id = :u AND source_stream_id = :s"  # noqa: S608
        ),
        {"u": user_id, "s": stream_id},
    ).all()
    found = []
    for row in rows:
        existing_by_server = row.reported_by == "server"
        merged = merged_reason(row.reason, existing_by_server, reason, incoming_by_server)
        if merged is not None and overlaps(row.started_at, row.ended_at, start, end):
            found.append((row, merged))
    return found


def _reconcile(
    session: Session,
    user_id: uuid.UUID,
    stream_id: uuid.UUID,
    *,
    client_gap_id: uuid.UUID | None,
    server_gap_key: str | None,
    reason: str,
    incoming: GapInputs,
) -> uuid.UUID:
    by_server = server_gap_key is not None
    key_column = "server_gap_key" if by_server else "client_gap_id"
    key_value: uuid.UUID | str | None = server_gap_key if by_server else client_gap_id
    checkpoint = _lock_checkpoint(session, user_id, stream_id)
    own = session.execute(
        text(
            f"SELECT {_GAP_COLUMNS} FROM capture_gaps"  # noqa: S608
            f" WHERE user_id = :u AND source_stream_id = :s AND {key_column} = :k"
        ),
        {"u": user_id, "s": stream_id, "k": key_value},
    ).one_or_none()
    if not by_server and own is None:
        # client_gap_id is unique per user; a report for another stream of this user is rejected.
        other = session.execute(
            text("SELECT 1 FROM capture_gaps WHERE user_id = :u AND client_gap_id = :k"),
            {"u": user_id, "k": key_value},
        ).first()
        if other is not None:
            raise StreamNotFound

    if own is not None:
        merged = _merge_inputs(own, incoming, by_server)
        return _apply(session, user_id, own, inputs=merged, extra={})

    probe = canonical(incoming)
    matches = _candidates(
        session, user_id, stream_id, probe.started_at, probe.ended_at, reason, by_server
    )
    if len(matches) == 1:
        row, merged_r = matches[0]
        merged = _merge_inputs(row, incoming, by_server)
        return _apply(
            session,
            user_id,
            row,
            inputs=merged,
            extra={key_column: key_value, "reason": merged_r, "reported_by": "both"},
        )
    if len(matches) > 1:
        log.warning("gap_reconciliation_ambiguous")
    return _insert(
        session,
        user_id,
        stream_id,
        checkpoint.conversation_id,
        reason=reason,
        reported_by="server" if by_server else "client",
        client_gap_id=client_gap_id,
        server_gap_key=server_gap_key,
        inputs=incoming,
    )


def _merge_inputs(row: Any, incoming: GapInputs, by_server: bool) -> GapInputs:
    """Fill only the reporter's own inputs. A set end is never moved by a repeat."""
    if by_server:
        return GapInputs(
            client_start=row.client_start,
            client_end=row.client_end,
            server_start_bound=row.server_start_bound or incoming.server_start_bound,
            server_end_bound=row.server_end_bound or incoming.server_end_bound,
        )
    return GapInputs(
        client_start=row.client_start or incoming.client_start,
        client_end=row.client_end or incoming.client_end,
        server_start_bound=row.server_start_bound,
        server_end_bound=row.server_end_bound,
    )


def report_client_gap(
    session: Session,
    user_id: uuid.UUID,
    stream_id: uuid.UUID,
    client_gap_id: uuid.UUID,
    reason: str,
    start: dt.datetime,
    end: dt.datetime | None,
) -> uuid.UUID:
    return _reconcile(
        session,
        user_id,
        stream_id,
        client_gap_id=client_gap_id,
        server_gap_key=None,
        reason=reason,
        incoming=GapInputs(start, end, None, None),
    )


def record_server_gap(
    session: Session,
    user_id: uuid.UUID,
    stream_id: uuid.UUID,
    server_gap_key: str,
    reason: str,
    start_bound: dt.datetime,
    end_bound: dt.datetime | None = None,
) -> uuid.UUID:
    return _reconcile(
        session,
        user_id,
        stream_id,
        client_gap_id=None,
        server_gap_key=server_gap_key,
        reason=reason,
        incoming=GapInputs(None, None, start_bound, end_bound),
    )


def close_open_gaps(
    session: Session, user_id: uuid.UUID, stream_id: uuid.UUID, at: dt.datetime
) -> int:
    """Gap closure on first accepted audio: set ``server_end_bound`` where it is still unset."""
    _lock_checkpoint(session, user_id, stream_id)
    rows = session.execute(
        text(
            f"SELECT {_GAP_COLUMNS} FROM capture_gaps"  # noqa: S608
            " WHERE user_id = :u AND source_stream_id = :s AND server_end_bound IS NULL"
            " AND ended_at IS NULL AND started_at < :at"
        ),
        {"u": user_id, "s": stream_id, "at": at},
    ).all()
    for row in rows:
        inputs = GapInputs(row.client_start, row.client_end, row.server_start_bound, at)
        _apply(session, user_id, row, inputs=inputs, extra={})
    return len(rows)
