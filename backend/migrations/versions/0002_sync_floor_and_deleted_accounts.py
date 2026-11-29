"""Sync floor revision and deleted-account guard (Prompt 9: T1.5, T1.7, T7.4).

- ``users.sync_floor_rev``: highest revision whose tombstones were pruned. A pull cursor below it
  (other than 0, the full download) can no longer see every delete and receives
  ``cursor_expired`` (design.md section 7).
- ``deleted_accounts``: after account deletion, a still-valid Firebase ID token (up to one hour)
  must not silently re-provision an empty account. Only a SHA-256 hash of the auth subject is
  kept, with the deletion time and whether the Firebase user was deleted; rows are pruned after
  the configured window. No profile or transcript data is retained.

Revision ID: 0002_sync_floor_and_deleted_accounts
Revises: 0001_initial_schema
Create Date: 2026-11-30
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_sync_floor_and_deleted_accounts"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN sync_floor_rev BIGINT NOT NULL DEFAULT 0")
    op.execute(
        """
        CREATE TABLE deleted_accounts (
         subject_hash TEXT PRIMARY KEY CHECK (length(subject_hash) = 64),
         deleted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
         auth_user_deleted BOOLEAN NOT NULL DEFAULT false
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE deleted_accounts")
    op.execute("ALTER TABLE users DROP COLUMN sync_floor_rev")
