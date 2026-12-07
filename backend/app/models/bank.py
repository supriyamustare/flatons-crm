"""Bank statements imported for reconciliation (Stage 6).

Each project's collection-account statement is uploaded (CSV or Excel). Credit lines become bank transactions; the
same transaction is never stored twice (a fingerprint per project). Each is matched to a receipt, or ignored with a
reason. Matching links bank proof to a receipt; confirming the receipt stays with a finance approver."""

import enum
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.payment import _enum


class BankTxnStatus(enum.StrEnum):
    unmatched = "unmatched"
    matched = "matched"  # linked to a receipt
    ignored = "ignored"  # not a customer payment (with a reason)


class BankStatement(Base):
    __tablename__ = "bank_statements"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_name: Mapped[str] = mapped_column(String(200), nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    period_from: Mapped[date | None] = mapped_column(Date)
    period_to: Mapped[date | None] = mapped_column(Date)
    rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # transaction lines read
    imported: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # new credits stored
    duplicates: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )  # already imported before
    debits: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )  # payments out: not stored
    auto_matched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    uploaded_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class BankTransaction(Base):
    __tablename__ = "bank_transactions"
    __table_args__ = (
        UniqueConstraint("project_id", "fingerprint", name="uq_bank_txn_fingerprint"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    project_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    statement_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("bank_statements.id", ondelete="CASCADE"), nullable=False, index=True
    )
    txn_date: Mapped[date] = mapped_column(Date, nullable=False)
    value_date: Mapped[date | None] = mapped_column(Date)
    narration: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    reference: Mapped[str | None] = mapped_column(String(100))  # UTR / cheque number
    amount_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)  # credit, in paise
    balance_paise: Mapped[int | None] = mapped_column(BigInteger)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[BankTxnStatus] = mapped_column(
        _enum(BankTxnStatus, "bank_txn_status"),
        nullable=False,
        default=BankTxnStatus.unmatched,
        index=True,
    )
    receipt_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("receipts.id", ondelete="SET NULL"), unique=True
    )
    suggested_receipt_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("receipts.id", ondelete="SET NULL")
    )
    suggested_case_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("postsales_cases.id", ondelete="SET NULL")
    )
    suggestion: Mapped[str | None] = mapped_column(String(200))  # why it was suggested
    matched_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    match_method: Mapped[str | None] = mapped_column(
        String(20)
    )  # auto (reference + amount) / manual / created
    ignored_reason: Mapped[str | None] = mapped_column(String(300))
    ignored_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    ignored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
