"""Credit notes, debit notes and waivers (maker-checker)

Revision ID: 8c4d2e6f1a37
Revises: 5b0e3c7a9d21
Create Date: 2026-12-07 17:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "8c4d2e6f1a37"
down_revision: str | Sequence[str] | None = "5b0e3c7a9d21"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND = ("credit_note", "debit_note", "waiver")
TARGET = ("stage", "charge", "interest")
STATUS = ("pending", "approved", "rejected", "cancelled")


def upgrade() -> None:
    op.create_table(
        "account_adjustments",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("case_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Enum(*KIND, name="adjustment_kind"), nullable=False),
        sa.Column("target", sa.Enum(*TARGET, name="adjustment_target"), nullable=False),
        sa.Column("stage_seq", sa.Integer(), nullable=True),
        sa.Column("stage_name", sa.String(length=120), nullable=True),
        sa.Column(
            "head",
            postgresql.ENUM(name="charge_head", create_type=False),
            nullable=True,
        ),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("gst", sa.BigInteger(), nullable=False),
        sa.Column("waive_pct", sa.Numeric(5, 2), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("status", sa.Enum(*STATUS, name="adjustment_status"), nullable=False),
        sa.Column("made_by_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "made_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("checked_by_id", sa.BigInteger(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("check_note", sa.String(length=300), nullable=True),
        sa.Column("ledger_version", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["postsales_cases.id"],
            name=op.f("fk_account_adjustments_case_id_postsales_cases"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["made_by_id"],
            ["users.id"],
            name=op.f("fk_account_adjustments_made_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["checked_by_id"],
            ["users.id"],
            name=op.f("fk_account_adjustments_checked_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account_adjustments")),
    )
    op.create_index(
        op.f("ix_account_adjustments_case_id"), "account_adjustments", ["case_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_account_adjustments_case_id"), table_name="account_adjustments")
    op.drop_table("account_adjustments")
    for name in ("adjustment_kind", "adjustment_target", "adjustment_status"):
        sa.Enum(name=name).drop(op.get_bind(), checkfirst=True)
