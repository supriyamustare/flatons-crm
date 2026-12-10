"""Demand follow-up mails: sent by staff (the button) or automatically on the demand's timeline (daily job)."""

from datetime import date, timedelta, timezone

from sqlalchemy import select

from app.models.comms import CommMessage, CommTemplate
from app.models.demand import Demand
from app.models.demand_followup import DemandFollowUp
from app.models.postsales import PostSalesCase
from app.services import comms

IST = timezone(timedelta(hours=5, minutes=30))
# The days these go out come from the project's reminder schedule (services/reminders.py).


class TemplateMissing(Exception):
    pass


def status_text(left: int) -> str:
    if left > 0:
        return f"{left} day{'s' if left != 1 else ''} remaining"
    if left == 0:
        return "due today"
    return f"overdue by {-left} day{'s' if left != -1 else ''}"


async def template_approved(db) -> bool:
    return bool(
        await db.scalar(
            select(CommTemplate.id).where(
                CommTemplate.event == "demand_follow_up", CommTemplate.status == "approved"
            )
        )
    )


async def emit(
    db, case: PostSalesCase, d: Demand, outstanding: int, today: date, ref: str
) -> tuple[CommMessage | None, dict]:
    """Queue the follow-up mail. Returns (message or None if already sent for this ref, timeline facts)."""
    if not await template_approved(db):
        raise TemplateMissing
    issued_on = d.issued_at.astimezone(IST).date()
    passed, left = (today - issued_on).days, (d.due_date - today).days
    facts = {"issued_on": issued_on, "passed": passed, "left": left, "status": status_text(left)}
    msgs = await comms.emit(
        db,
        "demand_follow_up",
        case,
        {
            "stage": d.stage_name,
            "amount": outstanding,
            "demand_date": issued_on.strftime("%d %b %Y"),
            "today": today.strftime("%d %b %Y"),
            "days_passed": passed,
            "days_status": facts["status"],
            "due_date": d.due_date.strftime("%d %b %Y"),
        },
        ref,
    )
    return next((x for x in msgs if x.channel == "email"), None), facts


async def auto(
    db, case: PostSalesCase, d: Demand, outstanding: int, today: date, step: int | None = None
) -> str | None:
    """The daily job's automatic follow-up for one demand on a timeline day. Returns a note for the staff reminder."""
    if d.issued_at is None:
        return None
    try:
        m, facts = await emit(
            db,
            case,
            d,
            outstanding,
            today,
            f"{d.id}:auto{step if step is not None else (today - d.due_date).days}",
        )
    except TemplateMissing:
        return "Automatic follow-up mails are off until the “Demand follow-up” email template is approved under Communications."
    if m is None:
        return None  # already sent today
    if m.status == "skipped":
        return f"The automatic follow-up mail wasn't sent: {m.reason}."
    db.add(
        DemandFollowUp(
            demand_id=d.id,
            sent_by_id=None,
            days_passed=facts["passed"],
            days_left=facts["left"],
            message_id=m.id,
        )
    )
    from app.services import postsales as cases

    cases.event(
        db,
        case,
        "demand_follow_up",
        None,
        {
            "demand": f"DMD-{d.id:05d}",
            "automatic": True,
            "days_passed": facts["passed"],
            "days_left": facts["left"],
        },
    )
    return f"Follow-up mail sent to the customer automatically ({facts['passed']} days since the demand, {facts['status']})."
