from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import Notification, Role
from app.models.comms import CommMessage, CommTemplate
from app.models.demand import Demand
from app.models.demand_followup import DemandFollowUp
from app.services import comms
from app.services.followups import run_reminders
from tests import test_ledger
from tests.test_comms import profile
from tests.test_ledger import TODAY
from tests.test_timelines import test_demands_are_due_15_days_after_issue as issue_one

case = test_ledger.case


@pytest.fixture
def staff_mail(monkeypatch):
    sent = []
    monkeypatch.setattr(
        comms,
        "queue_staff_email",
        lambda to, subject, body: sent.append((sorted(to), subject, body)),
    )
    return sent


async def approve_template(db, login_as):
    admin, _ = await login_as(Role.admin)
    tid = await db.scalar(
        select(CommTemplate.id).where(
            CommTemplate.event == "demand_follow_up", CommTemplate.status == "draft"
        )
    )
    if tid is None:  # the test database is built from the models, not the migration
        db.add(
            CommTemplate(
                event="demand_follow_up",
                channel="email",
                version=1,
                subject=comms.EVENTS["demand_follow_up"]["subject"],
                body=comms.EVENTS["demand_follow_up"]["email"],
                status="draft",
            )
        )
        await db.commit()
        tid = await db.scalar(
            select(CommTemplate.id).where(CommTemplate.event == "demand_follow_up")
        )
    r = await admin.post(f"/api/comms/templates/{tid}/approve")
    assert r.status_code == 200, r.text


async def test_follow_up_mail_with_the_demand_timeline(login_as, db, case, staff_mail):
    await issue_one(login_as, db, case)
    d = await db.scalar(select(Demand).where(Demand.status == "issued"))
    pse, me = await login_as(Role.postsales_exec)
    row = next(
        x
        for x in (await pse.get(f"/api/post-sales/cases/{case}/demands")).json()["demands"]
        if x["id"] == d.id
    )
    assert (row["issued_on"], row["days_passed"], row["period_days"], row["can_follow_up"]) == (
        TODAY.isoformat(),
        0,
        15,
        True,
    )
    url = f"/api/post-sales/cases/{case}/demands/{d.id}/follow-up"
    r = await pse.post(url)
    assert r.status_code == 422 and "Demand follow-up" in r.text  # template not approved yet
    await approve_template(db, login_as)
    r = await pse.post(url)
    assert r.status_code == 422 and "Not sent" in r.text and "consent" in r.text
    assert not await db.scalar(select(DemandFollowUp.id))  # nothing recorded
    await profile(db, case)
    r = await pse.post(url)
    assert r.status_code == 200, r.text
    row = next(x for x in r.json()["demands"] if x["id"] == d.id)
    assert (
        len(row["follow_ups"]) == 1
        and row["follow_ups"][0]["days_left"] == 15
        and row["follow_ups"][0]["status"] == "queued"
    )
    m = await db.scalar(select(CommMessage).where(CommMessage.event == "demand_follow_up"))
    for text in (
        f"Demand date: {TODAY:%d %b %Y}",
        f"Today: {TODAY:%d %b %Y}",
        "Days since the demand: 0",
        "(15 days remaining)",
    ):
        assert text in m.body, text
    admin_bells = list(
        await db.scalars(select(Notification).where(Notification.type == "demand_follow_up"))
    )
    assert admin_bells and all(
        n.user_id != me.id for n in admin_bells
    )  # admins and the owner, not the sender
    assert (
        staff_mail
        and staff_mail[0][1].startswith("Follow-up sent:")
        and "15 days remaining" in staff_mail[0][2]
    )
    assert (
        await pse.post(url)
    ).status_code == 200  # a second follow-up is a new mail, not a duplicate
    assert len(list(await db.scalars(select(DemandFollowUp)))) == 2
    site, _ = await login_as(Role.site)
    assert (await site.post(url)).status_code == 403


async def test_admins_follow_the_daily_demand_timeline(login_as, db, case, staff_mail):
    await issue_one(login_as, db, case)
    d = await db.scalar(select(Demand).where(Demand.status == "issued"))
    d.due_date = TODAY + timedelta(days=3)
    await db.commit()
    _, admin = await login_as(Role.admin)
    await run_reminders(db, TODAY)
    await db.commit()
    assert await db.scalar(
        select(Notification.id).where(
            Notification.type == "demand_due_soon", Notification.user_id == admin.id
        )
    )
    assert any(s[1].startswith("Payment due in 3 days") and admin.email in s[0] for s in staff_mail)


async def test_staff_emails_have_a_full_link_and_indian_amounts(
    login_as, db, case, staff_mail, monkeypatch
):
    import re

    monkeypatch.setattr(comms.get_settings(), "app_url", "http://35.207.197.25/")
    await issue_one(login_as, db, case)
    d = await db.scalar(select(Demand).where(Demand.status == "issued"))
    await approve_template(db, login_as)
    await profile(db, case)
    pse, _ = await login_as(Role.postsales_exec)
    assert (
        await pse.post(f"/api/post-sales/cases/{case}/demands/{d.id}/follow-up")
    ).status_code == 200
    body = staff_mail[-1][2]
    assert f"Open the case: http://35.207.197.25/post-sales/{case}?tab=demands" in body
    assert re.search(r"Rs \d{1,2},\d{2},\d{3} outstanding", body), body  # e.g. Rs 3,25,725
    d.due_date = TODAY + timedelta(days=3)
    await db.commit()
    await run_reminders(db, TODAY)
    await db.commit()
    reminder = next(s for s in staff_mail if s[1].startswith("Payment due in 3 days"))
    assert "http://35.207.197.25/post-sales/" in reminder[2] and re.search(
        r"Rs \d{1,2},\d{2},\d{3}", reminder[2]
    )
