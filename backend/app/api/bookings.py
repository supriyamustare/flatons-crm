import csv
import io
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.core.deps import DbSession, require_role
from app.models.booking import Booking, BookingStatus
from app.models.user import POSTSALES_ROLES, Role, User
from app.schemas.booking import (
    BookingCancel,
    BookingCreate,
    BookingOut,
    BookingPage,
    BookingQuery,
    BookingTotals,
    BookingUpdate,
    CustomerDetails,
    HandoverDetails,
)
from app.schemas.user import UserBrief
from app.services import bookings as svc
from app.services import leads as lead_svc
from app.services.audit import log_audit

router = APIRouter(prefix="/bookings", tags=["bookings"])
# Post-sales staff read bookings too (no editing)
Viewer = Annotated[
    User,
    Depends(require_role(Role.admin, Role.manager, Role.executive, Role.docs, *POSTSALES_ROLES)),
]
Sales = Annotated[User, Depends(require_role(Role.admin, Role.manager, Role.executive))]
Manager = Annotated[User, Depends(require_role(Role.admin, Role.manager))]


def _http(exc: svc.BookingRuleError) -> HTTPException:
    code = (
        status.HTTP_409_CONFLICT
        if isinstance(exc, svc.BookingConflict)
        else status.HTTP_422_UNPROCESSABLE_CONTENT
    )
    return HTTPException(code, str(exc))


def _filtered(user: User, q: BookingQuery):
    stmt = svc.visible_bookings(user)
    if q.status:
        stmt = stmt.where(Booking.status == q.status)
    if q.project_id:
        stmt = stmt.where(Booking.project_id == q.project_id)
    if q.sales_exec_id and user.role != Role.executive:
        stmt = stmt.where(Booking.sales_exec_id == q.sales_exec_id)
    if q.date_from:
        stmt = stmt.where(Booking.booking_date >= q.date_from)
    if q.date_to:
        stmt = stmt.where(Booking.booking_date <= q.date_to)
    return stmt


async def _booking(db: DbSession, user: User, booking_id: int) -> Booking:
    b = await db.scalar(svc.visible_bookings(user).where(Booking.id == booking_id))
    if b is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Booking not found")
    return b


@router.get("", response_model=BookingPage)
async def list_bookings(
    q: Annotated[BookingQuery, Query()], user: Viewer, db: DbSession
) -> BookingPage:
    stmt = _filtered(user, q)
    count, agreed, paid, expected, received = await svc.totals(db, stmt)
    rows = await db.scalars(
        stmt.order_by(Booking.booking_date.desc(), Booking.id.desc())
        .offset((q.page - 1) * q.page_size)
        .limit(q.page_size)
    )
    return BookingPage(
        items=[await svc.to_out(db, b) for b in rows],
        total=count,
        page=q.page,
        page_size=q.page_size,
        totals=BookingTotals(
            count=count,
            agreed_value=agreed,
            booking_amount=paid,
            commission_expected=expected,
            commission_received=received,
        ),
        missing_details=await svc.missing_details(db, user)
        if q.status != BookingStatus.cancelled
        else [],
    )


@router.get("/export")
async def export(
    q: Annotated[BookingQuery, Query()], request: Request, user: Manager, db: DbSession
) -> Response:
    rows = [
        [
            "Booking",
            "Status",
            "Booking date",
            "Customer",
            "Mobile",
            "Lead",
            "Project",
            "Building",
            "Floor",
            "Unit",
            "Type",
            "Carpet sq ft",
            "Agreed price",
            "Booking amount",
            "Balance",
            "Payment mode",
            "Reference",
            "Handled by",
            "Channel partner",
            "Commission expected",
            "Commission received",
            "Cancelled",
            "Cancellation reason",
        ]
    ]
    for b in await db.scalars(
        _filtered(user, q.model_copy(update={"page_size": 100})).order_by(
            Booking.booking_date.desc()
        )
    ):
        o = await svc.to_out(db, b)
        rows.append(
            [
                o.booking_code,
                o.status.value,
                o.booking_date,
                o.lead.name,
                o.lead.mobile,
                o.lead.lead_code,
                o.project.name,
                o.unit.building or "",
                "" if o.unit.floor_number is None else o.unit.floor_number,
                o.unit.unit_no,
                o.unit.unit_type.value,
                o.unit.carpet_sqft or "",
                o.agreed_price,
                o.booking_amount,
                o.balance,
                o.payment_mode.value if o.payment_mode else "",
                o.payment_reference or "",
                o.sales_exec.full_name if o.sales_exec else "",
                o.channel_partner or "",
                "" if o.commission_expected is None else o.commission_expected,
                o.commission_received,
                o.cancelled_at.date() if o.cancelled_at else "",
                o.cancellation_reason or "",
            ]
        )
    buf = io.StringIO()
    csv.writer(buf).writerows([[str(c) for c in r] for r in rows])
    log_audit(
        db,
        action="booking.export",
        entity_type="booking",
        actor=user,
        details=q.model_dump(mode="json", exclude_none=True),
        request=request,
    )
    await db.commit()
    return Response(
        "\ufeff" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="flatons-bookings.csv"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/sales-managers", response_model=list[UserBrief])
async def sales_managers(_: Sales, db: DbSession) -> list[UserBrief]:
    """Who can be named as the booking's sales manager: active sales managers and admins."""
    rows = await db.scalars(
        select(User)
        .where(User.is_active.is_(True), User.role.in_([Role.manager, Role.admin]))
        .order_by(User.full_name)
    )
    return [UserBrief.model_validate(u) for u in rows]


@router.get("/{booking_id}", response_model=BookingOut)
async def get_booking(booking_id: int, user: Viewer, db: DbSession) -> BookingOut:
    return await svc.to_out(db, await _booking(db, user, booking_id), with_history=True)


@router.post("", response_model=BookingOut, status_code=status.HTTP_201_CREATED)
async def create_booking(
    body: BookingCreate, request: Request, user: Sales, db: DbSession
) -> BookingOut:
    lead = await lead_svc.get_visible_lead(db, user, body.lead_id)
    if lead is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lead not found")
    if not lead_svc.can_edit(user, lead):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can't book for this lead")
    sales_exec = None
    if user.role in lead_svc.MANAGERS:
        exec_id = body.sales_exec_id or lead.assigned_to_id
        if exec_id and exec_id != user.id:
            try:
                sales_exec = await lead_svc.get_assignable_user(db, exec_id)
            except lead_svc.LeadRuleError as exc:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    fields = body.model_dump(exclude={"lead_id", "unit_id", "sales_exec_id", "customer"})
    customer = body.customer.model_dump(exclude_unset=True) if body.customer else None
    try:
        booking = await svc.create(
            db,
            lead=lead,
            unit_id=body.unit_id,
            actor=user,
            sales_exec=sales_exec,
            customer=customer,
            **fields,
        )
    except svc.BookingRuleError as exc:
        raise _http(exc) from None
    log_audit(
        db,
        action="booking.create",
        entity_type="booking",
        entity_id=booking.id,
        actor=user,
        details={"lead_id": lead.id, "unit_id": body.unit_id, "agreed_price": body.agreed_price},
        request=request,
    )
    await db.commit()
    await db.refresh(booking)
    return await svc.to_out(db, booking, with_history=True)


@router.patch("/{booking_id}", response_model=BookingOut)
async def update_booking(
    booking_id: int, body: BookingUpdate, request: Request, user: Manager, db: DbSession
) -> BookingOut:
    b = await _booking(db, user, booking_id)
    if b.status != BookingStatus.booked:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Cancelled bookings can't be edited"
        )
    changes = body.model_dump(exclude_unset=True)
    if "booking_date" in changes:
        try:
            svc.check_booking_date(changes["booking_date"])
        except svc.BookingRuleError as exc:
            raise _http(exc) from None
    price = changes.get("agreed_price", b.agreed_price)
    paid = changes.get("booking_amount", b.booking_amount)
    if paid > price:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The booking amount can't be more than the agreed price",
        )
    from app.schemas.booking import reference_problem

    problem = reference_problem(
        changes.get("payment_mode", b.payment_mode),
        changes.get("payment_reference", b.payment_reference),
    )
    if problem:  # judged on the result: e.g. switching to cheque needs the cheque number
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    if changes.get("sales_exec_id"):
        try:
            await lead_svc.get_assignable_user(db, changes["sales_exec_id"])
        except lead_svc.LeadRuleError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    if "agreed_price" in changes and "commission_expected" not in changes:
        changes["commission_expected"] = svc.commission_for(price, b.project)
    before = {k: getattr(b, k) for k in changes}
    for k, v in changes.items():
        setattr(b, k, v)
    diff = {k: {"from": str(before[k]), "to": str(v)} for k, v in changes.items() if before[k] != v}
    if diff:
        svc.event(
            db,
            b,
            "commission_received" if set(diff) == {"commission_received"} else "edited",
            user,
            diff,
        )
        log_audit(
            db,
            action="booking.update",
            entity_type="booking",
            entity_id=b.id,
            actor=user,
            details=diff,
            request=request,
        )
    await db.commit()
    return await svc.to_out(db, await _booking(db, user, b.id), with_history=True)


@router.post("/{booking_id}/cancel", response_model=BookingOut)
async def cancel_booking(
    booking_id: int, body: BookingCancel, request: Request, user: Manager, db: DbSession
) -> BookingOut:
    b = await _booking(db, user, booking_id)
    from sqlalchemy import select

    from app.models.postsales import CaseStatus, PostSalesCase

    case = await db.scalar(select(PostSalesCase).where(PostSalesCase.booking_id == b.id))
    if case is not None and case.status == CaseStatus.accepted:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Post-sales has taken over this booking: cancel it through the post-sales cancellation workflow (case Cancellation tab)",
        )
    try:
        await svc.cancel(db, b, actor=user, reason=body.reason)
    except svc.BookingRuleError as exc:
        raise _http(exc) from None
    log_audit(
        db,
        action="booking.cancel",
        entity_type="booking",
        entity_id=b.id,
        actor=user,
        details={"reason": body.reason, "unit_id": b.unit_id},
        request=request,
    )
    await db.commit()
    return await svc.to_out(db, await _booking(db, user, b.id), with_history=True)


@router.patch("/{booking_id}/customer", response_model=BookingOut)
async def update_customer(
    booking_id: int, body: CustomerDetails, request: Request, user: Sales, db: DbSession
) -> BookingOut:
    """Customer details and payment preference: managers, admins, or whoever handled the booking."""
    b = await _booking(db, user, booking_id)
    if user.role not in lead_svc.MANAGERS and b.sales_exec_id != user.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only managers or the person handling this booking can change this",
        )
    if b.status != BookingStatus.booked:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Cancelled bookings can't be edited"
        )
    changed = svc.apply_customer(b, body.model_dump(exclude_unset=True))
    if changed:
        svc.event(db, b, "customer_updated", user, changed)
        log_audit(
            db,
            action="booking.customer",
            entity_type="booking",
            entity_id=b.id,
            actor=user,
            details=changed,
            request=request,
        )
    await db.commit()
    await db.refresh(b)
    return await svc.to_out(db, b, with_history=True)


@router.patch("/{booking_id}/handover-details", response_model=BookingOut)
async def update_handover_details(
    booking_id: int, body: HandoverDetails, request: Request, user: Sales, db: DbSession
) -> BookingOut:
    """Stage 1 details (ownership, co-applicants, sales manager, plan, parking, discount, source IDs):
    managers, admins, or whoever handled the booking. Until post-sales accepts the handover, they are
    copied to the post-sales profile and co-applicants as well."""
    b = await _booking(db, user, booking_id)
    if user.role not in lead_svc.MANAGERS and b.sales_exec_id != user.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only managers or the person handling this booking can change this",
        )
    if b.status != BookingStatus.booked:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Cancelled bookings can't be edited"
        )
    try:
        changed = await svc.apply_handover(db, b, body)
    except svc.BookingRuleError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    if changed:
        from app.services import postsales as ps

        await ps.sync_handover(db, b)
        svc.event(db, b, "handover_details_updated", user, changed)
        log_audit(
            db,
            action="booking.handover_details",
            entity_type="booking",
            entity_id=b.id,
            actor=user,
            details=changed,
            request=request,
        )
    await db.commit()
    await db.refresh(b)
    return await svc.to_out(db, b, with_history=True)


class AgreementIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agreement_date: date


@router.post("/{booking_id}/agreement", response_model=BookingOut)
async def mark_agreement(
    booking_id: int, body: AgreementIn, request: Request, user: Manager, db: DbSession
) -> BookingOut:
    """Sale agreement signed: the unit becomes Agreement done (managers and admins)."""
    b = await _booking(db, user, booking_id)
    try:
        await svc.mark_agreement(db, b, actor=user, agreement_date=body.agreement_date)
    except svc.BookingRuleError as exc:
        raise _http(exc) from None
    log_audit(
        db,
        action="booking.agreement",
        entity_type="booking",
        entity_id=b.id,
        actor=user,
        details={"agreement_date": body.agreement_date.isoformat()},
        request=request,
    )
    await db.commit()
    await db.refresh(b)
    return await svc.to_out(db, b, with_history=True)


@router.delete("/{booking_id}/agreement", response_model=BookingOut)
async def undo_agreement(
    booking_id: int, request: Request, user: Manager, db: DbSession
) -> BookingOut:
    """Marked by mistake: the unit goes back to Booked."""
    b = await _booking(db, user, booking_id)
    try:
        await svc.undo_agreement(db, b, actor=user)
    except svc.BookingRuleError as exc:
        raise _http(exc) from None
    log_audit(
        db,
        action="booking.agreement_undone",
        entity_type="booking",
        entity_id=b.id,
        actor=user,
        request=request,
    )
    await db.commit()
    await db.refresh(b)
    return await svc.to_out(db, b, with_history=True)
