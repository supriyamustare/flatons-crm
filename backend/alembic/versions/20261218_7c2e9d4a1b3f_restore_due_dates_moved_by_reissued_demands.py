"""restore stage due dates that a corrected / revised demand letter moved forward

Revision ID: 7c2e9d4a1b3f
Revises: 5b1f0c2d9a7e
Create Date: 2026-12-18 13:00:00

Sending a corrected version of an issued letter used to reset its stages' due dates
to the new letter's due date, wiping the interest built up. Put each such stage back
to the earliest due date of the letters in that chain the customer actually received.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "7c2e9d4a1b3f"
down_revision: str | Sequence[str] | None = "5b1f0c2d9a7e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


REPAIR_SQL = """
        WITH RECURSIVE chain AS (
            -- every letter that replaced another, linked back to the letters before it
            SELECT d.id AS head, d.supersedes_id AS prev_id
            FROM demands d WHERE d.supersedes_id IS NOT NULL
            UNION ALL
            SELECT c.head, p.supersedes_id
            FROM chain c JOIN demands p ON p.id = c.prev_id
            WHERE p.supersedes_id IS NOT NULL
        ),
        sent AS (
            -- letters the customer received that a later version replaced, per stage
            SELECT p.case_id, p.due_date,
                   COALESCE(s.seq::int, p.stage_seq) AS seq
            FROM chain c
            JOIN demands p ON p.id = c.prev_id
            LEFT JOIN LATERAL jsonb_array_elements_text(
                CASE WHEN jsonb_typeof(p.covers) = 'array' THEN p.covers ELSE '[]'::jsonb END
            ) AS s(seq) ON TRUE
            WHERE p.issued_at IS NOT NULL
        ),
        earliest AS (
            SELECT case_id, seq, MIN(due_date) AS due_date FROM sent GROUP BY case_id, seq
        )
        UPDATE ledger_schedule_items i
        SET due_date = e.due_date
        FROM ledgers l, earliest e
        WHERE i.ledger_id = l.id AND l.case_id = e.case_id AND i.seq = e.seq
          AND i.due_date IS NOT NULL AND i.due_date > e.due_date
        """


def upgrade() -> None:
    op.execute(REPAIR_SQL)


def downgrade() -> None:
    pass  # the earlier (moved) dates aren't kept; nothing to undo
