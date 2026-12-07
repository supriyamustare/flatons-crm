"""Credit notes, debit notes and waivers on a customer's account: finance proposes, a finance approver (someone
else) approves. Approving a credit or debit note changes the approved ledger (a new version); an interest waiver
takes a percentage off one stage's interest in demand letters. See models/adjustment.py."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from app.core.deps import DbSession, require_role
from app.models.adjustment import Adjustment, AdjustmentKind, AdjustmentStatus, AdjustmentTarget
from app.models.ledger import ChargeHead, Ledger, LedgerStatus
from app.models.payment import Receipt
from app.models.postsales import PostSalesCase
from app.models.user import LEDGER_CHECKERS, LEDGER_MAKERS, LEDGER_VIEWERS, Role, User
from app.schemas.common import PlainText
from app.services import adjustments as svc
from app.services import payments
from app.services import postsales as cases
from app.services.audit import log_audit
from app.services.notifications import notify

router = APIRouter(prefix="/post-sales/cases/{case_id}/adjustments", tags=["adjustments"])
Viewer = Annotated[User, Depends(require_role(*LEDGER_VIEWERS))]
Maker = Annotated[User, Depends(require_role(*LEDGER_MAKERS))]
Checker = Annotated[User, Depends(require_role(*LEDGER_CHECKERS))]


class AdjustmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: AdjustmentKind
    target: AdjustmentTarget
    stage_seq: int | None = None
    head: ChargeHead | None = None
    amount: Annotated[int, Field(ge=0, le=1_000_000_000)] = 0
    waive_pct: Annotated[float, Field(gt=0, le=100)] | None = None
    reason: Annotated[PlainText, StringConstraints(min_length=3, max_length=500)]


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[PlainText, StringConstraints(max_length=300)] | None = None


class RejectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[PlainText, StringConstraints(min_length=3, max_length=300)]


async def _case(db, case_id: int) -> PostSalesCase:
    case = await db.get(PostSalesCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Case not found")
    return case


async def _context(db, case_id: int) -> tuple[Ledger | None, list[Receipt]]:
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case_id))
    receipts = list(await db.scalars(select(Receipt).where(Receipt.case_id == case_id)))
    return ledger, receipts


def _approved(ledger: Ledger | None) -> Ledger:
    if ledger is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Generate the ledger first")
    if ledger.status != LedgerStatus.approved:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The ledger is being changed (not approved); finish and approve it first. "
            "While it's a draft, finance can change it directly",
        )
    return ledger


def _log(db, case, user, action: str, a: Adjustment, request: Request, **extra) -> None:
    details = {
        "number": a.number,
        "kind": a.kind.value,
        "what": svc.describe(a),
        "amount": a.amount,
        **extra,
    }
    cases.event(db, case, action, user, details)
    log_audit(
        db,
        action=f"adjustment.{action.removeprefix('adjustment_')}",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details=details,
        request=request,
    )


async def state(db, case: PostSalesCase, user: User) -> dict:
    ledger, _ = await _context(db, case.id)
    rows = list(
        await db.scalars(
            select(Adjustment).where(Adjustment.case_id == case.id).order_by(Adjustment.id.desc())
        )
    )
    ids = {i for a in rows for i in (a.made_by_id, a.checked_by_id) if i}
    names = (
        {u.id: u.full_name for u in await db.scalars(select(User).where(User.id.in_(ids)))}
        if ids
        else {}
    )
    is_checker = user.role in LEDGER_CHECKERS
    items = [
        {
            "id": a.id,
            "number": a.number,
            "kind": a.kind.value,
            "kind_label": svc.kind_label(a.kind),
            "target": a.target.value,
            "what": svc.describe(a),
            "stage_seq": a.stage_seq,
            "head": a.head.value if a.head else None,
            "amount": a.amount,
            "gst": a.gst,
            "waive_pct": float(a.waive_pct) if a.waive_pct is not None else None,
            "reason": a.reason,
            "status": a.status.value,
            "made_by": names.get(a.made_by_id),
            "made_at": a.made_at.isoformat() if a.made_at else None,
            "checked_by": names.get(a.checked_by_id),
            "checked_at": a.checked_at.isoformat() if a.checked_at else None,
            "check_note": a.check_note,
            "ledger_version": a.ledger_version,
            "can_decide": is_checker
            and a.status == AdjustmentStatus.pending
            and a.made_by_id != user.id,
            "can_cancel": a.status == AdjustmentStatus.pending
            and (a.made_by_id == user.id or user.role == Role.admin),
        }
        for a in rows
    ]
    heads: dict[str, int] = {}
    if ledger:
        for c in ledger.charges:
            if c.head in payments.PAYABLE_HEADS:
                heads[c.head.value] = heads.get(c.head.value, 0) + c.amount
    return {
        "ledger_status": ledger.status.value if ledger else None,
        "gst_pct": float(ledger.gst_pct) if ledger else 0,
        "items": items,
        "stages": [
            {"seq": i.seq, "name": i.name, "amount": i.amount, "gst": i.gst}
            for i in (ledger.schedule if ledger else [])
        ],
        "charges": [
            {"head": h, "label": svc.label(ChargeHead(h)), "amount": v} for h, v in heads.items()
        ],
        "head_labels": {
            h.value: svc.label(h) for h in (*svc.DEBIT_STAGE_HEADS, *payments.PAYABLE_HEADS)
        },
        "debit_stage_heads": [h.value for h in svc.DEBIT_STAGE_HEADS],
        "charge_heads": [h.value for h in payments.PAYABLE_HEADS],
        "can_propose": user.role in LEDGER_MAKERS
        and ledger is not None
        and ledger.status == LedgerStatus.approved,
        "pending": sum(1 for a in rows if a.status == AdjustmentStatus.pending),
    }


@router.get("")
async def list_adjustments(case_id: int, user: Viewer, db: DbSession) -> dict:
    return await state(db, await _case(db, case_id), user)


@router.post("", status_code=status.HTTP_201_CREATED)
async def propose(
    case_id: int, body: AdjustmentIn, request: Request, user: Maker, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    ledger, receipts = await _context(db, case_id)
    ledger = _approved(ledger)
    a = Adjustment(
        case_id=case.id,
        kind=body.kind,
        target=body.target,
        stage_seq=body.stage_seq if body.target != AdjustmentTarget.charge else None,
        head=body.head
        if body.target == AdjustmentTarget.charge
        or (body.target == AdjustmentTarget.stage and body.kind == AdjustmentKind.debit_note)
        else None,
        amount=body.amount if body.target != AdjustmentTarget.interest else 0,
        waive_pct=body.waive_pct if body.target == AdjustmentTarget.interest else None,
        reason=body.reason,
        made_by_id=user.id,
    )
    try:
        p = svc.plan(ledger, a, receipts)
    except svc.AdjustmentError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    a.gst, a.stage_name = p.gst, p.stage_name
    db.add(a)
    await db.flush()
    _log(db, case, user, "adjustment_proposed", a, request)
    who = case.booking.customer_name or case.booking.lead.name
    for uid in await db.scalars(
        select(User.id).where(
            User.is_active.is_(True), User.role == Role.finance_approver, User.id != user.id
        )
    ):
        notify(
            db,
            user_id=uid,
            type="adjustment_approval",
            title=f"{svc.kind_label(a.kind)} to approve: {who}",
            body=f"{a.number} on {cases.code(case)}: {svc.describe(a)}",
            link=f"/post-sales/{case.id}?tab=ledger",
        )
    await db.commit()
    return await state(db, case, user)


async def _pending(db, case_id: int, aid: int) -> Adjustment:
    a = await db.get(Adjustment, aid)
    if a is None or a.case_id != case_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Adjustment not found")
    if a.status != AdjustmentStatus.pending:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{a.number} is already {a.status.value}")
    return a


def _tell_maker(db, case, a: Adjustment, what: str) -> None:
    if a.made_by_id:
        notify(
            db,
            user_id=a.made_by_id,
            type="adjustment_decided",
            title=f"{a.number} {what}",
            body=f"{cases.code(case)}: {svc.describe(a)}",
            link=f"/post-sales/{case.id}?tab=ledger",
        )


@router.post("/{aid}/approve")
async def approve(
    case_id: int, aid: int, body: DecisionIn, request: Request, user: Checker, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    a = await _pending(db, case_id, aid)
    if a.made_by_id == user.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Someone other than the person who proposed it must approve it",
        )
    ledger, receipts = await _context(db, case_id)
    ledger = _approved(ledger)
    try:
        svc.apply(ledger, a, receipts)
    except svc.AdjustmentError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    if a.target != AdjustmentTarget.interest:
        ledger.version += 1
        ledger.note = f"{a.number} approved: {a.reason}"[:500]
        ledger.approved_by_id, ledger.approved_at = user.id, datetime.now(UTC)
        a.ledger_version = ledger.version
    a.status, a.checked_by_id, a.checked_at, a.check_note = (
        AdjustmentStatus.approved,
        user.id,
        datetime.now(UTC),
        body.note,
    )
    _log(db, case, user, "adjustment_approved", a, request, ledger_version=a.ledger_version)
    _tell_maker(db, case, a, "approved")
    await db.commit()
    return await state(db, case, user)


@router.post("/{aid}/reject")
async def reject(
    case_id: int, aid: int, body: RejectIn, request: Request, user: Checker, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    a = await _pending(db, case_id, aid)
    if a.made_by_id == user.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Withdraw your own proposal instead of rejecting it"
        )
    a.status, a.checked_by_id, a.checked_at, a.check_note = (
        AdjustmentStatus.rejected,
        user.id,
        datetime.now(UTC),
        body.note,
    )
    _log(db, case, user, "adjustment_rejected", a, request, note=body.note)
    _tell_maker(db, case, a, f"rejected: {body.note}")
    await db.commit()
    return await state(db, case, user)


@router.post("/{aid}/cancel")
async def cancel(
    case_id: int,
    aid: int,
    request: Request,
    user: Annotated[User, Depends(require_role(*LEDGER_MAKERS, *LEDGER_CHECKERS))],
    db: DbSession,
) -> dict:
    case = await _case(db, case_id)
    a = await _pending(db, case_id, aid)
    if a.made_by_id != user.id and user.role != Role.admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only whoever proposed it can withdraw it")
    a.status, a.checked_at = AdjustmentStatus.cancelled, datetime.now(UTC)
    _log(db, case, user, "adjustment_cancelled", a, request)
    await db.commit()
    return await state(db, case, user)
