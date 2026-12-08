"""The two customer emails from the company's formats (Mail_formats.docx):

- Welcome & confirmation of booking details: queued as soon as a flat is booked, filled from the booking, the unit,
  its cost sheet and the project's welcome-email settings, and signed by the project's CRM manager.
- Introduction from the customer's CRM: queued right after the welcome email, signed by the same CRM manager; and
  again whenever a different CRM (post-sales executive or CRM manager) is assigned to the customer, signed by them.

Both go through comms.emit, so they are only sent once their templates are approved under Communications."""

import logging
from datetime import timedelta

from sqlalchemy import select

from app.models.inventory import Building, Floor, Unit
from app.models.postsales import PostSalesCase
from app.models.user import Role, User
from app.services import comms
from app.services.possession import today

log = logging.getLogger(__name__)
AGREED = "As per the Agreement for Sale"
DESIGNATION = "Customer Relationship Manager"


def rs(n: int | float | None) -> str:
    return f"₹ {comms.money(round(n or 0))}"


def day() -> str:
    return today().strftime("%d %b %Y")


def crm_fields(u: User | None) -> dict:
    return {
        "crm_name": u.full_name if u else "Customer Relations Team",
        "crm_designation": DESIGNATION,
        "crm_mobile": u.mobile if u and u.mobile else "—",
        "crm_email": u.email if u else "",
    }


async def welcome_signer(db, project) -> User | None:
    sid = (project.cost_sheet or {}).get("welcome_signer_id")
    u = await db.get(User, sid) if sid else None
    if u is not None and u.is_active and u.role == Role.crm_manager:
        return u
    return await db.scalar(
        select(User)
        .where(User.is_active.is_(True), User.role == Role.crm_manager)
        .order_by(User.id)
        .limit(1)
    )


async def welcome_context(db, case: PostSalesCase) -> dict:
    from app.api.cost_sheets import build

    b = case.booking
    unit = await db.get(Unit, b.unit_id)
    building = await db.get(Building, unit.building_id) if unit.building_id else None
    floor = await db.get(Floor, unit.floor_id) if unit.floor_id else None
    sheet = await build(db, unit)
    t = b.project.cost_sheet or {}
    extra = [
        (f"Stamp duty {rs(sheet.stamp_duty)}", sheet.stamp_duty),
        (f"Registration {rs(sheet.registration)}", sheet.registration),
        (f"Legal charges {rs(sheet.legal_charges)}", sheet.legal_charges),
        (f"Furnishing {rs(sheet.furnishing)}", sheet.furnishing),
        (f"{sheet.other_charges_label} {rs(sheet.other_charges)}", sheet.other_charges),
    ]
    parking_no = sheet.parking_no
    return {
        "date": day(),
        "tower": building.name if building else "—",
        "floor": ("Ground" if floor.number == 0 else str(floor.number)) if floor else "—",
        "configuration": unit.unit_type.value.replace("bhk", " BHK")
        .upper()
        .replace("STUDIO", "Studio"),
        "carpet_area": f"{float(unit.carpet_sqft):g} sq ft" if unit.carpet_sqft else "—",
        "parking": parking_no or "Not allotted",
        "channel_partner": b.channel_partner or "Direct booking",
        "basic_price": rs(sheet.base_cost or sheet.cost),
        "other_charges": f"Car parking {rs(sheet.parking_charges)}"
        if sheet.parking_charges
        else "Nil",
        "gst": rs(sheet.gst),
        "agreement_value": rs(sheet.cost),
        "additional_charges": "; ".join(x for x, n in extra if n) or "Nil",
        "booking_amount": rs(b.booking_amount),
        "balance": rs(max(0, sheet.grand_total - b.booking_amount)),
        "payment_plan": ", ".join(f"{s.name} {s.pct:g}%" for s in sheet.stages),
        "possession_timeline": t.get("possession_timeline") or AGREED,
        "specifications": t.get("specifications") or AGREED,
        "parking_allocation": f"Parking {parking_no} allotted"
        if parking_no
        else "No parking allotted",
        "maintenance": t.get("maintenance_terms") or AGREED,
        "commitments": b.commitments or "None",
        "other_terms": t.get("other_terms") or AGREED,
        **crm_fields(await welcome_signer(db, b.project)),
    }


async def send_welcome(db, case: PostSalesCase) -> None:
    """Queue the welcome email for a new booking. Never stops the booking: a problem is logged and skipped."""
    try:
        ctx = await welcome_context(db, case)
    except Exception:  # noqa: BLE001
        log.exception("Welcome email for case %s could not be prepared", case.id)
        return
    ctx.pop("crm_email", None)
    sent = [
        m
        for m in await comms.emit(db, "booking_welcome", case, ctx, case.id)
        if m.status != "skipped"
    ]
    if not sent:
        return
    # Right after the welcome: the introduction, from the CRM manager who signed it
    signer = await welcome_signer(db, case.booking.project)
    if signer is None:
        return
    after = max(m.send_after for m in sent) + timedelta(minutes=2)
    for m in await send_introduction(db, case, signer):
        m.send_after = max(m.send_after, after)


async def send_introduction(db, case: PostSalesCase, crm: User) -> list:
    """Queue the CRM's introduction; once per CRM per customer."""
    return await comms.emit(
        db,
        "crm_introduction",
        case,
        {"date": day(), **crm_fields(crm)},
        f"{case.id}:{crm.id}",
    )
