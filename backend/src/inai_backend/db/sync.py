"""Per-user sync revision counter (design.md section 7).

``next_sync_rev`` increments ``users.sync_counter`` with an UPDATE, which takes the user row lock
for the rest of the transaction. Commit order therefore equals revision order.
Lock order rule: when a transaction also locks a stream checkpoint, lock the checkpoint first.
"""

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session


def next_sync_rev(session: Session, user_id: uuid.UUID) -> int:
    value = session.execute(
        text(
            "UPDATE users SET sync_counter = sync_counter + 1 WHERE id = :u RETURNING sync_counter"
        ),
        {"u": user_id},
    ).scalar_one()
    return int(value)
