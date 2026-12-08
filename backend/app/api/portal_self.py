"""Customer portal, part 2: My Requests, My Loan, Possession, Warranties & Defects, and document bundles.

Every route goes through portal.my_case: a case that isn't the signed-in customer's is 'not found'. Customers see
only customer-facing information: public ticket messages (never internal notes), no loan account numbers or UTRs,
no staff-only possession checks."""

import io
import zipfile
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from app.api.portal import Account, MyCase, _visible, now
from app.core.deps import DbSession
from app.models.aftersales import Defect, WarrantyItem
from app.models.appointment import Appointment, AppointmentKind, AppointmentStatus
from app.models.case_document import CaseDocument
from app.models.loan import DisbursementStatus, Loan
from app.models.possession import Inspection, PossessionFile, Snag
from app.models.project import Project
from app.models.ticket import Priority, Team, Ticket, TicketCategory, TicketEvent, TicketStatus
from app.models.user import Role, User
from app.schemas.common import PlainText
from app.services import receipts as files
from app.services import tickets as ticket_svc
from app.services.audit import log_audit
from app.services.notifications import notify
from app.services.possession import today as ist_today

router = APIRouter(prefix="/portal/cases/{case_id}", tags=["customer portal"])

# What a customer can raise from the portal (profile corrections go through My Profile)
CUSTOMER_CATEGORIES = [c for c in TicketCategory if c != TicketCategory.kyc]
TICKET_STATUS = {
    TicketStatus.raised: "Received",
    TicketStatus.assigned: "Received",
    TicketStatus.acknowledged: "Being worked on",
    TicketStatus.in_progress: "Being worked on",
    TicketStatus.waiting_internal: "Being worked on",
    TicketStatus.waiting_external: "Waiting for a third party",
    TicketStatus.waiting_customer: "Waiting for your reply",
    TicketStatus.resolution_proposed: "Resolved: please confirm",
    TicketStatus.closed: "Closed",
}
DEFECT_STATUS = {
    "raised": "Received",
    "acknowledged": "Acknowledged",
    "inspection_scheduled": "Inspection scheduled",
    "diagnosed": "Inspected",
    "awaiting_customer_approval": "Waiting for your approval",
    "responsibility_assigned": "Repair being arranged",
    "in_rectification": "Being repaired",
    "quality_check": "Repair being checked",
    "customer_update": "Repair done",
    "closed": "Closed",
    "reopened": "Reopened",
}
SNAG_STATUS = {
    "open": "Open",
    "in_progress": "Being fixed",
    "fixed": "Fixed, being checked",
    "closed": "Closed",
}
DEFECT_CATEGORIES = (
    "civil",
    "structural",
    "waterproofing",
    "electrical",
    "plumbing",
    "finishing",
    "fittings",
    "equipment",
    "other",
)


def human(s: str | None) -> str:
    return (s or "").replace("_", " ").capitalize()


def tcode(t: Ticket) -> str:
    return f"TKT-{t.id:05d}"


def _clean(*texts: str | None) -> None:
    for v in texts:
        if v and ("<" in v or ">" in v):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Text can't contain < or >")


async def _tell_team(db, case, title: str, body: str, link: str, roles: tuple[Role, ...]) -> None:
    ids = [case.owner_id] if case.owner_id else []
    ids += list(
        await db.scalars(select(User.id).where(User.is_active.is_(True), User.role.in_(roles)))
    )
    for uid in dict.fromkeys(ids):
        notify(db, user_id=uid, type="portal_request", title=title, body=body, link=link)


# ------------------------------------------------------------------ My Requests
class RequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: TicketCategory
    title: Annotated[PlainText, StringConstraints(min_length=3, max_length=200)]
    description: Annotated[PlainText, StringConstraints(min_length=5, max_length=3000)]


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Annotated[PlainText, StringConstraints(min_length=2, max_length=2000)]


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: bool
    rating: Annotated[int, Field(ge=1, le=5)] | None = None
    comment: Annotated[PlainText, StringConstraints(max_length=1000)] | None = None


def _ticket_out(t: Ticket) -> dict:
    return {
        "id": t.id,
        "number": tcode(t),
        "category": ticket_svc.LABELS.get(t.category, human(t.category.value)),
        "title": t.title,
        "status": TICKET_STATUS.get(t.status, human(t.status.value)),
        "open": t.status != TicketStatus.closed,
        "raised_at": t.created_at,
        "promised_by": t.resolution_due_at if t.status != TicketStatus.closed else None,
        "escalated": t.escalation_level > 0,
        "resolution": t.resolution
        if t.status in (TicketStatus.resolution_proposed, TicketStatus.closed)
        else None,
        "can_confirm": t.status == TicketStatus.resolution_proposed,
        "can_reply": t.status != TicketStatus.closed,
        "timeline": [
            {
                "at": e.at,
                "what": {
                    "raised": "Request received",
                    "message_out": "Message from us",
                    "message_in": "Your message",
                    "resolution": "Resolution proposed",
                    "customer_message": "Your message",
                    "proposed": "Resolution proposed",
                    "confirmed": "You confirmed the resolution",
                    "not_confirmed": "You said it isn't resolved",
                    "closed": "Closed",
                    "reopened": "Reopened",
                }.get(e.kind, human(e.kind)),
                "text": e.text_,
            }
            for e in t.events
            if not e.internal
        ],
    }


async def _my_ticket(db, case, tid: int) -> Ticket:
    t = await db.get(Ticket, tid)
    if t is None or t.case_id != case.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return t


@router.get("/requests")
async def my_requests(case: MyCase, db: DbSession) -> dict:
    rows = list(
        await db.scalars(select(Ticket).where(Ticket.case_id == case.id).order_by(Ticket.id.desc()))
    )
    return {
        "items": [_ticket_out(t) for t in rows],
        "categories": [
            {"value": c.value, "label": ticket_svc.LABELS[c]} for c in CUSTOMER_CATEGORIES
        ],
    }


@router.post("/requests", status_code=status.HTTP_201_CREATED)
async def raise_request(
    body: RequestIn, case: MyCase, acct: Account, request: Request, db: DbSession
) -> dict:
    if body.category == TicketCategory.kyc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "To correct your details, use My Profile"
        )
    _clean(body.title, body.description)
    open_count = len(
        [
            t
            for t in await db.scalars(
                select(Ticket).where(
                    Ticket.case_id == case.id, Ticket.status != TicketStatus.closed
                )
            )
        ]
    )
    if open_count >= 20:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "You have many open requests; we'll get back to you on those first",
        )
    cfg = await ticket_svc.get_settings(db)
    t = Ticket(
        case_id=case.id,
        category=body.category,
        title=body.title.strip(),
        description=body.description.strip(),
        channel="portal",
        priority=Priority.normal,
        team=Team(cfg["categories"][body.category.value]["team"]),
        events=[],
    )
    ticket_svc.set_targets(t, ticket_svc.now(), cfg)
    db.add(t)
    await db.flush()
    t.events.append(
        TicketEvent(
            kind="raised",
            internal=False,
            text_=t.description,
            data={"channel": "portal", "by_customer": acct[0].email},
        )
    )
    log_audit(
        db,
        action="portal.request_raised",
        entity_type="ticket",
        entity_id=t.id,
        details={"email": acct[0].email, "category": body.category.value},
        request=request,
    )
    who = case.booking.customer_name or case.booking.lead.name
    await _tell_team(
        db,
        case,
        f"Portal request: {who}",
        f"{tcode(t)} {ticket_svc.LABELS[body.category]}: {t.title}",
        f"/service/{t.id}",
        (Role.crm_manager,),
    )
    await db.commit()
    return {
        "request": _ticket_out(t),
        "message": f"Thank you. Your request {tcode(t)} has been received.",
    }


@router.post("/requests/{tid}/messages")
async def reply(
    tid: int, body: MessageIn, case: MyCase, acct: Account, request: Request, db: DbSession
) -> dict:
    t = await _my_ticket(db, case, tid)
    if t.status == TicketStatus.closed:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "This request is closed; raise a new one if you still need help",
        )
    _clean(body.text)
    t.events.append(
        TicketEvent(
            kind="customer_message",
            internal=False,
            text_=body.text,
            data={"by_customer": acct[0].email},
        )
    )
    if t.status == TicketStatus.waiting_customer:  # their reply restarts the clock
        old = t.status
        ticket_svc.pause_or_resume(t, TicketStatus.in_progress, ticket_svc.now())
        t.status = TicketStatus.in_progress
        t.events.append(
            TicketEvent(
                kind="status",
                internal=True,
                data={"from": old.value, "to": t.status.value, "by_customer": True},
            )
        )
    log_audit(
        db,
        action="portal.request_message",
        entity_type="ticket",
        entity_id=t.id,
        details={"email": acct[0].email},
        request=request,
    )
    if t.owner_id:
        notify(
            db,
            user_id=t.owner_id,
            type="portal_request",
            title=f"Customer replied on {tcode(t)}",
            body=body.text[:150],
            link=f"/service/{t.id}",
        )
    await db.commit()
    return _ticket_out(t)


@router.post("/requests/{tid}/confirmation")
async def confirm(
    tid: int, body: ConfirmIn, case: MyCase, acct: Account, request: Request, db: DbSession
) -> dict:
    t = await _my_ticket(db, case, tid)
    if t.status != TicketStatus.resolution_proposed:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "There's no resolution to confirm yet"
        )
    if body.confirmed:
        t.customer_confirmed, t.confirmed_at, t.csat, t.csat_comment = (
            True,
            ticket_svc.now(),
            body.rating,
            body.comment,
        )
        t.events.append(
            TicketEvent(
                kind="confirmed",
                internal=False,
                text_=body.comment,
                data={"csat": body.rating, "by_customer": acct[0].email},
            )
        )
    else:
        if not (body.comment or "").strip():
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Tell us what still isn't right"
            )
        t.customer_confirmed, t.resolved_at = False, None
        t.events.append(
            TicketEvent(
                kind="not_confirmed",
                internal=False,
                text_=body.comment,
                data={"by_customer": acct[0].email},
            )
        )
        ticket_svc.pause_or_resume(t, TicketStatus.in_progress, ticket_svc.now())
        t.status = TicketStatus.in_progress
    log_audit(
        db,
        action="portal.request_confirmation",
        entity_type="ticket",
        entity_id=t.id,
        details={"email": acct[0].email, "confirmed": body.confirmed},
        request=request,
    )
    if t.owner_id:
        notify(
            db,
            user_id=t.owner_id,
            type="portal_request",
            title=f"{tcode(t)} {'confirmed' if body.confirmed else 'not resolved'} by the customer",
            body=body.comment or None,
            link=f"/service/{t.id}",
        )
    await db.commit()
    return _ticket_out(t)


# ------------------------------------------------------------------ documents
@router.get("/documents-bundle")
async def bundle(
    case: MyCase,
    acct: Account,
    request: Request,
    db: DbSession,
    ids: Annotated[str, Query(max_length=400)],
) -> Response:
    """A zip of the chosen documents. Each one is checked like a single download: own case, released, customer-visible."""
    try:
        wanted = list(dict.fromkeys(int(x) for x in ids.split(",") if x.strip()))
    except ValueError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose documents to download"
        ) from None
    if not 1 <= len(wanted) <= 30:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose between 1 and 30 documents"
        )
    docs = []
    for did in wanted:
        d = await db.get(CaseDocument, did)
        if d is None or d.case_id != case.id or not _visible(d):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        path = files.receipt_file(d.file_path, "case_docs")
        if not path.exists():
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"{d.title} isn't available right now")
        docs.append((d, path))
    buf, names = io.BytesIO(), set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d, path in docs:
            name, n = d.file_name, 1
            while name in names:
                stem, dot, ext = d.file_name.rpartition(".")
                name = f"{stem or ext} ({n}){dot}{ext if stem else ''}"
                n += 1
            names.add(name)
            z.write(path, name)
    log_audit(
        db,
        action="portal.documents_bundle",
        entity_type="postsales_case",
        entity_id=case.id,
        details={"email": acct[0].email, "documents": wanted},
        request=request,
    )
    await db.commit()
    return Response(
        buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="Documents PSC-{case.id:05d}.zip"',
            "Cache-Control": "no-store",
        },
    )


# ------------------------------------------------------------------ My Loan
@router.get("/loan")
async def my_loan(case: MyCase, db: DbSession) -> dict:
    loan = await db.scalar(
        select(Loan)
        .where(Loan.case_id == case.id)
        .order_by(Loan.closed_at.is_not(None), Loan.id.desc())
    )
    if loan is None:
        return {"has_loan": False}
    ds = sorted(loan.disbursements, key=lambda x: (x.request_date, x.id))
    received = sum(d.actual_amount or 0 for d in ds if d.status == DisbursementStatus.received)
    sanctioned = loan.sanctioned_amount or 0
    return {
        "has_loan": True,
        "lender": loan.lender,
        "closed": loan.closed_at is not None,
        "applied_amount": loan.applied_amount,
        "sanctioned_amount": loan.sanctioned_amount,
        "sanction_date": loan.sanction_date,
        "sanction_valid_until": loan.sanction_valid_until,
        "technical_check": human(loan.technical_status.value),
        "legal_check": human(loan.legal_status.value),
        "bank_contact": loan.rm_name,
        "disbursed": received,
        "not_yet_disbursed": max(0, sanctioned - received),
        "disbursements": [
            {
                "for": d.for_stage,
                "requested_on": d.request_date,
                "amount": d.actual_amount
                if d.status == DisbursementStatus.received
                else d.expected_amount,
                "expected_on": d.expected_date,
                "received_on": d.actual_date,
                "status": {
                    "requested": "Requested from the bank",
                    "awaited": "Expected from the bank",
                    "received": "Received",
                    "cancelled": "Cancelled",
                }[d.status.value],
            }
            for d in ds
        ],
        "documents_needed": [
            {
                "name": r.name,
                "requested_on": r.requested_on,
                "submitted": r.submitted_on is not None,
            }
            for r in sorted(loan.doc_requests, key=lambda r: r.requested_on)
        ],
        "note": "For your loan account details, contact your bank. Disbursements show here once your bank releases them to us.",
    }


# ------------------------------------------------------------------ Possession
def _appt(a: Appointment) -> dict:
    return {
        "what": {
            "inspection": "Unit inspection",
            "possession": "Possession handover",
            "defect_inspection": "Defect inspection",
        }.get(a.kind.value, human(a.kind.value)),
        "when": a.starts_at,
        "where": a.location,
        "status": {
            "scheduled": "Scheduled",
            "attended": "Done",
            "no_show": "Missed",
            "cancelled": "Cancelled",
            "rescheduled": "Rescheduled",
        }[a.status.value],
        "bring": a.required_docs,
        "upcoming": a.status == AppointmentStatus.scheduled and a.starts_at > now(),
    }


@router.get("/possession")
async def my_possession(case: MyCase, db: DbSession) -> dict:
    from app.services import possession as pos

    project = await db.get(Project, case.booking.project_id)
    f = await db.scalar(select(PossessionFile).where(PossessionFile.case_id == case.id))
    rules = pos.project_rules(project)
    g = await pos.gate(db, case, f, project, rules) if f else None
    st = await pos.possession_status(db, case, f, g)
    dates = await pos.key_dates(db, case, f, project)
    snags = (
        list(await db.scalars(select(Snag).where(Snag.file_id == f.id).order_by(Snag.id)))
        if f
        else []
    )
    inspections = (
        list(
            await db.scalars(
                select(Inspection).where(Inspection.file_id == f.id).order_by(Inspection.id)
            )
        )
        if f
        else []
    )
    appts = list(
        await db.scalars(
            select(Appointment)
            .where(
                Appointment.case_id == case.id,
                Appointment.kind.in_(
                    [
                        AppointmentKind.inspection,
                        AppointmentKind.possession,
                        AppointmentKind.defect_inspection,
                    ]
                ),
                Appointment.status != AppointmentStatus.rescheduled,
            )
            .order_by(Appointment.starts_at)
        )
    )
    you = []  # what the customer still has to do
    if any(p["key"] == "financial_clearance_pending" for p in st["pending"]):
        you.append("Clear the remaining dues shown under My Payments")
    if any(p["key"] == "inspection_pending" for p in st["pending"]) and not any(
        a["upcoming"] for a in map(_appt, appts)
    ):
        you.append("Book your unit inspection (request a slot below)")
    if any(s.status == "closed" and not s.customer_response for s in snags):
        you.append("Check the fixed snags and tell us if you accept them")
    return {
        "started": f is not None,
        "status": st["label"],
        "pending": [p["label"] for p in st["pending"]],
        "for_you": you,
        "dates": dates,
        "appointments": [_appt(a) for a in appts],
        "inspections": [
            {"on": i.conducted_on, "report_shared_on": i.report_shared_on}
            for i in inspections
            if i.conducted_on
        ],
        "snags": [
            {
                "id": s.id,
                "description": s.description,
                "location": s.location,
                "status": SNAG_STATUS.get(s.status, human(s.status)),
                "due_on": s.due_on if s.status != "closed" else None,
                "your_response": s.customer_response,
                "can_respond": s.status == "closed" and not s.customer_response,
            }
            for s in snags
        ],
        "handover_completed": f.handover_completed_at if f else None,
    }


class SnagResponseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    response: Literal["accepted", "disputed"]
    note: Annotated[PlainText, StringConstraints(max_length=1000)] | None = None


@router.post("/possession/snags/{sid}/response")
async def snag_response(
    sid: int, body: SnagResponseIn, case: MyCase, acct: Account, request: Request, db: DbSession
) -> dict:
    s = await db.get(Snag, sid)
    f = await db.get(PossessionFile, s.file_id) if s else None
    if s is None or f is None or f.case_id != case.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if s.status != "closed" or s.customer_response:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "This snag isn't waiting for your response"
        )
    if body.response == "disputed" and not (body.note or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Tell us what still isn't right")
    _clean(body.note)
    s.customer_response, s.customer_note = body.response, body.note
    log_audit(
        db,
        action="portal.snag_response",
        entity_type="snag",
        entity_id=s.id,
        details={"email": acct[0].email, "response": body.response},
        request=request,
    )
    if body.response == "disputed":
        await _tell_team(
            db,
            case,
            f"Snag disputed: {case.booking.customer_name or case.booking.lead.name}",
            f"{s.description[:100]}: {body.note}",
            f"/post-sales/{case.id}?tab=possession",
            (Role.after_sales,),
        )
    await db.commit()
    return await my_possession(case, db)


# ------------------------------------------------------------------ Warranties & Defects
class DefectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Literal[
        "civil",
        "structural",
        "waterproofing",
        "electrical",
        "plumbing",
        "finishing",
        "fittings",
        "equipment",
        "other",
    ]
    description: Annotated[PlainText, StringConstraints(min_length=5, max_length=2000)]
    location: Annotated[PlainText, StringConstraints(max_length=120)] | None = None
    warranty_item_id: int | None = None


def _defect_out(d: Defect) -> dict:
    return {
        "number": f"DEF-{d.id:05d}",
        "reported_on": d.complaint_date,
        "category": human(d.category),
        "description": d.description,
        "location": d.location,
        "status": DEFECT_STATUS.get(d.status, human(d.status)),
        "target_date": d.target_date if d.status != "closed" else None,
        "in_warranty": None if d.warranty_end is None else d.complaint_date <= d.warranty_end,
        "closed_at": d.closed_at,
    }


async def _warranty_view(db, case) -> dict:
    from app.api.aftersales import coverage, start_dates

    project = await db.get(Project, case.booking.project_id)
    starts = await start_dates(db, project, case)
    items = list(
        await db.scalars(
            select(WarrantyItem)
            .where(WarrantyItem.project_id == project.id, WarrantyItem.active.is_(True))
            .order_by(WarrantyItem.id)
        )
    )
    defects = list(
        await db.scalars(select(Defect).where(Defect.case_id == case.id).order_by(Defect.id.desc()))
    )
    return {
        "warranties": [
            {
                "id": w.id,
                "name": w.name,
                "category": human(w.category),
                "provider": w.provider,
                "period_months": w.period_months,
                **coverage(w, starts),
            }
            for w in items
        ],
        "possession_on": starts.get("possession"),
        "defects": [_defect_out(d) for d in defects],
        "categories": [{"value": c, "label": human(c)} for c in DEFECT_CATEGORIES],
    }


@router.get("/warranties")
async def my_warranties(case: MyCase, db: DbSession) -> dict:
    return await _warranty_view(db, case)


@router.post("/defects", status_code=status.HTTP_201_CREATED)
async def report_defect(
    body: DefectIn, case: MyCase, acct: Account, request: Request, db: DbSession
) -> dict:
    from app.api.aftersales import coverage, start_dates

    _clean(body.description, body.location)
    project = await db.get(Project, case.booking.project_id)
    w_start = w_end = None
    if body.warranty_item_id is not None:
        w = await db.get(WarrantyItem, body.warranty_item_id)
        if w is None or w.project_id != project.id or not w.active:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose one of the warranty items listed"
            )
        cov = coverage(w, await start_dates(db, project, case))
        w_start, w_end = cov["start"], cov["end"]
    d = Defect(
        project_id=project.id,
        case_id=case.id,
        complaint_date=ist_today(),
        channel="portal",
        category=body.category,
        description=body.description,
        location=body.location,
        warranty_item_id=body.warranty_item_id,
        warranty_start=w_start,
        warranty_end=w_end,
        steps={},
    )
    db.add(d)
    await db.flush()
    log_audit(
        db,
        action="portal.defect_reported",
        entity_type="defect",
        entity_id=d.id,
        details={"email": acct[0].email, "category": body.category},
        request=request,
    )
    await _tell_team(
        db,
        case,
        f"Defect reported on the portal: {case.booking.customer_name or case.booking.lead.name}",
        f"DEF-{d.id:05d} {body.category}: {body.description[:120]}",
        f"/post-sales/{case.id}?tab=aftersales",
        (Role.after_sales,),
    )
    await db.commit()
    return {
        **(await _warranty_view(db, case)),
        "message": f"Thank you. Your complaint DEF-{d.id:05d} has been received; our after-sales team will contact you.",
    }
