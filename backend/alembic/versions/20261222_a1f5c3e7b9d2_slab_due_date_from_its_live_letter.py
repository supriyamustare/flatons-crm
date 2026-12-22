"""each demanded slab is due on the due date of its live (sent) demand letter

Revision ID: a1f5c3e7b9d2
Revises: 9e4b6a7c3d21
Create Date: 2026-12-22 13:00:00

Interest on a demand counts from that letter's own due date (manager's working). Revised and
corrected letters used to keep the first letter's due date (and 7c2e9d4a1b3f moved some back);
put each slab in a sent demand on that demand's due date.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a1f5c3e7b9d2"
down_revision: str | Sequence[str] | None = "9e4b6a7c3d21"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REPAIR_SQL = """
WITH live AS (
    -- each slab of a sent demand still live, with that letter's due date (latest if several)
    SELECT DISTINCT ON (d.case_id, COALESCE(s.seq::int, d.stage_seq))
           d.case_id, COALESCE(s.seq::int, d.stage_seq) AS seq, d.due_date
    FROM demands d
    LEFT JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(d.covers) = 'array' THEN d.covers ELSE '[]'::jsonb END
    ) AS s(seq) ON TRUE
    WHERE d.status = 'issued' AND d.due_date IS NOT NULL
    ORDER BY d.case_id, COALESCE(s.seq::int, d.stage_seq), d.issued_at DESC NULLS LAST, d.id DESC
)
UPDATE ledger_schedule_items i
SET due_date = live.due_date
FROM ledgers l, live
WHERE i.ledger_id = l.id AND l.case_id = live.case_id AND i.seq = live.seq
  AND i.due_date IS DISTINCT FROM live.due_date
"""


def upgrade() -> None:
    op.execute(REPAIR_SQL)


def downgrade() -> None:
    pass  # the earlier dates aren't kept
