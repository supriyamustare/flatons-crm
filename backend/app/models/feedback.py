"""Customer feedback after meaningful events (spec 3D), and the review that negative feedback opens.

A request is created when an agreement is registered, a complaint (ticket or defect) is closed, an inspection is
recorded or possession is handed over. The customer answers on the portal (or staff record an answer taken by
phone). A rating of 1–2, or an issue the customer says is still unresolved, opens a review: an owner, a due date,
a task in the owner's follow-ups, a corrective action with its own owner, and a closure note."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

EVENTS: dict[str, str] = {
    "agreement_registered": "Agreement registration",
    "complaint_closed": "Complaint closure",
    "defect_closed": "Defect repair",
    "inspection": "Unit inspection",
    "possession": "Possession handover",
    "other": "Other",
}
DEPARTMENTS: dict[str, str] = {
    "crm": "CRM",
    "finance": "Finance",
    "legal": "Legal",
    "projects": "Projects / site",
    "after_sales": "After-sales",
}
NEGATIVE_AT = 2  # a rating of this or lower opens a review


class CustomerFeedback(Base):
    __tablename__ = "customer_feedback"
    __table_args__ = (
        UniqueConstraint("case_id", "event", "ref", name="uq_customer_feedback_event_ref"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    case_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("postsales_cases.id", ondelete="CASCADE"), index=True, nullable=False
    )
    event: Mapped[str] = mapped_column(String(30), nullable=False)
    ref: Mapped[str] = mapped_column(
        String(40), nullable=False
    )  # e.g. TKT-00012, or the agreement/file id
    about: Mapped[str] = mapped_column(String(300), nullable=False)  # shown to the customer
    department: Mapped[str] = mapped_column(String(20), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    requested_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id")
    )  # None: automatic
    # the answer
    rating: Mapped[int | None] = mapped_column(Integer)  # 1–5
    comments: Mapped[str | None] = mapped_column(Text)
    unresolved: Mapped[bool | None] = mapped_column(Boolean)
    unresolved_detail: Mapped[str | None] = mapped_column(Text)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response_channel: Mapped[str | None] = mapped_column(
        String(20)
    )  # portal | phone | visit | email | ticket
    recorded_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    repeat_complaints: Mapped[int | None] = mapped_column(
        Integer
    )  # other complaints on the case in the past 180 days
    # the review negative feedback opens
    review_status: Mapped[str | None] = mapped_column(
        String(20), index=True
    )  # open | action | closed
    review_owner_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    review_due: Mapped[date | None] = mapped_column(Date)
    review_task_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("follow_up_tasks.id", ondelete="SET NULL")
    )
    corrective_action: Mapped[str | None] = mapped_column(Text)
    action_owner_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    action_due: Mapped[date | None] = mapped_column(Date)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    closure_note: Mapped[str | None] = mapped_column(Text)
    history: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)

    @property
    def number(self) -> str:
        return f"FB-{self.id:05d}"

    @property
    def negative(self) -> bool:
        return self.responded_at is not None and (
            (self.rating is not None and self.rating <= NEGATIVE_AT) or bool(self.unresolved)
        )
