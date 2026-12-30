"""a cancellation is approved by the finance approver alone

Revision ID: c4e8a2b6d1f3
Revises: b7d2e4f6a8c1
Create Date: 2026-12-30 12:00:00

Manager's instruction (30 Dec 2026): the finance approver approves a cancellation and proceeds with
the refund; no separate management approval. Settlements already checked by finance move on.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c4e8a2b6d1f3"
down_revision: str | Sequence[str] | None = "b7d2e4f6a8c1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE cancellations SET status = 'approved'
        WHERE status = 'settlement_proposed' AND approvals @> '[{"kind": "finance"}]'::jsonb
        """
    )


def downgrade() -> None:
    pass  # an approval isn't undone
