"""GST payment as a receipt source

Revision ID: 979055ca1811
Revises: c175a732a508
Create Date: 2026-12-07 12:55:12.429980

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "979055ca1811"
down_revision: str | Sequence[str] | None = "c175a732a508"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # "Paid from: GST payment" on receipts
    op.execute("ALTER TYPE fund_source ADD VALUE IF NOT EXISTS 'gst'")


def downgrade() -> None:
    # PostgreSQL can't drop an enum value; receipts recorded as GST payments become own funds
    op.execute("UPDATE receipts SET source = 'own' WHERE source = 'gst'")
