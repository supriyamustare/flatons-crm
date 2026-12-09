"""Keep the customer's contact details in step when the lead is edited.

A lead's name, mobile and email are copied into the booking and the post-sales customer profile when a flat is
booked. When the lead is changed later, those copies follow, as long as they still hold the lead's old value (or
are empty). A copy that post-sales has deliberately changed (e.g. the full legal name as on the PAN) is left
as it is; the change is listed so staff can see it."""

import re

from sqlalchemy import select

from app.models.booking import Booking
from app.models.lead import Lead
from app.models.postsales import CustomerProfile, PostSalesCase
from app.models.user import User
from app.services import postsales as cases

# lead field -> (booking field, profile field)
FIELDS = {
    "name": ("customer_name", "legal_name"),
    "mobile": ("customer_mobile", "mobile"),
    "email": ("customer_email", "email"),
}


def _same(field: str, a, b) -> bool:
    if a in (None, "") or b in (None, ""):
        return False
    if field == "mobile":
        return re.sub(r"\D", "", str(a))[-10:] == re.sub(r"\D", "", str(b))[-10:]
    return str(a).strip().lower() == str(b).strip().lower()


def _follows(field: str, current, old) -> bool:
    return current in (None, "") or _same(field, current, old)


async def sync_from_lead(db, lead: Lead, old: dict, actor: User | None) -> dict:
    """old = the lead's name/mobile/email before the edit (only the changed ones). Returns what was updated and what
    was left because post-sales had changed it."""
    updated: list[str] = []
    kept: list[str] = []
    if not old:
        return {"updated": updated, "kept": kept}
    for b in await db.scalars(select(Booking).where(Booking.lead_id == lead.id)):
        bcode = f"BKG-{b.id:05d}"
        for f, before in old.items():
            bf, _ = FIELDS[f]
            new = getattr(lead, f)
            if _follows(f, getattr(b, bf), before):
                if getattr(b, bf) != new:
                    setattr(b, bf, new)
                    updated.append(f"{bcode} {f}")
            else:
                kept.append(f"{bcode} {f}")
        case = await db.scalar(select(PostSalesCase).where(PostSalesCase.booking_id == b.id))
        profile = await db.get(CustomerProfile, case.id) if case else None
        if profile is None:
            continue
        ccode = cases.code(case)
        changed = {}
        for f, before in old.items():
            _, pf = FIELDS[f]
            new = getattr(lead, f)
            if _follows(f, getattr(profile, pf), before):
                if getattr(profile, pf) != new:
                    changed[pf] = {"from": getattr(profile, pf), "to": new}
                    setattr(profile, pf, new)
                    updated.append(f"{ccode} {f}")
            else:
                kept.append(f"{ccode} {f}")
        if changed:
            if "legal_name" in changed and profile.legal_name:
                b.customer_name = profile.legal_name[:150]  # the name shown everywhere for the case
            cases.event(
                db,
                case,
                "updated_from_lead",
                actor,
                {"fields": list(changed), "lead": lead.lead_code},
            )
    return {"updated": updated, "kept": kept}
