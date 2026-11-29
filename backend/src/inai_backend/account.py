"""Account deletion (FR-12, T7.4).

Order of operations, chosen so a failure can never leave transcript data behind:
1. In one transaction: record a deleted-account guard (SHA-256 of the auth subject only) and
   delete the user row, which cascades to every user-owned table.
2. Close the user's live stream sockets.
3. Delete the Firebase Authentication user.

If step 3 fails (identity provider unreachable), all server data is already gone. The response
says the deletion is incomplete; the client retries ``DELETE /v1/me`` with its still-valid token,
and the guard (which also blocks re-provisioning) lets the retry finish step 3. The local store is
wiped by the app.
"""

import datetime as dt
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from inai_backend.auth.users import subject_hash
from inai_backend.transcripts import SLOT_STATUSES


@dataclass(frozen=True)
class DeletedServerData:
    user_id: uuid.UUID | None
    live_stream_ids: list[uuid.UUID]


def delete_server_data(session: Session, subject: str) -> DeletedServerData:
    """Deletes the user's rows (if any) and records the guard. Idempotent."""
    user_id = session.execute(
        text("SELECT id FROM users WHERE auth_subject = :s FOR UPDATE"), {"s": subject}
    ).scalar_one_or_none()
    session.execute(
        text(
            "INSERT INTO deleted_accounts (subject_hash) VALUES (:h)"
            " ON CONFLICT (subject_hash) DO NOTHING"
        ),
        {"h": subject_hash(subject)},
    )
    if user_id is None:
        return DeletedServerData(None, [])
    live = list(
        session.execute(
            text(
                "SELECT client_stream_id FROM stream_checkpoints"
                " WHERE user_id = :u AND status = ANY(CAST(:st AS text[]))"
            ),
            {"u": user_id, "st": list(SLOT_STATUSES)},
        ).scalars()
    )
    # Cascades to settings, consents, days, conversations, messages, bookmarks, gaps, events,
    # checkpoints, tombstones and idempotency records.
    session.execute(text("DELETE FROM users WHERE id = :u"), {"u": user_id})
    return DeletedServerData(user_id, live)


def mark_auth_user_deleted(session: Session, subject: str) -> None:
    session.execute(
        text("UPDATE deleted_accounts SET auth_user_deleted = true WHERE subject_hash = :h"),
        {"h": subject_hash(subject)},
    )


def prune_deleted_account_guards(session: Session, now: dt.datetime, keep: dt.timedelta) -> int:
    """Guards outlive every token issued before deletion (Firebase ID tokens last one hour)."""
    rows = session.execute(
        text("DELETE FROM deleted_accounts WHERE deleted_at < :cut RETURNING subject_hash"),
        {"cut": now - keep},
    ).all()
    return len(rows)
