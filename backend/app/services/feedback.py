"""Customer feedback: asking after an event, recording the answer, and opening a review when it's negative."""

from datetime import UTC, datetime, time, timedelta

from sqlalchemy import func, select

from app.models.aftersales import Defect
from app.models.feedback import DEPARTMENTS, EVENTS, CustomerFeedback
from app.models.postsales import PostSalesCase
from app.models.task import FollowUpTask, TaskStatus, TaskType
from app.models.ticket import Ticket
from app.models.user import Role, User
from app.services import comms, mis
from app.services.notifications import notify

REVIEW_DAYS = 2  # a negative response is reviewed within this many days
RECURRENCE_DAYS = 180


def event(fb: CustomerFeedback, action: str, by: str, note: str | None = None) -> None:
    fb.history = [
        *(fb.history or []),
        {"at": datetime.now(UTC).isoformat(), "by": by, "action": action, "note": note},
    ]


def customer_name(case: PostSalesCase) -> str:
    return case.booking.customer_name or case.booking.lead.name


async def request(
    db,
    case: PostSalesCase,
    kind: str,
    ref: str,
    department: str,
    about: str,
    *,
    by: User | None = None,
    answer: tuple[int, str | None] | None = None,
) -> CustomerFeedback | None:
    """Asks the customer for feedback on an event, once per event. `answer` = (rating, comment) when the customer
    already rated it (a ticket's satisfaction score), so nothing is sent. Returns None if it was already asked."""
    assert kind in EVENTS and department in DEPARTMENTS
    if await db.scalar(
        select(CustomerFeedback.id).where(
            CustomerFeedback.case_id == case.id,
            CustomerFeedback.event == kind,
            CustomerFeedback.ref == ref,
        )
    ):
        return None
    fb = CustomerFeedback(
        case_id=case.id,
        event=kind,
        ref=ref,
        about=about,
        department=department,
        requested_by_id=by.id if by else None,
        history=[],
    )
    db.add(fb)
    await db.flush()
    event(fb, "requested", by.full_name if by else "CRM (automatic)", about)
    if answer is not None:
        await respond(
            db,
            fb,
            case,
            rating=answer[0],
            comments=answer[1],
            unresolved=False,
            detail=None,
            channel="ticket",
            by=None,
            by_label="Customer (when confirming the resolution)",
        )
    else:
        await comms.emit(db, "feedback_request", case, {"about": about}, ref=f"FB-{fb.id}")
    return fb


async def repeat_complaints(db, case_id: int, ref: str) -> int:
    since = datetime.now(UTC) - timedelta(days=RECURRENCE_DAYS)
    tickets = await db.scalar(
        select(func.count(Ticket.id)).where(Ticket.case_id == case_id, Ticket.created_at >= since)
    )
    defects = await db.scalar(
        select(func.count(Defect.id)).where(Defect.case_id == case_id, Defect.created_at >= since)
    )
    own = 1 if ref.startswith(("TKT-", "DEF-")) else 0  # the complaint this feedback is about
    return max(0, (tickets or 0) + (defects or 0) - own)


async def respond(
    db,
    fb: CustomerFeedback,
    case: PostSalesCase,
    *,
    rating: int,
    comments: str | None,
    unresolved: bool,
    detail: str | None,
    channel: str,
    by: User | None,
    by_label: str,
) -> None:
    fb.rating, fb.comments, fb.unresolved, fb.unresolved_detail = (
        rating,
        comments,
        unresolved,
        detail if unresolved else None,
    )
    fb.responded_at, fb.response_channel, fb.recorded_by_id = (
        datetime.now(UTC),
        channel,
        by.id if by else None,
    )
    fb.repeat_complaints = await repeat_complaints(db, case.id, fb.ref)
    event(
        fb,
        "answered",
        by_label,
        f"{rating}/5"
        + (" · still unresolved" if unresolved else "")
        + (f": {comments}" if comments else ""),
    )
    if fb.negative:
        await open_review(db, fb, case)


async def open_review(db, fb: CustomerFeedback, case: PostSalesCase) -> None:
    managers = list(
        await db.scalars(
            select(User.id)
            .where(User.is_active.is_(True), User.role == Role.crm_manager)
            .order_by(User.id)
        )
    )
    owner = case.owner_id or (managers[0] if managers else None)
    due = mis.today() + timedelta(days=REVIEW_DAYS)
    fb.review_status, fb.review_owner_id, fb.review_due = "open", owner, due
    what = f"{fb.rating}/5" + (" with an unresolved issue" if fb.unresolved else "")
    if owner is not None:
        task = FollowUpTask(
            lead_id=case.booking.lead_id,
            assigned_to_id=owner,
            task_type=TaskType.other,
            due_at=datetime.combine(due, time(18, 0), tzinfo=mis.IST),
            status=TaskStatus.pending,
            notes=f"Review negative feedback {fb.number} ({EVENTS[fb.event]}, {what}) from {customer_name(case)}, case PSC-{case.id:05d}. Record the corrective action on the case's Feedback tab.",
        )
        db.add(task)
        await db.flush()
        fb.review_task_id = task.id
    for uid in {u for u in (owner, *managers) if u}:
        notify(
            db,
            user_id=uid,
            type="negative_feedback",
            title=f"Negative feedback {fb.number}: {customer_name(case)}",
            body=f"{EVENTS[fb.event]} · {what}. Review by {due:%d %b}.",
            link=f"/post-sales/{case.id}?tab=feedback",
        )
    event(fb, "review opened", "CRM (automatic)", f"Owner assigned; review by {due:%d %b %Y}")


async def complete_task(db, fb: CustomerFeedback, by: User, note: str) -> None:
    if fb.review_task_id is None:
        return
    task = await db.get(FollowUpTask, fb.review_task_id)
    if task is not None and task.status == TaskStatus.pending:
        task.status, task.completed_at, task.completed_by_id, task.completion_note = (
            TaskStatus.completed,
            datetime.now(UTC),
            by.id,
            note,
        )
