"""Credit notes, debit notes and waivers on a customer's account, each approved by a second person (maker-checker).

Once approved, a credit or debit note changes the approved ledger itself (a new ledger version), so every balance,
demand and statement follows: on a payment stage it moves the agreement value and its GST; on a statutory or other
charge it raises or lowers that charge. An interest waiver takes a percentage off the interest on one stage in
demand letters (interest isn't booked in the ledger)."""

import enum
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.ledger import ChargeHead


def _enum(cls: type[enum.Enum], name: str, create: bool = True) -> Enum:
    return Enum(cls, name=name, values_callable=lambda e: [m.value for m in e], create_type=create)


class AdjustmentKind(enum.StrEnum):
    credit_note = "credit_note"  # lowers what the customer owes
    debit_note = "debit_note"  # raises it
    waiver = "waiver"  # gives up a charge or interest


class AdjustmentTarget(enum.StrEnum):
    stage = "stage"  # a payment stage (the agreement value) and its GST
    charge = "charge"  # a statutory or other charge outside the payment plan
    interest = "interest"  # interest on late payment of a stage (waivers only)


class AdjustmentStatus(enum.StrEnum):
    pending = "pending"  # waiting for a finance approver
    approved = "approved"  # applied
    rejected = "rejected"
    cancelled = "cancelled"  # withdrawn by whoever proposed it


PREFIX = {
    AdjustmentKind.credit_note: "CN",
    AdjustmentKind.debit_note: "DN",
    AdjustmentKind.waiver: "WV",
}


class Adjustment(Base):
    __tablename__ = "account_adjustments"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("postsales_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[AdjustmentKind] = mapped_column(
        _enum(AdjustmentKind, "adjustment_kind"), nullable=False
    )
    target: Mapped[AdjustmentTarget] = mapped_column(
        _enum(AdjustmentTarget, "adjustment_target"), nullable=False
    )
    stage_seq: Mapped[int | None] = mapped_column(Integer)
    stage_name: Mapped[str | None] = mapped_column(String(120))
    head: Mapped[ChargeHead | None] = mapped_column(_enum(ChargeHead, "charge_head", create=False))
    amount: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)  # rupees, excl. GST
    gst: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0
    )  # GST that moves with it
    waive_pct: Mapped[float | None] = mapped_column(Numeric(5, 2))  # interest waivers
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[AdjustmentStatus] = mapped_column(
        _enum(AdjustmentStatus, "adjustment_status"),
        nullable=False,
        default=AdjustmentStatus.pending,
    )
    made_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    made_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    checked_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    check_note: Mapped[str | None] = mapped_column(String(300))
    ledger_version: Mapped[int | None] = mapped_column(Integer)  # the version it created

    @property
    def number(self) -> str:
        return f"{PREFIX[self.kind]}-{self.id:05d}"
