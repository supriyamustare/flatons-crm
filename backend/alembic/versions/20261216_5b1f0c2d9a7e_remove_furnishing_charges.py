"""remove furnishing charges from cost sheets and ledgers

Revision ID: 5b1f0c2d9a7e
Revises: 4ecf52550e63
Create Date: 2026-12-16 15:45:00

Furnishing is no longer charged: drop the rate from project and unit cost sheets and
the Furnishing lines from ledgers. The charge_head enum keeps the 'furnishing' value
(Postgres can't drop enum values safely) but nothing uses it any more.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "5b1f0c2d9a7e"
down_revision: str | Sequence[str] | None = "4ecf52550e63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DELETE FROM ledger_charges WHERE head = 'furnishing'")
    op.execute(
        "UPDATE projects SET cost_sheet = cost_sheet - 'furnishing_per_sqft' "
        "WHERE cost_sheet ? 'furnishing_per_sqft'"
    )
    op.execute(
        "UPDATE units SET cost_sheet = cost_sheet - 'furnishing_per_sqft' "
        "WHERE cost_sheet ? 'furnishing_per_sqft'"
    )


def downgrade() -> None:
    # The removed rates and ledger lines aren't restored; furnishing simply stays at zero.
    pass
