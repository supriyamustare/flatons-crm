from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import Notification, Role
from app.models.lead import Lead, LeadStatus
from app.models.ledger import Ledger
from app.services.followups import run_reminders
from tests import test_ledger
from tests.test_demands import approved_ledger, project_id, register_agreement, report
from tests.test_ledger import TODAY

case = test_ledger.case


async def new_lead(c, n):
    r = await c.post(
        "/api/leads",
        json={
            "name": f"Lead {n}",
            "mobile": f"98765430{n:02d}",
            "email": f"lead{n}@example.com",
            "source": "99acres",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["lead"]


async def age(db, lead_id, days):
    row = await db.get(Lead, lead_id)
    row.created_at = datetime.now(UTC) - timedelta(days=days, hours=1)
    await db.commit()


async def test_each_open_lead_has_30_days(login_as, db):
    ex, _ = await login_as(Role.executive)
    leads = [await new_lead(ex, i) for i in range(1, 5)]
    assert leads[0]["days_left"] == 30
    await age(db, leads[1]["id"], 25)
    await age(db, leads[2]["id"], 40)
    await age(db, leads[3]["id"], 40)
    row = await db.get(Lead, leads[3]["id"])
    row.status = LeadStatus.booked
    await db.commit()
    got = {
        x["id"]: x
        for x in (await ex.post("/api/leads/search", json={"page_size": 50})).json()["items"]
    }
    assert got[leads[1]["id"]]["days_left"] == 5 and got[leads[2]["id"]]["days_left"] < 0
    assert got[leads[3]["id"]]["days_left"] is None  # booked: no countdown
    over = (await ex.post("/api/leads/search", json={"conversion": "overdue"})).json()["items"]
    soon = (await ex.post("/api/leads/search", json={"conversion": "due_7"})).json()["items"]
    assert [x["id"] for x in over] == [leads[2]["id"]] and [x["id"] for x in soon] == [
        leads[1]["id"]
    ]


async def test_the_owner_is_told_once_when_a_lead_passes_30_days(login_as, db):
    ex, me = await login_as(Role.executive)
    just = await new_lead(ex, 5)
    long_ago = await new_lead(ex, 6)
    await age(db, just["id"], 31)
    await age(db, long_ago["id"], 60)
    await run_reminders(db, TODAY)
    await db.commit()
    for x in await db.scalars(select(Notification).where(Notification.type == "lead_over_30_days")):
        x.created_at = datetime.now(UTC) - timedelta(
            days=2
        )  # a later day: past the usual 20-hour repeat guard
    await db.commit()
    await run_reminders(db, TODAY + timedelta(days=1))
    await db.commit()
    alerts = list(
        await db.scalars(select(Notification).where(Notification.type == "lead_over_30_days"))
    )
    assert [a.link for a in alerts] == [f"/leads/{just['id']}"] and alerts[0].user_id == me.id


async def test_demands_are_due_15_days_after_issue(login_as, db, case):
    from app.models.demand import Demand

    fin, chk = await approved_ledger(login_as, case)
    admin, _ = await login_as(Role.admin)
    from tests.test_demands import BANK, LEGAL

    pid = await project_id(db, case)
    await admin.put(f"/api/projects/{pid}/legal", json=LEGAL)
    await admin.put(f"/api/projects/{pid}/bank", json=BANK)
    site, _ = await login_as(Role.site)
    crm, _ = await login_as(Role.crm_manager)
    m = (await report(site, pid)).json()
    await crm.post(f"/api/projects/{pid}/milestones/{m['id']}/verify")
    d = await db.scalar(select(Demand))
    d.due_date = TODAY - timedelta(days=3)  # pretend it was verified a while ago
    await db.commit()
    await fin.post(f"/api/post-sales/cases/{case}/demands/{d.id}/submit")
    await chk.post(f"/api/post-sales/cases/{case}/demands/{d.id}/approve")
    await register_agreement(db, case)
    r = await fin.post(
        f"/api/post-sales/cases/{case}/demands/{d.id}/issue", json={"method": "email"}
    )
    assert r.status_code == 200, r.text
    await db.refresh(d)
    assert (
        d.due_date == TODAY + timedelta(days=15) and d.letter["due_date"] == d.due_date.isoformat()
    )
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    await db.refresh(ledger)
    assert next(i for i in ledger.schedule if i.seq == d.stage_seq).due_date == d.due_date


async def test_issued_demands_count_down_until_paid(login_as, db, case):
    from app.models.demand import Demand

    await test_demands_are_due_15_days_after_issue(login_as, db, case)
    fin, _ = await login_as(Role.finance)
    rows = (await fin.get(f"/api/post-sales/cases/{case}/demands")).json()["demands"]
    issued = next(r for r in rows if r["status"] == "issued")
    assert issued["days_left"] == 15
    d = await db.get(Demand, issued["id"])
    d.due_date = TODAY - timedelta(days=4)
    await db.commit()
    issued = next(
        r
        for r in (await fin.get(f"/api/post-sales/cases/{case}/demands")).json()["demands"]
        if r["id"] == d.id
    )
    assert issued["days_left"] == -4 and issued["payment"] == "overdue"
    drafts = [r for r in rows if r["status"] != "issued"]
    assert all(r["days_left"] is None for r in drafts)  # no countdown before it's issued


async def test_a_paid_demand_has_no_countdown(login_as, db, case):
    from tests.test_payments import rec

    await test_demands_are_due_15_days_after_issue(login_as, db, case)
    fin, _ = await login_as(Role.finance)
    chk, _ = await login_as(Role.finance_approver)
    issued = next(
        r
        for r in (await fin.get(f"/api/post-sales/cases/{case}/demands")).json()["demands"]
        if r["status"] == "issued"
    )
    amt = issued["outstanding_now"]
    r = await fin.post(
        f"/api/post-sales/cases/{case}/receipts",
        json=rec(
            amt, ref="UTR-PLINTH", matches=[{"stage_seq": issued["stage_seq"], "amount": amt}]
        ),
    )
    assert r.status_code in (200, 201), r.text
    rid = max(x["id"] for x in r.json()["receipts"])
    await chk.post(f"/api/post-sales/cases/{case}/receipts/{rid}/confirm")
    issued = next(
        r
        for r in (await fin.get(f"/api/post-sales/cases/{case}/demands")).json()["demands"]
        if r["id"] == issued["id"]
    )
    assert issued["payment"] == "paid" and issued["days_left"] is None
