"""customer name from post-sales profile

Revision ID: 7632b2f95818
Revises: e6f00a0e8291
Create Date: 2026-12-04 15:25:39.056754

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7632b2f95818"
down_revision: str | Sequence[str] | None = "e6f00a0e8291"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Names already corrected in post-sales (Customer tab) become the booking's customer name,
    # which the case heading, lists, Centralize, MIS and letters use.
    op.execute(
        """
        UPDATE bookings b SET customer_name = left(btrim(p.legal_name), 150)
        FROM postsales_cases c JOIN customer_profiles p ON p.case_id = c.id
        WHERE c.booking_id = b.id AND btrim(coalesce(p.legal_name, '')) <> ''
          AND b.customer_name IS DISTINCT FROM left(btrim(p.legal_name), 150)
        """
    )


def downgrade() -> None:
    pass  # a data correction; nothing to undo
