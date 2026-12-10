"""Promises to pay and the daily payment reminders.

A promise is **kept** when confirmed receipts recorded after the promise was made, and dated no later than the
promise date, add up to the promised amount; **broken** once the promise date has passed without that; **open** until then.

Daily reminders (run at 09:00 India time) go to the case owner, or to CRM managers if the case has no owner:
issued demands due in 3 days or today, and overdue by 1, 7, 15 and 30 days (CRM managers too from 15 days);
broken promises (owner and CRM managers, once); follow-ups due today (whoever logged it, or the owner)."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.demand import Demand, DemandStatus
from app.models.followup import FollowUpOutcome, PaymentFollowUp
from app.models.ledger import Ledger
from app.models.notification import Notification
from app.models.payment import Receipt, ReceiptStatus
from app.models.postsales import PostSalesCase
from app.models.user import Role, User
from app.services import postsales as cases
from app.services.notifications import notify


def promise_status(fu: PaymentFollowUp, receipts: list[Receipt], today: date) -> str | None:
    if fu.outcome != FollowUpOutcome.promised:
        return None
    paid = sum(
        r.amount
        for r in receipts
        if r.status == ReceiptStatus.confirmed
        and r.received_on <= fu.promise_date
        # only money recorded after the promise was made counts towards keeping it
        and (fu.created_at is None or r.created_at >= fu.created_at)
    )
    if paid >= fu.promise_amount:
        return "kept"
    return "broken" if fu.promise_date < today else "open"


async def _crm_managers(db: AsyncSession) -> list[int]:
    return list(
        await db.scalars(
            select(User.id).where(User.is_active.is_(True), User.role == Role.crm_manager)
        )
    )


async def _send(
    db: AsyncSession,
    sent: set,
    user_ids,
    *,
    type: str,
    title: str,
    body: str,
    link: str,
    today: date,
) -> int:
    """Notify each user once for the same message within 20 hours (safe if the job runs twice)."""
    n = 0
    start = datetime.now(UTC) - timedelta(
        hours=20
    )  # a second run the same morning sends nothing; tomorrow's run still does
    for uid in {u for u in user_ids if u}:
        key = (uid, type, link, title)
        if key in sent:
            continue
        sent.add(key)
        if await db.scalar(
            select(Notification.id).where(
                Notification.user_id == uid,
                Notification.type == type,
                Notification.link == link,
                Notification.title == title,
                Notification.created_at >= start,
            )
        ):
            continue
        notify(db, user_id=uid, type=type, title=title, body=body, link=link)
        n += 1
    return n


async def _step_task(
    db, case, d, code: str, name: str, unpaid: int, st: dict, crm: list[int]
) -> str:
    """A follow-up task for the case's CRM on a schedule step (once per demand and step)."""
    from app.models.task import FollowUpTask, TaskStatus, TaskType
    from app.services import mis
    from app.services.comms import money

    marker = f"[{code} · {st['days']} days]"
    if await db.scalar(
        select(FollowUpTask.id).where(
            FollowUpTask.lead_id == case.booking.lead_id, FollowUpTask.notes.startswith(marker)
        )
    ):
        return ""
    owner = case.owner_id or (crm[0] if crm else None)
    if owner is None:
        return ""
    db.add(
        FollowUpTask(
            lead_id=case.booking.lead_id,
            assigned_to_id=owner,
            task_type=TaskType.call,
            due_at=datetime.combine(mis.today(), datetime.min.time(), tzinfo=mis.IST)
            + timedelta(hours=18),
            status=TaskStatus.pending,
            notes=f"{marker} Call {name} about {d.stage_name}: Rs {money(unpaid)} overdue since {d.due_date:%d %b %Y}. "
            "Log the call under the case's Follow-ups.",
        )
    )
    return "A follow-up call task was created for the CRM."


async def run_reminders(db: AsyncSession, today: date) -> dict:
    counts = {
        "due_soon": 0,
        "due_today": 0,
        "overdue": 0,
        "broken_promises": 0,
        "follow_ups_due": 0,
    }
    sent: set = set()
    crm = await _crm_managers(db)
    from app.models.user import Role, User
    from app.services.comms import full_link, money, queue_staff_email

    admin_users = list(
        await db.scalars(select(User).where(User.is_active.is_(True), User.role == Role.admin))
    )
    admins = [u.id for u in admin_users]

    async def to_admins(
        **kw,
    ) -> int:  # admins follow every customer's demand timeline: bell and email
        n = await _send(db, sent, admins, today=today, **kw)
        if n:
            queue_staff_email(
                [u.email for u in admin_users],
                kw["title"],
                kw["body"] + f"\n\nOpen the case: {full_link(kw['link'])}",
            )
        return n

    issued = list(await db.scalars(select(Demand).where(Demand.status == DemandStatus.issued)))
    from app.services import business_calendar as bcal
    from app.services import comms as comms_svc
    from app.services import demand_followup as dfu
    from app.services.demands import outstanding
    from app.services.reminders import schedule_for

    calendars: dict[int, bcal.Calendar] = {}
    role_ids: dict[tuple, list[int]] = {}

    async def users_with(*roles: Role) -> list[int]:
        if roles not in role_ids:
            role_ids[roles] = list(
                await db.scalars(
                    select(User.id).where(User.is_active.is_(True), User.role.in_(roles))
                )
            )
        return role_ids[roles]

    escalate_to = {
        "none": (),
        "supervisor": (Role.crm_manager,),
        "manager": (Role.crm_manager, Role.finance_approver),
        "management": (Role.management, Role.legal),
    }
    for d in issued:
        case = await db.get(PostSalesCase, d.case_id)
        ledger = await db.scalar(select(Ledger).where(Ledger.case_id == d.case_id))
        if case is None or ledger is None or d.due_date is None:
            continue
        project = case.booking.project
        cal = calendars.get(project.id)
        if cal is None:
            cal = calendars[project.id] = await bcal.load(db, project.id, today, today)
        if not cal.working(today):
            continue  # nothing goes out on a holiday; today's steps go out on the next working day
        previous = cal.previous_working(today)
        # the steps that fall today, or on the non-working days since the last working day
        steps = [
            st
            for st in schedule_for(project)
            if d.due_date + timedelta(days=st["days"]) <= today
            and (
                previous is None
                and d.due_date + timedelta(days=st["days"]) == today
                or previous is not None
                and d.due_date + timedelta(days=st["days"]) > previous
            )
        ]
        if not steps:
            continue
        receipts = list(await db.scalars(select(Receipt).where(Receipt.case_id == d.case_id)))
        unpaid = outstanding(ledger, receipts, d)
        if unpaid <= 0:
            continue
        who = [case.owner_id] if case.owner_id else crm
        name, link, code = (
            (case.booking.customer_name or case.booking.lead.name),
            f"/post-sales/{case.id}?tab=demands",
            f"DMD-{d.id:05d}",
        )
        for st in steps:
            days = st["days"]
            note = (
                await dfu.auto(db, case, d, unpaid, today, step=days)
                if st.get("customer")
                else None
            )
            if (
                st.get("customer")
                and days < 0
                and not (note or "").startswith("Follow-up mail sent")
            ):
                await comms_svc.emit(  # one customer email that day
                    db,
                    "payment_due_soon",
                    case,
                    {
                        "stage": d.stage_name,
                        "amount": unpaid,
                        "due_date": d.due_date.strftime("%d %b %Y"),
                    },
                    f"{d.id}:due{-days}",
                )
            if st.get("task"):
                note = (
                    (note or "") + " " + await _step_task(db, case, d, code, name, unpaid, st, crm)
                ).strip()
            extra = f" {note}" if note else ""
            step_label = f" ({st['label']})" if st.get("label") else ""
            targets = who + await users_with(*escalate_to.get(st.get("escalate", "none"), ()))
            if days < 0:
                kind, key, title = (
                    "demand_due_soon",
                    "due_soon",
                    f"Payment due in {-days} day{'s' if days != -1 else ''}: {name}",
                )
                body = f"{code} {d.stage_name}: Rs {money(unpaid)} due {d.due_date.isoformat()}"
            elif days == 0:
                kind, key, title = "demand_due_today", "due_today", f"Payment due today: {name}"
                body = f"{code} {d.stage_name}: Rs {money(unpaid)}"
            else:
                kind, key, title = (
                    "demand_overdue",
                    "overdue",
                    f"Overdue {days} day{'s' if days > 1 else ''}: {name}",
                )
                body = f"{code} {d.stage_name}: Rs {money(unpaid)} was due {d.due_date.isoformat()}"
            counts[key] += await _send(
                db,
                sent,
                targets,
                type=kind,
                title=title,
                body=body + step_label + extra,
                link=link,
                today=today,
            )
            await to_admins(type=kind, title=title, body=body + step_label + extra, link=link)
    # Broken promises (once each) and follow-ups due today
    for fu in await db.scalars(
        select(PaymentFollowUp).where(
            PaymentFollowUp.outcome == FollowUpOutcome.promised,
            PaymentFollowUp.promise_date < today,
            PaymentFollowUp.broken_notified_at.is_(None),
        )
    ):
        receipts = list(await db.scalars(select(Receipt).where(Receipt.case_id == fu.case_id)))
        status = promise_status(fu, receipts, today)
        case = await db.get(PostSalesCase, fu.case_id)
        if status == "broken" and case is not None:
            counts["broken_promises"] += await _send(
                db,
                sent,
                [case.owner_id, fu.by_id, *crm],
                type="promise_broken",
                title=f"Promise to pay broken: {(case.booking.customer_name or case.booking.lead.name)}",
                body=f"Rs {fu.promise_amount:,} was promised by {fu.promise_date.isoformat()}",
                link=f"/post-sales/{case.id}?tab=followups",
                today=today,
            )
            fu.broken_notified_at = datetime.now(UTC)
            cases.event(
                db,
                case,
                "promise_broken",
                None,
                {"amount": fu.promise_amount, "promise_date": fu.promise_date.isoformat()},
            )
        elif status == "kept":
            fu.broken_notified_at = datetime.now(UTC)  # settled; nothing more to check
    for fu in await db.scalars(
        select(PaymentFollowUp).where(PaymentFollowUp.next_follow_up_on == today)
    ):
        case = await db.get(PostSalesCase, fu.case_id)
        if case is not None:
            counts["follow_ups_due"] += await _send(
                db,
                sent,
                [fu.by_id or case.owner_id],
                type="payment_follow_up_due",
                title=f"Follow up today: {(case.booking.customer_name or case.booking.lead.name)}",
                body=(fu.note or "")[:200],
                link=f"/post-sales/{case.id}?tab=followups",
                today=today,
            )
    from app.services.loans import run_loan_reminders

    async def send(user_ids, *, type: str, title: str, body: str, link: str) -> int:
        return await _send(
            db, sent, user_ids, type=type, title=title, body=body, link=link, today=today
        )

    counts |= await run_loan_reminders(db, today, send)
    from app.services.appointments import run_appointment_reminders

    counts |= await run_appointment_reminders(db, today, send)
    from app.services.possession import run_snag_reminders

    counts |= await run_snag_reminders(db, today, send)
    counts |= await run_lead_conversion_alerts(db, today, send)
    from app.api.aftersales import run_defect_reminders

    counts |= await run_defect_reminders(db, today, send)
    return counts


async def run_lead_conversion_alerts(db, today, send) -> dict:
    """Once per lead: tell the owner (or managers, if unassigned) when an open lead passes its 30 days without a booking.
    Only leads that crossed in the last 3 days, so switching this on doesn't flood everyone with old leads."""
    from datetime import datetime, time, timedelta, timezone

    from sqlalchemy import select

    from app.models.lead import Lead
    from app.models.notification import Notification
    from app.models.user import Role, User
    from app.schemas.lead import CLOSED_STATUSES, CONVERSION_DAYS

    ist = timezone(timedelta(hours=5, minutes=30))
    newest = datetime.combine(
        today - timedelta(days=CONVERSION_DAYS), time.min, ist
    )  # created before this: past 30 days
    oldest = newest - timedelta(days=3)
    managers = list(
        await db.scalars(select(User.id).where(User.is_active.is_(True), User.role == Role.manager))
    )
    n = 0
    for lead in await db.scalars(
        select(Lead).where(
            Lead.status.notin_(CLOSED_STATUSES), Lead.created_at < newest, Lead.created_at >= oldest
        )
    ):
        link = f"/leads/{lead.id}"
        if await db.scalar(
            select(Notification.id).where(
                Notification.type == "lead_over_30_days", Notification.link == link
            )
        ):
            continue
        n += await send(
            [lead.assigned_to_id] if lead.assigned_to_id else managers,
            type="lead_over_30_days",
            title=f"Lead over 30 days without a booking: {lead.name}",
            body=f"{lead.lead_code} was created {lead.created_at.astimezone(ist):%d %b}",
            link=link,
        )
    return {"leads_over_30_days": n}
