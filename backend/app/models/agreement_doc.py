"""The agreement as a Word document: filled from the project's template, edited in the Word editor, sent to the customer.
Every save is a new version; nothing is overwritten."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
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


class AgreementDoc(Base):
    __tablename__ = "agreement_docs"
    __table_args__ = (UniqueConstraint("case_id", "version", name="uq_agreement_doc_version"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("postsales_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(10), nullable=False)  # template / edited
    file_path: Mapped[str] = mapped_column(
        String(255), nullable=False
    )  # under FILE_STORAGE_PATH/agreement_docs
    doc_key: Mapped[str] = mapped_column(
        String(40), nullable=False, unique=True
    )  # the Word editor's key for this version
    created_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_to: Mapped[str | None] = mapped_column(String(254))
    sent_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )
    pdf_path: Mapped[str | None] = mapped_column(
        String(255)
    )  # the PDF of this version (what the customer receives)
    pdf_error: Mapped[str | None] = mapped_column(String(300))
    message_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("comm_messages.id", ondelete="SET NULL")
    )
