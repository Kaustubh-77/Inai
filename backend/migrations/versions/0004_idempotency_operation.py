"""Bind each Idempotency-Key to the operation it was first used for (Prompt 15, audit S16).

``processed_operations.operation`` records the operation name and the target resource IDs (for
example ``edit_message:<message id>``). It never contains request content. Reusing a key for a
different operation is refused with 422 ``idempotency_key_reused`` instead of silently skipping
the second operation.

Rows written before this migration have no operation (NULL) and keep the previous behaviour
until they are pruned with the tombstones (``INAI_TOMBSTONE_RETENTION_DAYS``).

Revision ID: 0004_idempotency_operation
Revises: 0003_full_day_segments
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_idempotency_operation"
down_revision: str | None = "0003_full_day_segments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE processed_operations ADD COLUMN operation TEXT"
        " CHECK (operation IS NULL OR length(operation) <= 200)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE processed_operations DROP COLUMN operation")
