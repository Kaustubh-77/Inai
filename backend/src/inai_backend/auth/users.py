"""User provisioning: the verified Firebase subject maps to ``users.auth_subject``."""

import hashlib
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    auth_subject: str


class AccountDeleted(Exception):
    """The subject's account was deleted; a still-valid token must not re-create it."""


def subject_hash(subject: str) -> str:
    return hashlib.sha256(subject.encode("utf-8")).hexdigest()


def is_deleted_subject(session: Session, subject: str) -> bool:
    return (
        session.execute(
            text("SELECT 1 FROM deleted_accounts WHERE subject_hash = :h"),
            {"h": subject_hash(subject)},
        ).first()
        is not None
    )


def provision_user(session: Session, subject: str) -> CurrentUser:
    """Return the user for ``subject``, creating the row on first verified request.

    Safe under concurrency: ``ON CONFLICT DO NOTHING`` plus a re-read means two simultaneous
    first requests resolve to the same row. A subject in the deleted-account guard is refused.
    """
    existing = session.execute(
        text("SELECT id FROM users WHERE auth_subject = :s"), {"s": subject}
    ).scalar_one_or_none()
    if existing is not None:
        return CurrentUser(id=existing, auth_subject=subject)
    if is_deleted_subject(session, subject):
        raise AccountDeleted
    session.execute(
        text("INSERT INTO users (auth_subject) VALUES (:s) ON CONFLICT (auth_subject) DO NOTHING"),
        {"s": subject},
    )
    user_id = session.execute(
        text("SELECT id FROM users WHERE auth_subject = :s"), {"s": subject}
    ).scalar_one()
    return CurrentUser(id=user_id, auth_subject=subject)
