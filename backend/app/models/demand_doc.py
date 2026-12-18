"""A demand letter (Demand & Tax Invoice) as a Word document: filled from the company format, reviewed in the Word editor, sent to the
customer as a PDF. Every save is a new version; nothing is overwritten."""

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


class DemandDoc(Base):
    __tablename__ = "demand_docs"
    __table_args__ = (UniqueConstraint("demand_id", "version", name="uq_demand_doc_version"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    demand_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("demands.id", ondelete="CASCADE"), nullable=False, index=True
    )
    case_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("postsales_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(10), nullable=False)  # template / edited / interest
    # the date the figures are worked out on; an "interest" version: an issued letter updated with the
    # interest on delayed payment till that day
    as_of: Mapped[date | None] = mapped_column(Date)
    file_path: Mapped[str] = mapped_column(
        String(255), nullable=False
    )  # under FILE_STORAGE_PATH/demand_docs
    doc_key: Mapped[str] = mapped_column(
        String(40), nullable=False, unique=True
    )  # the Word editor's key
    created_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    pdf_path: Mapped[str | None] = mapped_column(String(255))  # what the customer receives
    pdf_error: Mapped[str | None] = mapped_column(String(300))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_to: Mapped[str | None] = mapped_column(String(254))
    sent_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    message_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("comm_messages.id", ondelete="SET NULL")
    )
