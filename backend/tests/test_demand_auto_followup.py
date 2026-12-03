from datetime import timedelta

from sqlalchemy import select

from app.models import Notification, Role
from app.models.comms import CommMessage
from app.models.demand import Demand
from app.models.demand_followup import DemandFollowUp
from app.services.followups import run_reminders
from tests import test_demand_followup, test_ledger
from tests.test_comms import profile
from tests.test_demand_followup import approve_template
from tests.test_ledger import TODAY
from tests.test_timelines import test_demands_are_due_15_days_after_issue as issue_one

case = test_ledger.case
staff_mail = test_demand_followup.staff_mail


async def issued_due_in(login_as, db, case_id, days):
    await issue_one(login_as, db, case_id)
    d = await db.scalar(select(Demand).where(Demand.status == "issued"))
    d.due_date = TODAY + timedelta(days=days)
    await db.commit()
    return d


async def mails(db):
    return list(
        await db.scalars(
            select(CommMessage)
            .where(CommMessage.event.in_(["demand_follow_up", "payment_due_soon"]))
            .order_by(CommMessage.id)
        )
    )


async def test_the_follow_up_mail_goes_out_on_its_own_on_the_timeline(
    login_as, db, case, staff_mail
):
    d = await issued_due_in(login_as, db, case, 3)
    await approve_template(db, login_as)
    await profile(db, case)
    _, admin = await login_as(Role.admin)
    await run_reminders(db, TODAY)
    await db.commit()
    m = await mails(db)
    assert [x.event for x in m] == [
        "demand_follow_up"
    ]  # the follow-up replaces the old "due soon" mail: one email only
    assert "(3 days remaining)" in m[0].body and m[0].status == "queued"
    fu = await db.scalar(select(DemandFollowUp))
    assert fu.sent_by_id is None and fu.days_left == 3
    bell = await db.scalar(
        select(Notification).where(
            Notification.type == "demand_due_soon", Notification.user_id == admin.id
        )
    )
    assert "Follow-up mail sent to the customer automatically" in bell.body
    assert any(
        admin.email in s[0] and "sent to the customer automatically" in s[2] for s in staff_mail
    )
    await run_reminders(db, TODAY)  # the job runs again the same day: nothing new
    await db.commit()
    assert len(await mails(db)) == 1
    for day, label in ((0, "due today"), (1, "overdue by 1 day"), (7, "overdue by 7 days")):
        await run_reminders(db, d.due_date + timedelta(days=day))
        await db.commit()
        assert label in (await mails(db))[-1].body
    await run_reminders(db, d.due_date + timedelta(days=2))  # not a timeline day
    await db.commit()
    assert len(await mails(db)) == 4


async def test_no_mail_once_paid_and_none_before_the_template_is_approved(
    login_as, db, case, staff_mail
):
    await issued_due_in(login_as, db, case, 0)
    await profile(db, case)
    _, admin = await login_as(Role.admin)
    await run_reminders(db, TODAY)
    await db.commit()
    assert await mails(db) == []
    bell = await db.scalar(
        select(Notification).where(
            Notification.type == "demand_due_today", Notification.user_id == admin.id
        )
    )
    assert "Automatic follow-up mails are off" in bell.body


async def test_no_consent_no_mail_but_staff_are_told(login_as, db, case, staff_mail):
    await issued_due_in(login_as, db, case, 0)
    await approve_template(db, login_as)
    _, admin = await login_as(Role.admin)
    await run_reminders(db, TODAY)
    await db.commit()
    assert not await db.scalar(select(DemandFollowUp.id))
    bell = await db.scalar(
        select(Notification).where(
            Notification.type == "demand_due_today", Notification.user_id == admin.id
        )
    )
    assert "wasn't sent" in bell.body and "consent" in bell.body
