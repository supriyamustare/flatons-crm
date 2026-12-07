"""TDS on the purchase of the flat (Income-tax Act, section 194-IA).

When the agreement value is Rs 50 lakh or more, the buyer pays 99% to the developer and deposits 1% with the
government through Form 26QB, then downloads Form 16B (the TDS certificate) from TRACES and gives it to the
developer. That 1% is recorded as a receipt with "Paid from: TDS" (so it clears the stage like any payment) and
this record holds its tax details. A finance approver confirms it only once the Form 16B is on file."""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class TdsCredit(Base):
    __tablename__ = "tds_credits"

    receipt_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("receipts.id", ondelete="CASCADE"), primary_key=True
    )
    case_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("postsales_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ack_no: Mapped[str] = mapped_column(String(30), nullable=False)  # Form 26QB acknowledgement
    buyer_pan: Mapped[str] = mapped_column(String(10), nullable=False)  # the deductor
    financial_year: Mapped[str] = mapped_column(String(7), nullable=False)  # e.g. 2026-27
    form16b_no: Mapped[str | None] = mapped_column(String(30))  # certificate number on Form 16B
    cert_path: Mapped[str | None] = mapped_column(String(300))
    cert_name: Mapped[str | None] = mapped_column(String(150))
    cert_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    cert_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
