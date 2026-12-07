"""TDS credits (s.194-IA): "Paid from: TDS" on receipts and the Form 26QB / 16B details

Revision ID: 5b0e3c7a9d21
Revises: 1835d8c92539
Create Date: 2026-12-07 14:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "5b0e3c7a9d21"
down_revision: str | Sequence[str] | None = "1835d8c92539"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE fund_source ADD VALUE IF NOT EXISTS 'tds'")
    op.create_table(
        "tds_credits",
        sa.Column("receipt_id", sa.BigInteger(), nullable=False),
        sa.Column("case_id", sa.BigInteger(), nullable=False),
        sa.Column("ack_no", sa.String(length=30), nullable=False),
        sa.Column("buyer_pan", sa.String(length=10), nullable=False),
        sa.Column("financial_year", sa.String(length=7), nullable=False),
        sa.Column("form16b_no", sa.String(length=30), nullable=True),
        sa.Column("cert_path", sa.String(length=300), nullable=True),
        sa.Column("cert_name", sa.String(length=150), nullable=True),
        sa.Column("cert_by_id", sa.BigInteger(), nullable=True),
        sa.Column("cert_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["receipt_id"],
            ["receipts.id"],
            name=op.f("fk_tds_credits_receipt_id_receipts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["postsales_cases.id"],
            name=op.f("fk_tds_credits_case_id_postsales_cases"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["cert_by_id"],
            ["users.id"],
            name=op.f("fk_tds_credits_cert_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("receipt_id", name=op.f("pk_tds_credits")),
    )
    op.create_index(op.f("ix_tds_credits_case_id"), "tds_credits", ["case_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_tds_credits_case_id"), table_name="tds_credits")
    op.drop_table("tds_credits")
    # PostgreSQL can't drop an enum value; TDS credits become own funds
    op.execute("UPDATE receipts SET source = 'own' WHERE source = 'tds'")
