"""Customer feedback on a case, the review of negative feedback, and the satisfaction report (spec 3D)."""

from datetime import UTC, date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from app.core.deps import DbSession, require_role
from app.models.feedback import DEPARTMENTS, EVENTS, CustomerFeedback
from app.models.postsales import PostSalesCase
from app.models.project import Project
from app.models.user import CASE_EDITORS, Role, User
from app.schemas.common import PlainText
from app.services import feedback as svc
from app.services import mis
from app.services.audit import log_audit

router = APIRouter(prefix="/post-sales/cases/{case_id}/feedback", tags=["feedback"])
report_router = APIRouter(prefix="/feedback-report", tags=["feedback"])

VIEWERS = (*CASE_EDITORS, Role.after_sales, Role.service, Role.legal, Role.management, Role.auditor)
RECORDERS = (
    *CASE_EDITORS,
    Role.after_sales,
    Role.service,
)  # ask for feedback, record an answer taken by phone
MANAGERS = (Role.admin, Role.crm_manager)  # reassign, and act on any review
REPORT = (Role.admin, Role.management, Role.crm_manager, Role.postsales_exec, Role.auditor)
Viewer = Annotated[User, Depends(require_role(*VIEWERS))]
Recorder = Annotated[User, Depends(require_role(*RECORDERS))]
Staff = Annotated[User, Depends(require_role(*VIEWERS))]
ReportViewer = Annotated[User, Depends(require_role(*REPORT))]
Short = Annotated[PlainText, StringConstraints(max_length=2000)]


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: Literal[
        "agreement_registered",
        "complaint_closed",
        "defect_closed",
        "inspection",
        "possession",
        "other",
    ]
    department: Literal["crm", "finance", "legal", "projects", "after_sales"]
    about: Annotated[PlainText, StringConstraints(min_length=3, max_length=300)]


class AnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: Annotated[int, Field(ge=1, le=5)]
    comments: Short | None = None
    unresolved: bool = False
    unresolved_detail: Short | None = None


class StaffAnswerIn(AnswerIn):
    channel: Literal["phone", "visit", "email"]


class ActionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    corrective_action: Annotated[PlainText, StringConstraints(min_length=5, max_length=2000)]
    action_owner_id: int
    action_due: date


class CloseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[PlainText, StringConstraints(min_length=5, max_length=2000)]


class OwnerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_id: int


def check_answer(body: AnswerIn) -> None:
    if body.unresolved and not (body.unresolved_detail or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Say what is still unresolved")


async def _case(db, case_id: int) -> PostSalesCase:
    case = await db.get(PostSalesCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Case not found")
    return case


async def _get(db, case_id: int, fid: int) -> CustomerFeedback:
    fb = await db.get(CustomerFeedback, fid, with_for_update=True)
    if fb is None or fb.case_id != case_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Feedback not found")
    return fb


def _audit(db, user, request, action: str, fb: CustomerFeedback, **extra) -> None:
    log_audit(
        db,
        action=f"feedback.{action}",
        entity_type="postsales_case",
        entity_id=fb.case_id,
        actor=user,
        details={"number": fb.number, **extra},
        request=request,
    )


def may_review(fb: CustomerFeedback, user: User) -> bool:
    return fb.review_status in ("open", "action") and (
        user.role in MANAGERS or user.id in (fb.review_owner_id, fb.action_owner_id)
    )


async def staff_options(db) -> list[dict]:
    roles = (
        Role.admin,
        Role.crm_manager,
        Role.postsales_exec,
        Role.finance,
        Role.legal,
        Role.project_manager,
        Role.site,
        Role.service,
        Role.after_sales,
    )
    return [
        {"id": u.id, "name": u.full_name, "role": u.role.value}
        for u in await db.scalars(
            select(User)
            .where(User.is_active.is_(True), User.role.in_(roles))
            .order_by(User.full_name)
        )
    ]


def row(fb: CustomerFeedback, names: dict[int, str], user: User, today: date) -> dict:
    return {
        "id": fb.id,
        "number": fb.number,
        "event": fb.event,
        "event_label": EVENTS[fb.event],
        "ref": fb.ref,
        "about": fb.about,
        "department": fb.department,
        "department_label": DEPARTMENTS[fb.department],
        "requested_at": fb.requested_at,
        "requested_by": names.get(fb.requested_by_id) if fb.requested_by_id else "Automatic",
        "rating": fb.rating,
        "comments": fb.comments,
        "unresolved": fb.unresolved,
        "unresolved_detail": fb.unresolved_detail,
        "responded_at": fb.responded_at,
        "response_channel": fb.response_channel,
        "recorded_by": names.get(fb.recorded_by_id),
        "repeat_complaints": fb.repeat_complaints,
        "negative": fb.negative,
        "review_status": fb.review_status,
        "review_owner": names.get(fb.review_owner_id),
        "review_owner_id": fb.review_owner_id,
        "review_due": fb.review_due,
        "review_overdue": fb.review_status in ("open", "action")
        and fb.review_due is not None
        and fb.review_due < today,
        "corrective_action": fb.corrective_action,
        "action_owner": names.get(fb.action_owner_id),
        "action_due": fb.action_due,
        "closed_at": fb.closed_at,
        "closed_by": names.get(fb.closed_by_id),
        "closure_note": fb.closure_note,
        "history": fb.history,
        "can_record": user.role in RECORDERS and fb.responded_at is None,
        "can_act": may_review(fb, user),
        "can_close": may_review(fb, user) and bool(fb.corrective_action),
        "can_reassign": fb.review_status in ("open", "action") and user.role in MANAGERS,
    }


async def state(db, case: PostSalesCase, user: User) -> dict:
    items = list(
        await db.scalars(
            select(CustomerFeedback)
            .where(CustomerFeedback.case_id == case.id)
            .order_by(CustomerFeedback.id.desc())
        )
    )
    ids = {
        i
        for f in items
        for i in (
            f.requested_by_id,
            f.recorded_by_id,
            f.review_owner_id,
            f.action_owner_id,
            f.closed_by_id,
        )
        if i
    }
    names = (
        {u.id: u.full_name for u in await db.scalars(select(User).where(User.id.in_(ids)))}
        if ids
        else {}
    )
    today = mis.today()
    reviewer = user.role in MANAGERS or any(may_review(f, user) for f in items)
    return {
        "items": [row(f, names, user, today) for f in items],
        "events": [{"key": k, "label": v} for k, v in EVENTS.items()],
        "departments": [{"key": k, "label": v} for k, v in DEPARTMENTS.items()],
        "can_request": user.role in RECORDERS,
        "staff": await staff_options(db) if reviewer else [],
        "today": today,
    }


@router.get("")
async def case_feedback(case_id: int, user: Viewer, db: DbSession) -> dict:
    return await state(db, await _case(db, case_id), user)


@router.post("", status_code=status.HTTP_201_CREATED)
async def ask(case_id: int, body: AskIn, request: Request, user: Recorder, db: DbSession) -> dict:
    """Ask for feedback by hand (for an event the CRM doesn't trigger by itself, or again under a new reference)."""
    case = await _case(db, case_id)
    n = await db.scalar(
        select(CustomerFeedback.id)
        .where(CustomerFeedback.case_id == case.id)
        .order_by(CustomerFeedback.id.desc())
        .limit(1)
    )
    fb = await svc.request(
        db, case, body.event, f"MAN-{(n or 0) + 1}", body.department, body.about, by=user
    )
    _audit(db, user, request, "requested", fb)
    await db.commit()
    return await state(db, case, user)


@router.post("/{fid}/response")
async def record_response(
    case_id: int, fid: int, body: StaffAnswerIn, request: Request, user: Recorder, db: DbSession
) -> dict:
    """An answer the customer gave by phone, in person or by email."""
    case = await _case(db, case_id)
    fb = await _get(db, case_id, fid)
    if fb.responded_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{fb.number} has already been answered")
    check_answer(body)
    await svc.respond(
        db,
        fb,
        case,
        rating=body.rating,
        comments=body.comments,
        unresolved=body.unresolved,
        detail=body.unresolved_detail,
        channel=body.channel,
        by=user,
        by_label=f"{user.full_name} (customer by {body.channel})",
    )
    _audit(db, user, request, "answered", fb, rating=body.rating, unresolved=body.unresolved)
    await db.commit()
    return await state(db, case, user)


@router.post("/{fid}/action")
async def corrective_action(
    case_id: int, fid: int, body: ActionIn, request: Request, user: Staff, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    fb = await _get(db, case_id, fid)
    if not may_review(fb, user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "The review owner or a CRM manager records the corrective action",
        )
    owner = await db.get(User, body.action_owner_id)
    if owner is None or not owner.is_active:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose an active person to own the action"
        )
    if body.action_due < mis.today():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "The action's due date can't be in the past"
        )
    fb.corrective_action, fb.action_owner_id, fb.action_due, fb.review_status = (
        body.corrective_action,
        owner.id,
        body.action_due,
        "action",
    )
    svc.event(
        fb,
        "corrective action",
        user.full_name,
        f"{body.corrective_action} (owner {owner.full_name}, by {body.action_due:%d %b %Y})",
    )
    if owner.id != user.id:
        from app.services.notifications import notify

        notify(
            db,
            user_id=owner.id,
            type="feedback_action",
            title=f"Corrective action for {fb.number}",
            body=f"{body.corrective_action[:120]} · by {body.action_due:%d %b}",
            link=f"/post-sales/{case.id}?tab=feedback",
        )
    _audit(db, user, request, "action", fb, owner=owner.id)
    await db.commit()
    return await state(db, case, user)


@router.post("/{fid}/close")
async def close_review(
    case_id: int, fid: int, body: CloseIn, request: Request, user: Staff, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    fb = await _get(db, case_id, fid)
    if not may_review(fb, user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "The review owner or a CRM manager closes the review"
        )
    if not fb.corrective_action:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Record the corrective action before closing the review",
        )
    fb.review_status, fb.closed_at, fb.closed_by_id, fb.closure_note = (
        "closed",
        datetime.now(UTC),
        user.id,
        body.note,
    )
    svc.event(fb, "review closed", user.full_name, body.note)
    await svc.complete_task(db, fb, user, f"Review closed: {body.note}")
    _audit(db, user, request, "closed", fb)
    await db.commit()
    return await state(db, case, user)


@router.post("/{fid}/owner")
async def reassign(
    case_id: int,
    fid: int,
    body: OwnerIn,
    request: Request,
    user: Annotated[User, Depends(require_role(*MANAGERS))],
    db: DbSession,
) -> dict:
    case = await _case(db, case_id)
    fb = await _get(db, case_id, fid)
    if fb.review_status not in ("open", "action"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Only an open review can be reassigned")
    owner = await db.get(User, body.owner_id)
    if owner is None or not owner.is_active:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose an active person")
    fb.review_owner_id = owner.id
    if fb.review_task_id:
        from app.models.task import FollowUpTask

        task = await db.get(FollowUpTask, fb.review_task_id)
        if task is not None:
            task.assigned_to_id = owner.id
    svc.event(fb, "review reassigned", user.full_name, owner.full_name)
    _audit(db, user, request, "reassigned", fb, owner=owner.id)
    await db.commit()
    return await state(db, case, user)


@report_router.get("")
async def satisfaction(user: ReportViewer, db: DbSession, project_id: int | None = None) -> dict:
    """Satisfaction by department, project and event, with the reviews still open."""
    from app.models.booking import Booking

    q = (
        select(CustomerFeedback, Booking.project_id, Project.name)
        .join(PostSalesCase, PostSalesCase.id == CustomerFeedback.case_id)
        .join(Booking, Booking.id == PostSalesCase.booking_id)
        .join(Project, Project.id == Booking.project_id)
    )
    if project_id:
        q = q.where(Booking.project_id == project_id)
    rows = (await db.execute(q)).all()
    today = mis.today()

    def block(fs: list[CustomerFeedback]) -> dict:
        answered = [f for f in fs if f.responded_at]
        ratings = [f.rating for f in answered if f.rating]
        reviews = [f for f in fs if f.review_status]
        return {
            "requests": len(fs),
            "responses": len(answered),
            "response_rate": round(100 * len(answered) / len(fs)) if fs else None,
            "avg_rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
            "distribution": {str(k): ratings.count(k) for k in range(1, 6)},
            "negative": sum(1 for f in answered if f.negative),
            "unresolved": sum(1 for f in answered if f.unresolved),
            "repeat_complainants": len(
                {f.case_id for f in answered if (f.repeat_complaints or 0) >= 2}
            ),
            "reviews_open": sum(1 for f in reviews if f.review_status != "closed"),
            "reviews_overdue": sum(
                1
                for f in reviews
                if f.review_status != "closed" and f.review_due and f.review_due < today
            ),
            "actions_closed": sum(1 for f in reviews if f.review_status == "closed"),
        }

    def group(key) -> list[dict]:
        out: dict[str, list] = {}
        labels: dict[str, str] = {}
        for f, pid, pname in rows:
            k, label = key(f, pid, pname)
            out.setdefault(k, []).append(f)
            labels[k] = label
        return sorted(
            ({"key": k, "label": labels[k], **block(v)} for k, v in out.items()),
            key=lambda r: r["label"],
        )

    open_reviews = [(f, pname) for f, _, pname in rows if f.review_status in ("open", "action")]
    ids = {f.review_owner_id for f, _ in open_reviews if f.review_owner_id} | {
        f.action_owner_id for f, _ in open_reviews if f.action_owner_id
    }
    names = (
        {u.id: u.full_name for u in await db.scalars(select(User).where(User.id.in_(ids)))}
        if ids
        else {}
    )
    cases = (
        {
            c.id: c
            for c in await db.scalars(
                select(PostSalesCase).where(
                    PostSalesCase.id.in_({f.case_id for f, _ in open_reviews})
                )
            )
        }
        if open_reviews
        else {}
    )
    return {
        "as_of": today,
        "overall": block([f for f, _, _ in rows]),
        "by_department": group(lambda f, pid, pn: (f.department, DEPARTMENTS[f.department])),
        "by_project": group(lambda f, pid, pn: (str(pid), pn)),
        "by_event": group(lambda f, pid, pn: (f.event, EVENTS[f.event])),
        "open_reviews": sorted(
            (
                {
                    "number": f.number,
                    "case_id": f.case_id,
                    "customer": svc.customer_name(cases[f.case_id]),
                    "project": pname,
                    "event_label": EVENTS[f.event],
                    "department_label": DEPARTMENTS[f.department],
                    "rating": f.rating,
                    "unresolved": f.unresolved,
                    "status": "Action in progress" if f.review_status == "action" else "To review",
                    "owner": names.get(f.action_owner_id or f.review_owner_id),
                    "due": f.action_due or f.review_due,
                    "overdue": bool(
                        (f.action_due or f.review_due) and (f.action_due or f.review_due) < today
                    ),
                }
                for f, pname in open_reviews
            ),
            key=lambda r: (str(r["due"]), r["number"]),
        ),
        "projects": [
            {"id": p.id, "name": p.name}
            for p in await db.scalars(select(Project).order_by(Project.name))
        ],
    }
