"""Follow-up mails sent to a customer about an issued demand."""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, Integer, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class DemandFollowUp(Base):
    __tablename__ = "demand_followups"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    demand_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("demands.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sent_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    days_passed: Mapped[int] = mapped_column(Integer, nullable=False)  # since the demand was issued
    days_left: Mapped[int] = mapped_column(
        Integer, nullable=False
    )  # until the due date (negative once overdue)
    message_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("comm_messages.id", ondelete="SET NULL")
    )
