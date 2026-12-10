"""Customer change requests: applying contact changes on their effective date, and the history trail."""

from datetime import UTC, date, datetime

from sqlalchemy import select

from app.models.booking import Booking
from app.models.change_request import AUTO, ChangeRequest
from app.models.postsales import CustomerProfile, PostSalesCase

# where each automatic change lands: the customer's profile, and the booking's copy of the contact details
PROFILE_FIELD = {
    "mobile": "mobile",
    "email": "email",
    "correspondence_address": "correspondence_address",
}
BOOKING_FIELD = {"mobile": "customer_mobile", "email": "customer_email"}


def event(cr: ChangeRequest, action: str, by: str, note: str | None = None) -> None:
    cr.history = [
        *cr.history,
        {"at": datetime.now(UTC).isoformat(), "by": by, "action": action, "note": note},
    ]


async def current_value(db, case_id: int, kind: str) -> str | None:
    if kind not in PROFILE_FIELD:
        return None
    p = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == case_id))
    return getattr(p, PROFILE_FIELD[kind]) if p else None


async def apply_auto(db, cr: ChangeRequest, by: str, by_id: int | None) -> None:
    """Writes an approved contact change to the customer's record. The previous value stays on the request."""
    assert cr.kind in AUTO
    p = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == cr.case_id))
    if p is None:
        p = CustomerProfile(case_id=cr.case_id)
        db.add(p)
    cr.old_value = getattr(p, PROFILE_FIELD[cr.kind])
    setattr(p, PROFILE_FIELD[cr.kind], cr.new_value)
    if cr.kind in BOOKING_FIELD:
        case = await db.get(PostSalesCase, cr.case_id)
        booking = await db.get(Booking, case.booking_id)
        setattr(booking, BOOKING_FIELD[cr.kind], cr.new_value)
    cr.status, cr.applied_at, cr.applied_by_id = "applied", datetime.now(UTC), by_id
    cr.applied_note = "Customer record updated"
    event(cr, "applied", by, f"Changed from {cr.old_value or '—'} to {cr.new_value}")


async def apply_due(db, today: date) -> int:
    """Daily: approved contact changes whose effective date has arrived."""
    due = list(
        await db.scalars(
            select(ChangeRequest).where(
                ChangeRequest.status == "approved",
                ChangeRequest.kind.in_(AUTO),
                ChangeRequest.effective_date <= today,
            )
        )
    )
    for cr in due:
        await apply_auto(db, cr, "CRM (effective date reached)", None)
    return len(due)
