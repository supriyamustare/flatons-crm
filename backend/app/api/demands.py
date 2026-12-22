from datetime import UTC, date, datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, select

from app.core.deps import DbSession, require_role
from app.models.demand import Demand, DemandStatus, IssueMethod
from app.models.ledger import Ledger, LedgerStatus
from app.models.postsales import CaseStatus, PostSalesCase
from app.models.project import Project
from app.models.user import LEDGER_CHECKERS, LEDGER_MAKERS, LEDGER_VIEWERS, Role, User
from app.schemas.common import PlainText
from app.schemas.user import UserBrief
from app.services import business_calendar as bcal
from app.services import demand_interest, doc_readiness, payments
from app.services import demands as svc
from app.services import ledger as ledger_svc
from app.services import postsales as cases
from app.services.audit import log_audit
from app.services.notifications import notify

router = APIRouter(prefix="/post-sales/cases/{case_id}/demands", tags=["demands"])
Viewer = Annotated[User, Depends(require_role(*LEDGER_VIEWERS))]
Maker = Annotated[User, Depends(require_role(*LEDGER_MAKERS))]
Checker = Annotated[User, Depends(require_role(*LEDGER_CHECKERS))]
ISSUERS = (Role.admin, Role.crm_manager, Role.postsales_exec, Role.finance)
FOLLOW_UP_ROLES = (
    Role.admin,
    Role.crm_manager,
    Role.postsales_exec,
    Role.finance,
    Role.finance_approver,
)
Issuer = Annotated[User, Depends(require_role(*ISSUERS))]
IST = timezone(timedelta(hours=5, minutes=30))


def today() -> date:
    return datetime.now(UTC).astimezone(IST).date()


class StageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stage_seq: int


class ReasonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[PlainText, StringConstraints(min_length=3, max_length=500)]


class CancelIn(ReasonIn):
    reissue: bool = True  # issue a corrected new version straight away


class IssueIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: IssueMethod


class DemandOut(BaseModel):
    id: int
    demand_no: str
    version: int
    stage_seq: int
    stage_name: str
    stage_amount: int
    previous_dues: int
    total_due: int
    interest_due: int = 0  # interest on delayed payment (incl. GST on it), as of creation / issue
    interest_today: int | None = (
        None  # for an issued demand: its interest (incl. GST on it) as of today
    )
    interest_note: str | None = None  # an issued demand with no interest today: why
    revised_for: str | None = None  # "part_payment" (automatic) or "correction"
    demanded_on: date
    due_date: date
    status: DemandStatus
    payment: str  # unpaid / part paid / paid / overdue (for issued demands, from receipts now)
    days_left: int | None = (
        None  # issued and not fully paid: days until the due date (negative once overdue)
    )
    issued_on: date | None = None
    days_passed: int | None = None  # since it was issued
    period_days: int | None = None  # issue to due date
    follow_ups: list[dict] = []
    can_follow_up: bool = False
    outstanding_now: int
    note: str | None
    cancel_reason: str | None
    issue_method: IssueMethod | None
    prepared_by: UserBrief | None
    submitted_by: UserBrief | None
    approved_by: UserBrief | None
    issued_by: UserBrief | None
    issued_at: datetime | None
    supersedes: str | None
    can_submit: bool = False
    can_approve: bool = False
    can_issue: bool = False
    waiting_for_agreement: bool = (
        False  # approved, held until the agreement is registered and its date comes
    )
    needs_certificate: str | None = (
        None  # the milestone whose architect's certificate is still missing
    )
    can_cancel: bool = False


class DemandsOut(BaseModel):
    demands: list[DemandOut]
    can_create: list[dict]  # demanded stages without a live demand: {"seq", "name", "outstanding"}
    readiness: doc_readiness.Readiness | None = None
    ledger_approved: bool = False
    send_ready: bool = (
        False  # the agreement is registered and its date has come: letters can go out
    )
    send_blocked: str | None = None  # why demand letters can't be sent yet
    agreement_date: date | None = None


async def _case(db: DbSession, case_id: int) -> PostSalesCase:
    case = await db.get(PostSalesCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Case not found")
    return case


def _no_interest_note(b: dict, d: Demand) -> str | None:
    """Why an issued demand shows no interest today, from the reasons for its stages."""
    own = set(svc.stages_of(d))
    if demand_interest.for_stages(b, max(own), own) > 0:
        return None
    why = b.get("no_interest_why", {})
    reasons = list(dict.fromkeys(why[s] for s in svc.stages_of(d) if s in why))
    if not reasons and b.get("received_gross"):
        reasons = ["Interest already paid"]
    return "; ".join(reasons) or None


async def _ledger(db: DbSession, case_id: int) -> Ledger | None:
    return await db.scalar(select(Ledger).where(Ledger.case_id == case_id))


async def summary(db: DbSession, case: PostSalesCase, user: User) -> DemandsOut:
    ledger = await _ledger(db, case.id)
    project = await db.get(Project, case.booking.project_id)
    readiness = await doc_readiness.check(db, project)
    if ledger is None:
        return DemandsOut(demands=[], can_create=[], readiness=readiness)
    await db.refresh(ledger)
    t = today()
    send_ok, send_why, agr_date = await svc.send_gate(db, case.id, t)
    receipts = await svc.receipts_for(db, case.id)
    paid = payments.position(ledger, receipts)["paid_by_stage"]
    rows = list(
        await db.scalars(select(Demand).where(Demand.case_id == case.id).order_by(Demand.id.desc()))
    )
    ids = {
        x
        for d in rows
        for x in (d.prepared_by_id, d.submitted_by_id, d.approved_by_id, d.issued_by_id)
        if x
    }
    users = {u.id: u for u in await db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}
    brief = lambda uid: UserBrief.model_validate(users[uid]) if uid in users else None  # noqa: E731
    codes = {d.id: svc.code(d) for d in rows}
    missing_cert: dict[int, str] = {}
    for d0 in rows:
        if d0.status in (DemandStatus.issued, DemandStatus.cancelled):
            continue
        _, miss = await svc.certificates(db, case.booking.project_id, ledger, svc.stages_of(d0))
        if miss:
            missing_cert[d0.id] = miss[0]
    from app.models.comms import CommMessage
    from app.models.demand_followup import DemandFollowUp

    fus = (
        list(
            await db.scalars(
                select(DemandFollowUp)
                .where(DemandFollowUp.demand_id.in_([d.id for d in rows]))
                .order_by(DemandFollowUp.id.desc())
            )
        )
        if rows
        else []
    )
    msgs = (
        {
            m.id: m
            for m in await db.scalars(
                select(CommMessage).where(
                    CommMessage.id.in_([f.message_id for f in fus if f.message_id])
                )
            )
        }
        if fus
        else {}
    )
    fu_users = (
        {
            u.id: u.full_name
            for u in await db.scalars(
                select(User).where(User.id.in_([f.sent_by_id for f in fus if f.sent_by_id]))
            )
        }
        if fus
        else {}
    )
    unpaid_now = svc.unpaid_by_stage(ledger, receipts)
    today_interest = (
        await demand_interest.block(db, case, ledger, None, t)
        if any(d.status == DemandStatus.issued for d in rows)
        else None
    )
    out = []
    for d in rows:
        stage_out = sum(unpaid_now.get(s, 0) for s in svc.stages_of(d))
        if d.status != DemandStatus.issued:
            pay = "—"
        elif stage_out == 0:
            pay = "paid"
        elif d.due_date < t:
            pay = "overdue"
        else:
            pay = "part paid" if stage_out < d.stage_amount else "unpaid"
        out.append(
            DemandOut(
                id=d.id,
                demand_no=codes[d.id],
                version=d.version,
                stage_seq=d.stage_seq,
                stage_name=d.stage_name,
                stage_amount=d.stage_amount,
                previous_dues=d.previous_dues,
                total_due=d.total_due,
                interest_due=d.interest_due,
                revised_for=d.revised_for,
                demanded_on=d.demanded_on,
                due_date=d.due_date,
                status=d.status,
                payment=pay,
                days_left=(d.due_date - t).days
                if d.status == DemandStatus.issued and stage_out > 0
                else None,
                outstanding_now=stage_out,
                interest_today=demand_interest.rupees(
                    demand_interest.for_stages(
                        today_interest, max(svc.stages_of(d)), set(svc.stages_of(d))
                    )
                )
                if today_interest is not None and d.status == DemandStatus.issued
                else None,
                interest_note=_no_interest_note(today_interest, d)
                if today_interest is not None and d.status == DemandStatus.issued
                else None,
                note=d.note,
                cancel_reason=d.cancel_reason,
                issue_method=d.issue_method,
                prepared_by=brief(d.prepared_by_id),
                submitted_by=brief(d.submitted_by_id),
                approved_by=brief(d.approved_by_id),
                issued_by=brief(d.issued_by_id),
                issued_at=d.issued_at,
                issued_on=d.issued_at.astimezone(IST).date() if d.issued_at else None,
                days_passed=(t - d.issued_at.astimezone(IST).date()).days if d.issued_at else None,
                period_days=(d.due_date - d.issued_at.astimezone(IST).date()).days
                if d.issued_at
                else None,
                follow_ups=[
                    {
                        "sent_at": f.sent_at,
                        "by": fu_users.get(f.sent_by_id),
                        "days_passed": f.days_passed,
                        "days_left": f.days_left,
                        "status": msgs[f.message_id].status if f.message_id in msgs else None,
                        "reason": msgs[f.message_id].reason if f.message_id in msgs else None,
                    }
                    for f in fus
                    if f.demand_id == d.id
                ],
                can_follow_up=user.role in FOLLOW_UP_ROLES
                and d.status == DemandStatus.issued
                and stage_out > 0,
                supersedes=codes.get(d.supersedes_id) if d.supersedes_id else None,
                can_submit=user.role in LEDGER_MAKERS and d.status == DemandStatus.draft,
                can_approve=user.role in LEDGER_CHECKERS
                and d.status == DemandStatus.pending_approval
                and d.submitted_by_id != user.id,
                can_issue=user.role in ISSUERS
                and d.status == DemandStatus.approved
                and send_ok
                and not missing_cert.get(d.id),
                needs_certificate=missing_cert.get(d.id)
                if d.status != DemandStatus.cancelled
                else None,
                waiting_for_agreement=user.role in ISSUERS
                and d.status == DemandStatus.approved
                and not send_ok,
                can_cancel=user.role in LEDGER_CHECKERS
                and d.status
                in (
                    DemandStatus.draft,
                    DemandStatus.pending_approval,
                    DemandStatus.approved,
                    DemandStatus.issued,
                ),
            )
        )
    live = {s for d in rows if d.status != DemandStatus.cancelled for s in svc.stages_of(d)}
    creatable = (
        [
            {
                "seq": i.seq,
                "name": i.name,
                "outstanding": max(0, i.amount + i.gst - paid.get(i.seq, 0)),
            }
            for i in sorted(ledger.schedule, key=lambda x: x.seq)
            if ledger_svc.is_due(i, t)
            and i.seq not in live
            and i.amount + i.gst - paid.get(i.seq, 0) > 0
        ]
        if user.role in LEDGER_MAKERS and ledger.status == LedgerStatus.approved
        else []
    )
    return DemandsOut(
        demands=out,
        can_create=creatable,
        readiness=readiness,
        ledger_approved=ledger.status == LedgerStatus.approved,
        send_ready=send_ok,
        send_blocked=send_why,
        agreement_date=agr_date,
    )


async def _demand(db: DbSession, case_id: int, did: int) -> Demand:
    d = await db.get(Demand, did)
    if d is None or d.case_id != case_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demand not found")
    return d


def _log(
    db: DbSession, case: PostSalesCase, user: User, action: str, request: Request, details: dict
) -> None:
    cases.event(db, case, action, user, details)
    log_audit(
        db,
        action=action.replace("demand_", "demand."),
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details=details,
        request=request,
    )


@router.get("", response_model=DemandsOut)
async def list_demands(case_id: int, user: Viewer, db: DbSession) -> DemandsOut:
    return await summary(db, await _case(db, case_id), user)


@router.post("", response_model=DemandsOut, status_code=status.HTTP_201_CREATED)
async def create(
    case_id: int, body: StageIn, request: Request, user: Maker, db: DbSession
) -> DemandsOut:
    """A draft demand for a stage that is already demanded (e.g. the booking stage, or a date stage)."""
    case = await _case(db, case_id)
    ledger = await _ledger(db, case_id)
    if (
        case.status != CaseStatus.accepted
        or ledger is None
        or ledger.status != LedgerStatus.approved
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Demands need an approved ledger"
        )
    live = await svc.live_demands(db, case_id)
    if any(body.stage_seq in svc.stages_of(d) for d in live):
        raise HTTPException(status.HTTP_409_CONFLICT, "This stage already has a demand")
    item = next((i for i in ledger.schedule if i.seq == body.stage_seq), None)
    if item is None or not ledger_svc.is_due(item, today()):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "That stage isn't demanded yet (its milestone hasn't been verified)",
        )
    # earlier stages that are due but not yet in any demand go into this one (one demand, one letter)
    covers = svc.pending_stages(
        ledger, await svc.receipts_for(db, case_id), live, today(), body.stage_seq
    )
    await svc.new_demand(db, case, ledger, body.stage_seq, user, today(), covers=covers)
    await db.commit()
    return await summary(db, case, user)


@router.post("/{did}/submit", response_model=DemandsOut)
async def submit(
    case_id: int, did: int, request: Request, user: Maker, db: DbSession
) -> DemandsOut:
    case = await _case(db, case_id)
    d = await _demand(db, case_id, did)
    if d.status != DemandStatus.draft:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only a draft demand can be submitted"
        )
    project = await db.get(Project, case.booking.project_id)
    try:
        await doc_readiness.require_ready(db, project)
    except doc_readiness.NotReady as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    ledger = await _ledger(db, case_id)
    d.stage_amount, d.previous_dues = svc.amounts(
        ledger, await svc.receipts_for(db, case_id), svc.stages_of(d), today()
    )
    d.total_due = d.stage_amount + d.previous_dues
    if d.total_due <= 0:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Nothing is due on this stage any more; cancel the demand instead",
        )
    d.status, d.submitted_by_id, d.submitted_at, d.note = (
        DemandStatus.pending_approval,
        user.id,
        datetime.now(UTC),
        None,
    )
    _log(
        db,
        case,
        user,
        "demand_submitted",
        request,
        {"demand": svc.code(d), "total_due": d.total_due},
    )
    for uid in await db.scalars(
        select(User.id).where(
            User.is_active.is_(True), User.role == Role.finance_approver, User.id != user.id
        )
    ):
        notify(
            db,
            user_id=uid,
            type="demand_approval",
            title=f"Demand to approve: {(case.booking.customer_name or case.booking.lead.name)}",
            body=f"{svc.code(d)}: {d.stage_name}, Rs {d.total_due:,}",
            link=f"/post-sales/{case.id}?tab=demands",
        )
    await db.commit()
    return await summary(db, case, user)


@router.post("/{did}/approve", response_model=DemandsOut)
async def approve(
    case_id: int, did: int, request: Request, user: Checker, db: DbSession
) -> DemandsOut:
    case = await _case(db, case_id)
    d = await _demand(db, case_id, did)
    if d.status != DemandStatus.pending_approval:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Only a demand waiting for approval can be approved",
        )
    if d.submitted_by_id == user.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "The person who submitted a demand can't approve it"
        )
    await do_approve(db, case, d, user, request)
    await db.commit()
    return await summary(db, case, user)


async def do_approve(
    db, case: PostSalesCase, d: Demand, user: User, request: Request | None
) -> None:
    d.status, d.approved_by_id, d.approved_at = DemandStatus.approved, user.id, datetime.now(UTC)
    d.letter = await svc.letter(db, d, case, await _ledger(db, case.id))  # frozen from here on
    _log(
        db,
        case,
        user,
        "demand_approved",
        request,
        {"demand": svc.code(d), "total_due": d.total_due},
    )
    # the letter in the company's format, ready to review (made again, as of the day, when it's sent)
    from app.api import demand_doc

    await demand_doc.generate(db, case, d, user.id, today())


@router.post("/{did}/return", response_model=DemandsOut)
async def return_demand(
    case_id: int, did: int, body: ReasonIn, request: Request, user: Checker, db: DbSession
) -> DemandsOut:
    case = await _case(db, case_id)
    d = await _demand(db, case_id, did)
    if d.status != DemandStatus.pending_approval:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Only a demand waiting for approval can be returned",
        )
    d.status, d.note = DemandStatus.draft, body.reason
    _log(db, case, user, "demand_returned", request, {"demand": svc.code(d), "reason": body.reason})
    await db.commit()
    return await summary(db, case, user)


@router.post("/{did}/issue", response_model=DemandsOut)
async def issue(
    case_id: int, did: int, body: IssueIn, request: Request, user: Issuer, db: DbSession
) -> DemandsOut:
    case = await _case(db, case_id)
    d = await _demand(db, case_id, did)
    if d.status != DemandStatus.approved:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only an approved demand can be issued"
        )
    ok, why, _ = await svc.send_gate(db, case.id, today())
    if not ok:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, why)
    found, missing = await svc.certificates(
        db, case.booking.project_id, await _ledger(db, case.id), svc.stages_of(d)
    )
    if missing:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, svc.missing_message(missing))
    await do_issue(db, case, d, user, body.method, request, certificates=found)
    await db.commit()
    return await summary(db, case, user)


async def do_issue(
    db,
    case: PostSalesCase,
    d: Demand,
    user: User,
    method: IssueMethod,
    request: Request | None,
    send_email: bool = True,
    certificates: list | None = None,
    extra_ctx: dict | None = None,
) -> None:
    """Issue an approved demand: due the payment period from today; the customer is emailed unless
    `send_email` is off (several stages sent together go in one letter: the latest, which carries the
    earlier ones as earlier dues). The email carries one PDF: the demand letter in the company's
    format, then the architect's certificate(s)."""
    # Due the project's payment period (15 days by default) after it's issued to the customer
    issued_on = datetime.now(UTC).astimezone(timezone(timedelta(hours=5, minutes=30))).date()
    d.due_date = await bcal.due_from(
        db, case.booking.project, issued_on, svc.due_days(case.booking.project)
    )  # moved off holidays by the business calendar
    ledger = await _ledger(db, case.id)
    # Stages the customer already had in a letter this one replaces (a corrected or revised version): their
    # due date stays, so interest keeps running from when they first fell due.
    sent_before: set[int] = set()
    prev_id = d.supersedes_id
    while prev_id:
        prev = await db.get(Demand, prev_id)
        if prev is None:
            break
        if prev.issued_at is not None:
            sent_before.update(svc.stages_of(prev))
        prev_id = prev.supersedes_id
    # interest on payments made late, as on the day it's sent
    for item in ledger.schedule:
        if item.seq in svc.stages_of(d):
            # A revision after a part payment gives time to pay the rest, but interest keeps running from
            # the stage's original due date, so that date stays.
            if d.revised_for == "part_payment" and item.due_date is not None:
                continue
            if item.seq in sent_before and item.due_date is not None:
                continue
            item.due_date = d.due_date
    # Interest is worked out after the stages take this letter's due date (a stage's provisional date from
    # when its milestone was reached no longer counts), as on the day it's sent.
    await db.flush()
    # The letter in the company's format is filled after the stages have this letter's due date, so its
    # interest section (C) counts each stage from the right date.
    attachment = None
    if send_email:
        from app.api import demand_doc

        letter = await demand_doc.for_sending(db, case, d, user.id, issued_on, d.due_date)
        if letter is not None and not letter.pdf_path:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"The demand letter's PDF isn't ready ({letter.pdf_error or 'not made yet'}). "
                "Open the letter, click Make PDF, then send again.",
            )
        attachment = svc.demand_attachment(
            svc.code(d),
            demand_doc.svc.path_of(letter.pdf_path) if letter is not None else None,
            certificates or [],
        )
    d.status, d.issued_by_id, d.issued_at, d.issue_method = (
        DemandStatus.issued,
        user.id,
        datetime.now(UTC),
        method,
    )
    interest = await demand_interest.block(
        db, case, ledger, d.stage_seq, issued_on, set(svc.stages_of(d))
    )
    d.interest_due = demand_interest.rupees(interest["payable"])
    if d.letter:
        d.letter = {**d.letter, "due_date": d.due_date.isoformat(), "interest": interest}
    if (
        d.supersedes_id
    ):  # this replaces an earlier letter the customer has: cancel that one and tell them
        old = await db.get(Demand, d.supersedes_id)
        if old is not None and old.status == DemandStatus.issued:
            why = (
                f"Revised after a part payment; replaced by {svc.code(d)}"
                if d.revised_for == "part_payment"
                else f"Replaced by the corrected demand {svc.code(d)}"
            )
            old.status, old.cancel_reason, old.cancelled_by_id, old.cancelled_at = (
                DemandStatus.cancelled,
                why,
                user.id,
                datetime.now(UTC),
            )
            await svc.send_cancellation(db, case, old, why, svc.code(d))
    _log(
        db,
        case,
        user,
        "demand_issued",
        request,
        {"demand": svc.code(d), "method": method.value},
    )
    if send_email:
        from app.services import comms

        await comms.emit(
            db,
            "demand_issued",
            case,
            {
                "stage": d.stage_name,
                "amount": d.total_due,
                "due_date": d.due_date.strftime("%d %b %Y"),
                "interest_note": demand_interest.note(interest),
                **(extra_ctx or {}),
            },
            d.id,
            attachment=attachment,
        )


@router.post("/{did}/cancel", response_model=DemandsOut)
async def cancel(
    case_id: int, did: int, body: CancelIn, request: Request, user: Checker, db: DbSession
) -> DemandsOut:
    """Cancel (with a reason) and, by default, start a corrected new version. Nothing is overwritten."""
    case = await _case(db, case_id)
    d = await _demand(db, case_id, did)
    if d.status == DemandStatus.cancelled:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "This demand is already cancelled"
        )
    was_issued = d.status == DemandStatus.issued
    d.status, d.cancel_reason, d.cancelled_by_id, d.cancelled_at = (
        DemandStatus.cancelled,
        body.reason,
        user.id,
        datetime.now(UTC),
    )
    await db.flush()
    details = {"demand": svc.code(d), "reason": body.reason}
    new = None
    if body.reissue:
        new = await svc.new_demand(
            db,
            case,
            await _ledger(db, case_id),
            d.stage_seq,
            user,
            today(),
            milestone_id=d.milestone_id,
            version=d.version + 1,
            supersedes=d.id,
            covers=svc.stages_of(d),
        )
        if new:
            new.revised_for = "correction"
            details["new_version"] = svc.code(new)
    if was_issued:  # the customer had the letter: tell them, automatically, with its number
        await svc.send_cancellation(db, case, d, body.reason, svc.code(new) if new else None)
        details["customer_emailed"] = True
    _log(db, case, user, "demand_cancelled", request, details)
    await db.commit()
    return await summary(db, case, user)


@router.get("/{did}/letter")
async def letter(case_id: int, did: int, request: Request, user: Viewer, db: DbSession) -> dict:
    """The letter: frozen once approved; a live draft before that (shown with a DRAFT mark)."""
    case = await _case(db, case_id)
    d = await _demand(db, case_id, did)
    snap = d.letter or await svc.letter(db, d, case, await _ledger(db, case_id))
    log_audit(
        db,
        action="demand.letter_viewed",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"demand": svc.code(d)},
        request=request,
    )
    await db.commit()
    today_block = None
    if d.status == DemandStatus.issued:
        b = await demand_interest.block(db, case, await _ledger(db, case_id), None, today())
        own = set(svc.stages_of(d))
        top = max(own)
        rows = [r for r in b["rows"] if r["seq"] in own]
        if rows:
            payable = demand_interest.for_stages(b, top, own)
            gross = sum(r["own_interest"] + r["gst_interest"] + r["gst_on_interest"] for r in rows)
            share = payable / gross if gross else 0
            interest = round(sum(r["own_interest"] + r["gst_interest"] for r in rows) * share, 2)
            today_block = {
                **b,
                "rows": rows,
                "payable": payable,
                "total": interest,
                "gst_on_interest": round(payable - interest, 2),
            }
    return {
        **svc.readable(snap),
        "interest_today": today_block,
        "status": d.status.value,
        "draft": d.status in (DemandStatus.draft, DemandStatus.pending_approval),
        "cancelled": d.status == DemandStatus.cancelled,
        "cancel_reason": d.cancel_reason,
        "version": d.version,
    }


@router.post("/{did}/follow-up")
async def follow_up(
    case_id: int, did: int, request: Request, user: Viewer, db: DbSession
) -> DemandsOut:
    """Email the customer a reminder about an issued, unpaid demand: the demand date, today, days passed and days left.
    The admins and the case owner are told (bell and email)."""
    from app.models.demand_followup import DemandFollowUp
    from app.models.payment import Receipt
    from app.services import comms
    from app.services.notifications import notify

    if user.role not in FOLLOW_UP_ROLES:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Post-sales, CRM managers or finance send follow-ups"
        )
    case = await _case(db, case_id)
    d = await db.get(Demand, did)
    if d is None or d.case_id != case.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demand not found")
    if d.status != DemandStatus.issued or d.issued_at is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only an issued demand can be followed up"
        )
    ledger = await _ledger(db, case_id)
    receipts = list(await db.scalars(select(Receipt).where(Receipt.case_id == case.id)))
    outstanding = svc.outstanding(ledger, receipts, d)
    if outstanding <= 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "This demand is fully paid")
    from app.services import demand_followup as dfu

    t = today()
    n = (
        await db.scalar(
            select(func.count()).select_from(DemandFollowUp).where(DemandFollowUp.demand_id == d.id)
        )
        or 0
    )
    try:
        m, facts = await dfu.emit(db, case, d, outstanding, t, f"{d.id}:fu{n + 1}")
    except dfu.TemplateMissing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Approve the \u201cDemand follow-up\u201d email template under Communications first",
        ) from None
    if m is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "The follow-up couldn't be prepared"
        )
    issued_on, passed, left, status_text = (
        facts["issued_on"],
        facts["passed"],
        facts["left"],
        facts["status"],
    )
    if m.status == "skipped":
        await db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Not sent: {m.reason}")
    db.add(
        DemandFollowUp(
            demand_id=d.id, sent_by_id=user.id, days_passed=passed, days_left=left, message_id=m.id
        )
    )
    code = svc.code(d)
    name = case.booking.customer_name or case.booking.lead.name
    title = f"Follow-up sent: {name}, {code}"
    body = f"{d.stage_name}: demanded {issued_on:%d %b %Y}, {passed} days passed, {status_text} (due {d.due_date:%d %b %Y}). Rs {comms.money(outstanding)} outstanding. Sent by {user.full_name}."
    admins = list(
        await db.scalars(select(User).where(User.is_active.is_(True), User.role == Role.admin))
    )
    people = {u.id: u for u in admins}
    if case.owner_id and case.owner_id not in people:
        owner = await db.get(User, case.owner_id)
        if owner and owner.is_active:
            people[owner.id] = owner
    for uid in people:
        if uid != user.id:
            notify(
                db,
                user_id=uid,
                type="demand_follow_up",
                title=title,
                body=body,
                link=f"/post-sales/{case.id}?tab=demands",
            )
    cases.event(
        db,
        case,
        "demand_follow_up",
        user,
        {"demand": code, "days_passed": passed, "days_left": left},
    )
    log_audit(
        db,
        action="demand.follow_up",
        entity_type="demand",
        entity_id=d.id,
        actor=user,
        details={"days_passed": passed, "days_left": left},
        request=request,
    )
    await db.commit()
    comms.queue_staff_email(
        [u.email for u in people.values() if u.id != user.id],
        title,
        body + f"\n\nOpen the case: {comms.full_link(f'/post-sales/{case.id}?tab=demands')}",
    )
    return await summary(db, case, user)
