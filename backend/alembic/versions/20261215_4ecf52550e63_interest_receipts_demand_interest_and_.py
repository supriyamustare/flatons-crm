"""interest receipts, demand interest and revisions

Revision ID: 4ecf52550e63
Revises: 19b98c98da18
Create Date: 2026-12-15 12:12:07.215472

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4ecf52550e63"
down_revision: str | Sequence[str] | None = "19b98c98da18"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


CANCEL_EMAIL = (
    "Dear {customer},\n\nPlease note that demand letter {demand_no} dated {demand_date} for the {stage} stage of "
    "unit {unit} at {project} has been cancelled.\n\nReason: {reason}\n{replacement_note}\n\n"
    "If you have any questions, please contact your relationship executive.\n\nRef {case_code}.\n{company}"
)


def upgrade() -> None:
    # Interest on delayed payment as a receipt's "Paid from"
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE fund_source ADD VALUE IF NOT EXISTS 'interest'")
    op.add_column(
        "demands", sa.Column("interest_due", sa.BigInteger(), server_default="0", nullable=False)
    )
    op.add_column("demands", sa.Column("revised_for", sa.String(length=20), nullable=True))
    # a revision after a part payment waits beside the demand it replaces until it's issued
    op.drop_index("uq_demands_live_stage", table_name="demands")
    op.create_index(
        "uq_demands_live_stage",
        "demands",
        ["case_id", "stage_seq"],
        unique=True,
        postgresql_where=sa.text(
            "status <> 'cancelled' AND (revised_for IS NULL OR revised_for <> 'part_payment')"
        ),
    )
    # The demand cancellation email goes out automatically, so it starts approved (editable under Communications)
    t = sa.table(
        "comm_templates",
        *(
            sa.column(c)
            for c in (
                "event",
                "channel",
                "version",
                "language",
                "subject",
                "body",
                "mandatory",
                "delay_minutes",
                "status",
            )
        ),
    )
    op.bulk_insert(
        t,
        [
            {
                "event": "demand_cancelled",
                "channel": "email",
                "version": 1,
                "language": "English",
                "subject": "{project} unit {unit}: demand {demand_no} cancelled",
                "body": CANCEL_EMAIL,
                "mandatory": True,
                "delay_minutes": 0,
                "status": "approved",
            }
        ],
    )


def downgrade() -> None:
    op.execute("DELETE FROM comm_messages WHERE event = 'demand_cancelled'")
    op.execute("DELETE FROM comm_templates WHERE event = 'demand_cancelled'")
    op.execute(
        "UPDATE demands SET status = 'cancelled', cancel_reason = 'Withdrawn (downgrade)' "
        "WHERE revised_for = 'part_payment' AND status NOT IN ('cancelled', 'issued')"
    )
    op.drop_index("uq_demands_live_stage", table_name="demands")
    op.create_index(
        "uq_demands_live_stage",
        "demands",
        ["case_id", "stage_seq"],
        unique=True,
        postgresql_where=sa.text("status <> 'cancelled'"),
    )
    op.drop_column("demands", "revised_for")
    op.drop_column("demands", "interest_due")
    # Postgres can't drop an enum value: receipts recorded as interest are kept, as "own"
    op.execute("UPDATE receipts SET source = 'own' WHERE source = 'interest'")
