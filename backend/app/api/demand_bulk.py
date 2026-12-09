"""Send a project's demands in one go (CRM manager or admin).

Demands are drafted for every booked customer when a construction milestone is verified. Nothing goes to the
customer until a CRM manager or admin presses **Approve and send demands** on the project: then, for every booked
customer in the project, every completed (verified) milestone's demand is created if missing, approved and sent,
whatever floor the flat is on. Each customer gets ONE demand covering every stage due now that isn't in a demand
yet (a new booking's first demand covers every completed slab); earlier unpaid demands show as earlier dues. Customers whose agreement isn't registered (or whose ledger isn't approved) are held
and listed."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.api import demands as dapi
from app.core.deps import DbSession, require_role
from app.models.booking import Booking, BookingStatus
from app.models.demand import Demand, DemandStatus, IssueMethod
from app.models.ledger import Ledger, LedgerStatus, TriggerType
from app.models.milestone import MilestoneStatus, ProjectMilestone
from app.models.postsales import CaseStatus, PostSalesCase
from app.models.project import Project
from app.models.user import Role, User
from app.services import demands as svc
from app.services import doc_readiness
from app.services.audit import log_audit

router = APIRouter(prefix="/projects/{project_id}/demands", tags=["demands"])
Sender = Annotated[User, Depends(require_role(Role.admin, Role.crm_manager))]


class SendIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    milestone_id: int | None = (
        None  # only this milestone's stages; default: every completed milestone
    )


async def _plan(db, project: Project, milestone: ProjectMilestone | None) -> list[dict]:
    """Per booked customer: which demands would go out now, or why they're held."""
    verified = {
        m.name.strip().lower()
        for m in await db.scalars(
            select(ProjectMilestone).where(
                ProjectMilestone.project_id == project.id,
                ProjectMilestone.status == MilestoneStatus.verified,
            )
        )
    }
    if milestone is not None:
        verified &= {milestone.name.strip().lower()}
    rows = await db.execute(
        select(PostSalesCase, Ledger)
        .join(Booking, Booking.id == PostSalesCase.booking_id)
        .outerjoin(Ledger, Ledger.case_id == PostSalesCase.id)
        .where(
            Booking.project_id == project.id,
            Booking.status == BookingStatus.booked,
            PostSalesCase.status == CaseStatus.accepted,
        )
        .order_by(PostSalesCase.id)
    )
    today = dapi.today()
    out = []
    for case, ledger in rows.all():
        b = case.booking
        row = {
            "case_id": case.id,
            "case_code": f"PSC-{case.id:05d}",
            "customer": b.customer_name or b.lead.name,
            "unit": b.unit.unit_no,
            "stages": [],
            "held": None,
            "no_certificate": [],
            "case": case,
            "ledger": ledger,
        }
        if ledger is None or ledger.status != LedgerStatus.approved:
            row["held"] = "Ledger not approved yet"
            out.append(row)
            continue
        stages = [
            i
            for i in sorted(ledger.schedule, key=lambda x: x.seq)
            if i.trigger_type == TriggerType.on_milestone
            and (i.milestone or "").strip().lower() in verified
        ]  # a customer who booked after a slab was completed gets it too (marked demanded when sent)
        live = {
            s: d
            for d in await db.scalars(
                select(Demand).where(
                    Demand.case_id == case.id, Demand.status != DemandStatus.cancelled
                )
            )
            for s in svc.stages_of(d)
        }
        receipts = await svc.receipts_for(db, case.id)
        for i in stages:
            d = live.get(i.seq)
            if d is not None and d.status == DemandStatus.issued:
                continue
            unpaid = (
                i.amount
                + i.gst
                - svc.payments.position(ledger, receipts)["paid_by_stage"].get(i.seq, 0)
            )
            if unpaid <= 0:
                continue  # already paid; nothing to demand
            _, miss = await svc.certificates(db, project.id, ledger, [i.seq])
            if miss:
                row["no_certificate"].extend(x for x in miss if x not in row["no_certificate"])
                continue  # held until the architect's certificate is uploaded
            row["stages"].append({"seq": i.seq, "name": i.name, "amount": unpaid, "demand": d})
        if row["stages"]:
            ok, why, _ = await svc.send_gate(db, case.id, today)
            if not ok:
                row["held"] = why
        out.append(row)
    return out


def _view(plan: list[dict]) -> dict:
    send = [r for r in plan if r["stages"] and not r["held"]]
    held = [r for r in plan if r["held"] and (r["stages"] or r["held"].startswith("Ledger"))]
    brief = lambda r: {  # noqa: E731
        "case_id": r["case_id"],
        "case_code": r["case_code"],
        "customer": r["customer"],
        "unit": r["unit"],
        "stages": [s["name"] for s in r["stages"]],
        "total": sum(s["amount"] for s in r["stages"]),
        "reason": r["held"],
    }
    missing = sorted({x for r in plan for x in r["no_certificate"]})
    return {
        "missing_certificates": missing,  # milestones whose demands wait for the architect's certificate
        "to_send": [brief(r) for r in send],
        "held": [brief(r) for r in held],
        "customers": len(send),
        "demands": len(send),  # one demand per customer, covering all their stages going out
        "stages": sum(len(r["stages"]) for r in send),
    }


async def _project_and_milestone(db, project_id: int, milestone_id: int | None):
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    m = None
    if milestone_id is not None:
        m = await db.get(ProjectMilestone, milestone_id)
        if m is None or m.project_id != project.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Milestone not found")
        if m.status != MilestoneStatus.verified:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Verify the milestone before sending its demands",
            )
    return project, m


@router.get("/send-preview")
async def preview(
    project_id: int, user: Sender, db: DbSession, milestone_id: int | None = None
) -> dict:
    project, m = await _project_and_milestone(db, project_id, milestone_id)
    return _view(await _plan(db, project, m))


@router.post("/send")
async def send(
    project_id: int, body: SendIn, request: Request, user: Sender, db: DbSession
) -> dict:
    """Create, approve and send the demands of every completed milestone to every booked customer."""
    project, m = await _project_and_milestone(db, project_id, body.milestone_id)
    try:
        await doc_readiness.require_ready(db, project)
    except doc_readiness.NotReady as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    plan = await _plan(db, project, m)
    today = dapi.today()
    sent = done = 0
    failed: list[dict] = []
    for r in plan:
        if not r["stages"] or r["held"]:
            continue
        case, ledger = r["case"], r["ledger"]
        found, _ = await svc.certificates(db, project.id, ledger, [st["seq"] for st in r["stages"]])
        items = {i.seq: i for i in ledger.schedule}
        for st in r["stages"]:
            if items[st["seq"]].demanded_on is None:  # booked after the milestone was verified
                items[st["seq"]].demanded_on = today
        await db.flush()
        # One demand per customer for everything going out now: reuse a single matching draft, otherwise
        # replace the separate drafts with one combined demand
        seqs = [st["seq"] for st in r["stages"]]
        drafts = list(
            {id(st["demand"]): st["demand"] for st in r["stages"] if st["demand"]}.values()
        )
        if len(drafts) == 1 and svc.stages_of(drafts[0]) == seqs:
            d = drafts[0]
        else:
            for old in drafts:
                old.status, old.cancel_reason = DemandStatus.cancelled, "Combined into one demand"
            await db.flush()
            d = await svc.new_demand(
                db,
                case,
                ledger,
                seqs[-1],
                user,
                today,
                milestone_id=m.id if m else None,
                covers=seqs,
            )
        ready = []
        if d is not None:
            # fresh amounts, as on submit
            d.stage_amount, d.previous_dues = svc.amounts(
                ledger, await svc.receipts_for(db, case.id), svc.stages_of(d), today
            )
            d.total_due = d.stage_amount + d.previous_dues
            if d.status in (DemandStatus.draft, DemandStatus.pending_approval):
                d.submitted_by_id = d.submitted_by_id or user.id
                d.submitted_at = d.submitted_at or datetime.now(UTC)
                await dapi.do_approve(db, case, d, user, request)
            ready.append(d)
        if not ready:
            continue
        # the emailed one (the latest stage, with the letter) first: if its letter can't be made,
        # nothing goes to this customer and they're listed
        try:
            await dapi.do_issue(
                db,
                case,
                ready[-1],
                user,
                IssueMethod.email,
                request,
                send_email=True,
                certificates=found,
            )
        except HTTPException as exc:
            failed.append(
                {
                    "case_id": r["case_id"],
                    "customer": r["customer"],
                    "unit": r["unit"],
                    "reason": exc.detail,
                }
            )
            continue
        for d in ready[:-1]:
            await dapi.do_issue(db, case, d, user, IssueMethod.email, request, send_email=False)
        sent += len(ready)
        done += 1
    view = _view(plan)
    log_audit(
        db,
        action="demand.bulk_sent",
        entity_type="project",
        entity_id=project.id,
        actor=user,
        details={
            "milestone": m.name if m else None,
            "demands": sent,
            "customers": view["customers"],
            "held": len(view["held"]),
        },
        request=request,
    )
    await db.commit()
    msg = (
        f"Sent {sent} demand{'s' if sent != 1 else ''} to {done} customer{'s' if done != 1 else ''}"
    )
    if failed:
        msg += f"; {len(failed)} not sent (see the list)"
    return {**view, "sent": sent, "failed": failed, "message": msg}
