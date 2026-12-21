"""interest base rate (SBI highest MCLR) 8.85% instead of 8.95%

Revision ID: 9e4b6a7c3d21
Revises: 8d3a5e6f2c10
Create Date: 2026-12-18 17:10:00

The manual working uses SBI MCLR 8.85% + 2% = 10.85%. Projects with no rate of their own used the
built-in 8.95%; set 8.85% on those and on any that hold 8.95%. Other rates someone entered stay.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "9e4b6a7c3d21"
down_revision: str | Sequence[str] | None = "8d3a5e6f2c10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE projects
        SET cost_sheet = COALESCE(cost_sheet, '{}'::jsonb) || '{"interest_base_pct": 8.85}'::jsonb
        WHERE cost_sheet IS NULL
           OR NOT (cost_sheet ? 'interest_base_pct')
           OR (cost_sheet->>'interest_base_pct')::numeric = 8.95
        """
    )
    op.execute(
        """
        UPDATE units
        SET cost_sheet = cost_sheet || '{"interest_base_pct": 8.85}'::jsonb
        WHERE cost_sheet ? 'interest_base_pct'
          AND (cost_sheet->>'interest_base_pct')::numeric = 8.95
        """
    )


def downgrade() -> None:
    pass  # a rate is a setting; change it back in Cost sheet settings if needed
