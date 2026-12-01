"""Consent acknowledgements (privacy notice and recording-responsibility notice).

The user must acknowledge the current version of every required notice before a new recording
can start. A new notice version needs a new acknowledgement (re-prompt). Records are append-only
and are deleted with the account.
"""

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def status(
    session: Session, user_id: uuid.UUID, required: tuple[tuple[str, str], ...]
) -> dict[str, Any]:
    """Acknowledgement state of each required notice for this user."""
    accepted: set[tuple[str, str]] = set()
    if required:
        rows = session.execute(
            text(
                "SELECT DISTINCT consent_type, notice_version FROM consent_records "
                "WHERE user_id = :u"
            ),
            {"u": user_id},
        ).all()
        accepted = {(r.consent_type, r.notice_version) for r in rows}
    notices = [
        {"type": kind, "version": version, "accepted": (kind, version) in accepted}
        for kind, version in required
    ]
    return {"required": notices, "complete": all(n["accepted"] for n in notices)}


def is_complete(
    session: Session, user_id: uuid.UUID, required: tuple[tuple[str, str], ...]
) -> bool:
    complete: bool = status(session, user_id, required)["complete"]
    return complete


class UnknownNotice(ValueError):
    """The acknowledged notice type or version is not the current required one."""


def record(
    session: Session,
    user_id: uuid.UUID,
    required: tuple[tuple[str, str], ...],
    acknowledgements: list[tuple[str, str, str | None]],
    now: dt.datetime,
) -> None:
    """Stores acknowledgements of (type, version, locale). Only current versions of required
    notices are accepted, so an outdated app cannot record consent to text it did not show."""
    current = dict(required)
    for kind, version, _ in acknowledgements:
        if current.get(kind) != version:
            raise UnknownNotice(kind)
    existing = status(session, user_id, required)["required"]
    done = {(n["type"], n["version"]) for n in existing if n["accepted"]}
    for kind, version, locale in acknowledgements:
        if (kind, version) in done:
            continue  # idempotent: the first acknowledgement time is kept
        session.execute(
            text(
                "INSERT INTO consent_records (user_id, consent_type, notice_version, locale, "
                "accepted_at) VALUES (:u, :k, :v, :l, :t)"
            ),
            {"u": user_id, "k": kind, "v": version, "l": locale, "t": now},
        )
        done.add((kind, version))
