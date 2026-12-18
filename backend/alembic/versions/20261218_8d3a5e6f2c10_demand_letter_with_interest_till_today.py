"""demand letters updated with the interest on delayed payment till today

Revision ID: 8d3a5e6f2c10
Revises: 7c2e9d4a1b3f
Create Date: 2026-12-18 16:00:00

An issued demand's letter can be filled again as of today (a new version, source "interest") and
emailed to the customer with the event demand_interest_update.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "8d3a5e6f2c10"
down_revision: str | Sequence[str] | None = "7c2e9d4a1b3f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INTEREST_UPDATE_EMAIL = (
    "Dear {customer},\n\nThe payment against demand letter {demand_no} for the {stage} "
    "stage of unit {unit} at {project} is past its due date. Interest on delayed paym"
    "ent of Rs {interest} (including GST on the interest) is due as on {as_of}, as pe"
    "r the agreement.\n\nThe updated demand letter is attached. Please pay the outstand"
    "ing amount with the interest at the earliest.\n\nIf you have already paid, please "
    "ignore this message and share the payment details with your relationship executi"
    "ve.\n\nRef {case_code}.\n{company}"
)


def upgrade() -> None:
    op.add_column("demand_docs", sa.Column("as_of", sa.Date(), nullable=True))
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
                "event": "demand_interest_update",
                "channel": "email",
                "version": 1,
                "language": "English",
                "subject": (
                    "{project} unit {unit}: demand {demand_no} with interest on delayed payment"
                ),
                "body": INTEREST_UPDATE_EMAIL,
                "mandatory": True,
                "delay_minutes": 0,
                "status": "approved",
            }
        ],
    )


def downgrade() -> None:
    op.execute("DELETE FROM comm_messages WHERE event = 'demand_interest_update'")
    op.execute("DELETE FROM comm_templates WHERE event = 'demand_interest_update'")
    op.drop_column("demand_docs", "as_of")
