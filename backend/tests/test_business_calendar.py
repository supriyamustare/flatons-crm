from datetime import timedelta

from sqlalchemy import select

from app.models import Notification, PostSalesCase, Role
from app.models.demand import Demand
from app.models.task import FollowUpTask
from app.services import business_calendar as bcal
from app.services import mis
from app.services.followups import run_reminders
from tests import test_ledger
from tests.test_demands import project_id
from tests.test_followups import issued_demand
from tests.test_ledger import TODAY

case = test_ledger.case
MON_SAT = [0, 1, 2, 3, 4, 5]


def next_weekday(d, weekday):
    return d + timedelta(days=(weekday - d.weekday()) % 7 or 7)


async def test_settings_holidays_and_checking_a_day(login_as, db, case):
    admin, _ = await login_as(Role.admin)
    pid = await project_id(db, case)
    st = (await admin.get("/api/business-calendar")).json()
    assert (
        st["settings"]["working_days"] == [0, 1, 2, 3, 4, 5, 6] and st["can_edit"]
    )  # every day by default
    assert (
        await admin.put(
            "/api/business-calendar/settings",
            json={"working_days": MON_SAT, "open": "18:00", "close": "09:00"},
        )
    ).status_code == 422
    st = (
        await admin.put(
            "/api/business-calendar/settings",
            json={"working_days": [5, 0, 1, 2, 3, 4, 4], "open": "09:30", "close": "18:30"},
        )
    ).json()
    assert st["settings"]["working_days"] == MON_SAT
    diwali = next_weekday(TODAY, 2)  # a Wednesday
    st = (
        await admin.post(
            "/api/business-calendar/holidays", json={"on": diwali.isoformat(), "name": "Diwali"}
        )
    ).json()
    assert [h["name"] for h in st["holidays"] if h["on"] == diwali.isoformat()] == ["Diwali"]
    assert (
        await admin.post(
            "/api/business-calendar/holidays", json={"on": diwali.isoformat(), "name": "Again"}
        )
    ).status_code == 409
    site_day = next_weekday(TODAY, 3)
    await admin.post(
        "/api/business-calendar/holidays",
        json={"on": site_day.isoformat(), "name": "Site closed", "project_id": pid},
    )
    chk = (await admin.get(f"/api/business-calendar/check?on={diwali.isoformat()}")).json()
    assert (
        chk["working"] is False
        and chk["reason"] == "Diwali"
        and chk["next_working"] == (diwali + timedelta(days=1)).isoformat()
    )
    sunday = next_weekday(TODAY, 6)
    chk = (await admin.get(f"/api/business-calendar/check?on={sunday.isoformat()}")).json()
    assert (
        chk["reason"] == "Sunday (not a working day)"
        and chk["next_working"] == (sunday + timedelta(days=1)).isoformat()
    )
    assert (await admin.get(f"/api/business-calendar/check?on={site_day.isoformat()}")).json()[
        "working"
    ] is True  # only that project
    assert (
        await admin.get(f"/api/business-calendar/check?on={site_day.isoformat()}&project_id={pid}")
    ).json()["reason"] == "Site closed"
    pse, _ = await login_as(Role.postsales_exec)
    assert not (await pse.get("/api/business-calendar")).json()["can_edit"]
    assert (
        await pse.post(
            "/api/business-calendar/holidays", json={"on": TODAY.isoformat(), "name": "Mine"}
        )
    ).status_code == 403
    hid = st["holidays"][0]["id"]
    assert (await pse.delete(f"/api/business-calendar/holidays/{hid}")).status_code == 403
    assert all(
        h["id"] != hid
        for h in (await admin.delete(f"/api/business-calendar/holidays/{hid}")).json()["holidays"]
    )


async def test_a_due_date_on_a_holiday_moves_to_the_next_working_day(login_as, db, case):
    admin, _ = await login_as(Role.admin)
    falls_on = mis.today() + timedelta(days=15)  # the project's payment period
    await admin.post(
        "/api/business-calendar/holidays", json={"on": falls_on.isoformat(), "name": "Gudi Padwa"}
    )
    _, _, d = await issued_demand(login_as, db, case)
    assert d.due_date == falls_on + timedelta(days=1)
    c = await db.get(PostSalesCase, case)
    assert await bcal.due_from(db, c.booking.project, mis.today(), 15) == falls_on + timedelta(
        days=1
    )
    await admin.put(
        "/api/business-calendar/settings",
        json={
            "working_days": [0, 1, 2, 3, 4, 5, 6],
            "open": "09:30",
            "close": "18:30",
            "move_due_dates": False,
        },
    )
    assert await bcal.due_from(db, c.booking.project, mis.today(), 15) == falls_on


async def test_the_projects_own_schedule_with_a_task_and_escalation(login_as, db, case):
    _, _, d = await issued_demand(login_as, db, case)
    did = d.id
    _, owner = await login_as(Role.postsales_exec)
    _, boss = await login_as(Role.management)
    owner_id, boss_id = owner.id, boss.id
    c = await db.get(PostSalesCase, case)
    c.owner_id = owner_id
    await db.commit()
    pid = await project_id(db, case)
    crm, _ = await login_as(Role.crm_manager)
    url = f"/api/projects/{pid}/reminder-schedule"
    st = (await crm.get(url)).json()
    assert (
        not st["custom"]
        and [s["days"] for s in st["steps"]] == [-7, -3, 0, 1, 7, 15, 30, 60]
        and st["steps"][0]["when"] == "7 days before due"
    )
    assert (
        await crm.put(
            url,
            json={
                "steps": [
                    {"days": 2, "label": "Call", "task": True},
                    {"days": 2, "label": "Again", "customer": True},
                ]
            },
        )
    ).status_code == 422
    assert (
        await crm.put(url, json={"steps": [{"days": 2, "label": "Call", "task": True}]})
    ).status_code == 422  # someone must tell the customer
    steps = [
        {"days": 0, "label": "Due", "customer": True},
        {"days": 2, "label": "Call and escalate", "task": True, "escalate": "management"},
    ]
    st = (await crm.put(url, json={"steps": steps})).json()
    assert st["custom"] and [s["when"] for s in st["steps"]] == [
        "On the due date",
        "2 days overdue",
    ]
    pse, _ = await login_as(Role.postsales_exec)
    assert (await pse.put(url, json={"steps": steps})).status_code == 403
    due = d.due_date
    db.expire_all()  # the daily job runs in its own session
    counts = await run_reminders(db, due + timedelta(days=1))  # the old 1-day step is gone
    assert counts["overdue"] == 0
    counts = await run_reminders(db, due + timedelta(days=2))
    await db.commit()
    assert counts["overdue"] >= 2
    n = await db.scalar(
        select(Notification).where(
            Notification.user_id == boss_id, Notification.type == "demand_overdue"
        )
    )
    assert n is not None and "(Call and escalate)" in n.body and "follow-up call task" in n.body
    task = await db.scalar(select(FollowUpTask).where(FollowUpTask.assigned_to_id == owner_id))
    assert task is not None and task.notes.startswith(f"[DMD-{did:05d} · 2 days]")
    await run_reminders(db, d.due_date + timedelta(days=2))
    await db.commit()
    assert (
        len(
            list(
                await db.scalars(
                    select(FollowUpTask).where(FollowUpTask.assigned_to_id == owner_id)
                )
            )
        )
        == 1
    )
    st = (await crm.put(url, json={"steps": None})).json()
    assert not st["custom"]


async def test_steps_on_a_non_working_day_go_out_on_the_next_working_day(login_as, db, case):
    _, _, d = await issued_demand(login_as, db, case)
    admin, _ = await login_as(Role.admin)
    await admin.put(
        "/api/business-calendar/settings",
        json={"working_days": MON_SAT, "open": "09:30", "close": "18:30", "move_due_dates": False},
    )
    sunday = next_weekday(TODAY, 6)
    d = await db.get(Demand, d.id)
    d.due_date = sunday - timedelta(days=1)  # Saturday: the 1-day-overdue step falls on Sunday
    await db.commit()
    assert (await run_reminders(db, sunday))["overdue"] == 0  # nothing on a Sunday
    monday = await run_reminders(db, sunday + timedelta(days=1))
    await db.commit()
    assert monday["overdue"] > 0
    n = await db.scalar(
        select(Notification)
        .where(Notification.type == "demand_overdue")
        .order_by(Notification.id.desc())
    )
    assert "Overdue 1 day" in n.title and "(Initial overdue notification)" in n.body
    assert (await run_reminders(db, sunday + timedelta(days=2)))[
        "overdue"
    ] == 0  # Tuesday: nothing new
