"""a sent demand is due on the date printed in the letter the customer received

Revision ID: b7d2e4f6a8c1
Revises: a1f5c3e7b9d2
Create Date: 2026-12-22 17:45:00

The letter says "... within N days, i.e. by 15-12-2026 (calculated from the demand date)". A letter
edited in Word goes out as it is, with the date it was made, so the CRM's due date (counted from the
day it was sent) could be later than the one the customer was told. Interest counts from the printed
date (manager's working): read it from each sent letter and put the demand and its slabs on it.
"""

import json
from collections.abc import Sequence
from datetime import timedelta

import sqlalchemy as sa

from alembic import op

revision: str = "b7d2e4f6a8c1"
down_revision: str | Sequence[str] | None = "a1f5c3e7b9d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    repair(op.get_bind())


def repair(bind) -> int:
    """Put each sent demand (and its slabs) on the due date printed in its sent letter. Returns how
    many demands changed."""
    from app.services.demand_doc import path_of, printed_due

    changed = 0
    demands = bind.execute(
        sa.text(
            "SELECT id, case_id, due_date, issued_at, stage_seq, covers FROM demands "
            "WHERE status = 'issued' AND issued_at IS NOT NULL"
        )
    ).fetchall()
    for d in demands:
        doc = bind.execute(
            sa.text(
                "SELECT file_path FROM demand_docs WHERE demand_id = :id AND created_at <= :until "
                "ORDER BY version DESC LIMIT 1"
            ),
            {"id": d.id, "until": d.issued_at + timedelta(minutes=5)},
        ).first()
        if doc is None or not doc.file_path:
            continue
        try:
            printed = printed_due(path_of(doc.file_path))
        except ValueError:
            printed = None
        if printed is None or printed == d.due_date:
            continue
        covers = d.covers if isinstance(d.covers, list) else json.loads(d.covers or "null")
        seqs = [int(s) for s in covers] if isinstance(covers, list) and covers else [d.stage_seq]
        bind.execute(
            sa.text("UPDATE demands SET due_date = :due WHERE id = :id"),
            {"due": printed, "id": d.id},
        )
        bind.execute(
            sa.text(
                "UPDATE ledger_schedule_items i SET due_date = :due FROM ledgers l "
                "WHERE i.ledger_id = l.id AND l.case_id = :case AND i.seq = ANY(:seqs)"
            ),
            {"due": printed, "case": d.case_id, "seqs": seqs},
        )
        changed += 1
    return changed


def downgrade() -> None:
    pass  # the earlier dates aren't kept
