"""Customer change requests after booking (spec 3A): a reference number, supporting documents, verification,
approval by someone else, an effective date and full history.

Contact details (mobile, email, address for letters) are applied to the customer's record automatically on the
effective date. Everything else (co-applicants, ownership or name, nominee, representative, unit or parking,
payment plan, document corrections) is never applied by the CRM: the team carries it out through the legal and
contractual process and records what was done. A change of name or ownership never alters the executed agreement."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Identity, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

KINDS: dict[str, str] = {
    "mobile": "Mobile number",
    "email": "Email address",
    "correspondence_address": "Address for letters",
    "co_applicant": "Co-applicant change",
    "ownership": "Ownership or purchaser-name change",
    "nominee": "Nominee update",
    "representative": "Authorised representative change",
    "unit_parking": "Unit or parking change",
    "payment_plan": "Payment plan or commercial terms",
    "document_correction": "Document correction",
    "other": "Other",
}
# applied to the customer's record by the CRM on the effective date
AUTO = ("mobile", "email", "correspondence_address")
# need the legal and contractual process (a supplementary agreement, deed or fresh registration)
LEGAL = ("co_applicant", "ownership", "unit_parking", "payment_plan")
STATUSES: dict[str, str] = {
    "submitted": "Submitted",
    "verified": "Verified",
    "approved": "Approved",
    "applied": "Completed",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
}
OPEN = ("submitted", "verified", "approved")


class ChangeRequest(Base):
    __tablename__ = "change_requests"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("postsales_cases.id", ondelete="CASCADE"), index=True, nullable=False
    )
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(
        String(20), nullable=False, default="staff"
    )  # staff | portal
    raised_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    raised_by_customer: Mapped[str | None] = mapped_column(String(254))  # portal login email
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="submitted", index=True)
    verified_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    effective_date: Mapped[date | None] = mapped_column(Date)
    applied_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_note: Mapped[str | None] = mapped_column(Text)
    # [{id, stored, name, mime, by, at}]
    documents: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    # [{at, by, action, note}]
    history: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    @property
    def number(self) -> str:
        return f"CR-{self.id:05d}"
