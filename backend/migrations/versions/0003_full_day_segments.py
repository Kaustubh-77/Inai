"""Full-Day hybrid recording: day-attached streams and segment routing (T6.1, T6.2).

- ``stream_checkpoints.day_session_id``: the day a ``full_day_hybrid`` stream records into.
- ``segment_pending``: set when a boundary was applied; the next final opens a new conversation
  of that source (``auto_segment`` or ``manual_segment``). Conversations are created lazily, so
  an empty segment never exists.
- ``boundary_at`` and ``previous_conversation_id``: finals for speech that started before the
  boundary (late provider results) still go to the previous conversation.
- ``one_open_day_per_user``: at most one active, paused or interrupted day per user.

Revision ID: 0003_full_day_segments
Revises: 0002_sync_floor_deleted_acct
Create Date: 2026-11-30
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_full_day_segments"
down_revision: str | None = "0002_sync_floor_deleted_acct"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE stream_checkpoints
         ADD COLUMN day_session_id UUID,
         ADD COLUMN segment_pending TEXT
           CHECK (segment_pending IN ('auto_segment','manual_segment')),
         ADD COLUMN boundary_at TIMESTAMPTZ,
         ADD COLUMN previous_conversation_id UUID,
         ADD CONSTRAINT fk_checkpoint_day FOREIGN KEY (day_session_id, user_id)
           REFERENCES day_sessions(id, user_id) ON DELETE SET NULL (day_session_id),
         ADD CONSTRAINT fk_checkpoint_previous_conversation
           FOREIGN KEY (previous_conversation_id, user_id)
           REFERENCES conversations(id, user_id) ON DELETE SET NULL (previous_conversation_id)
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX one_open_day_per_user ON day_sessions (user_id)"
        " WHERE status IN ('active','paused','interrupted')"
    )


def downgrade() -> None:
    op.execute("DROP INDEX one_open_day_per_user")
    op.execute(
        """
        ALTER TABLE stream_checkpoints
         DROP CONSTRAINT fk_checkpoint_previous_conversation,
         DROP CONSTRAINT fk_checkpoint_day,
         DROP COLUMN previous_conversation_id,
         DROP COLUMN boundary_at,
         DROP COLUMN segment_pending,
         DROP COLUMN day_session_id
        """
    )
