"""Interest on late payments, as in the company's formula sheet:
own contribution unpaid x (8.95% + 2%) / 365 x days late; GST unpaid x 18% / 365 x days late."""

from datetime import timedelta

from sqlalchemy import select

from app.models import PostSalesCase, Role
from app.models.comms import CommMessage, CommTemplate
from app.models.ledger import Ledger
from app.services import comms, demand_interest
from tests import test_ledger
from tests.test_demands import approved_ledger, register_agreement
from tests.test_ledger import TODAY
from tests.test_payments import rec

case = test_ledger.case


def test_the_formula_matches_the_sheet():
    assert demand_interest.simple(300_000, 8.95 + 2, 15) == 1350.0  # sheet row 6
    assert demand_interest.simple(15_000, 18, 15) == 110.96  # sheet row 11
    assert demand_interest.simple(15_000, 18, 0) == 0.0 and demand_interest.simple(0, 18, 15) == 0.0


async def overdue_plinth(db, case_id, days=15):
    """Plinth demanded and past its due date by `days`."""
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case_id))
    plinth = next(i for i in ledger.schedule if i.name == "Plinth")
    plinth.demanded_on, plinth.due_date = (
        TODAY - timedelta(days=days + 15),
        TODAY - timedelta(days=days),
    )
    await db.commit()
    return ledger, plinth


async def test_interest_on_an_overdue_earlier_stage(login_as, db, case):
    await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    c = await db.get(PostSalesCase, case)
    b = await demand_interest.block(db, c, ledger, plinth.seq + 1, TODAY)
    row = next(r for r in b["rows"] if r["stage"] == "Plinth")
    assert (
        row["days"] == 15 and row["own_unpaid"] == plinth.amount and row["gst_unpaid"] == plinth.gst
    )
    assert row["own_interest"] == demand_interest.simple(plinth.amount, 10.95, 15)
    assert row["gst_interest"] == demand_interest.simple(plinth.gst, 18, 15)
    assert b["own_rate"] == 10.95 and b["gst_rate"] == 18
    # the stage being demanded itself isn't late: no interest on it
    assert all(
        r["stage"] != "Plinth"
        for r in (await demand_interest.block(db, c, ledger, plinth.seq, TODAY))["rows"]
    )


async def test_own_payments_clear_the_consideration_first_then_gst(login_as, db, case):
    fin, chk = await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    part = plinth.amount - 100_000  # leaves Rs 1,00,000 of consideration and all the GST unpaid
    r = (
        await fin.post(
            f"/api/post-sales/cases/{case}/receipts",
            json=rec(part, ref="UTR-P", matches=[{"stage_seq": plinth.seq, "amount": part}]),
        )
    ).json()
    await chk.post(f"/api/post-sales/cases/{case}/receipts/{r['receipts'][0]['id']}/confirm")
    c = await db.get(PostSalesCase, case)
    row = next(
        x
        for x in (await demand_interest.block(db, c, ledger, plinth.seq + 1, TODAY))["rows"]
        if x["stage"] == "Plinth"
    )
    assert row["own_unpaid"] == 100_000 and row["gst_unpaid"] == plinth.gst
    assert row["own_interest"] == 450.0  # 1,00,000 x 10.95% / 365 x 15


async def test_rates_come_from_the_project(login_as, db, case):
    await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case, days=10)
    c = await db.get(PostSalesCase, case)
    project = c.booking.project
    project.cost_sheet = {
        **project.cost_sheet,
        "interest_base_pct": 9.5,
        "interest_margin_pct": 2,
        "gst_interest_pct": 12,
    }
    await db.commit()
    b = await demand_interest.block(db, c, ledger, plinth.seq + 1, TODAY)
    assert b["own_rate"] == 11.5 and b["gst_rate"] == 12
    assert b["rows"][0]["own_interest"] == demand_interest.simple(
        b["rows"][0]["own_unpaid"], 11.5, 10
    )


async def test_the_letter_and_email_show_the_interest(login_as, db, case):
    from tests.test_demands import BANK, LEGAL, project_id, report

    e = comms.EVENTS["demand_issued"]
    db.add(
        CommTemplate(
            event="demand_issued",
            channel="email",
            version=1,
            subject=e["subject"],
            body=e["email"],
            status="approved",
        )
    )
    await db.commit()
    fin, chk = await approved_ledger(login_as, case)
    pid = await project_id(db, case)
    admin, _ = await login_as(Role.admin)
    await admin.put(f"/api/projects/{pid}/legal", json=LEGAL)
    await admin.put(f"/api/projects/{pid}/bank", json=BANK)
    pm, _ = await login_as(Role.project_manager)
    crm, _ = await login_as(Role.crm_manager)
    await register_agreement(db, case)
    # Plinth went out earlier and is now 15 days late; then 1st Slab is demanded
    ledger, plinth = await overdue_plinth(db, case)
    m = (await report(pm, pid, name="1st Slab")).json()
    await crm.post(f"/api/projects/{pid}/milestones/{m['id']}/verify")
    url = f"/api/post-sales/cases/{case}/demands"
    # Plinth was never put in a demand here, so it goes into the same one
    d = next(
        x for x in (await fin.get(url)).json()["demands"] if x["stage_name"] == "Plinth + 1st Slab"
    )
    await fin.post(f"{url}/{d['id']}/submit")
    await chk.post(f"{url}/{d['id']}/approve")
    assert (await crm.post(f"{url}/{d['id']}/issue", json={"method": "email"})).status_code == 200
    letter = (await crm.get(f"{url}/{d['id']}/letter")).json()
    interest = letter["interest"]
    want = demand_interest.simple(plinth.amount, 10.95, 15) + demand_interest.simple(
        plinth.gst, 18, 15
    )
    assert any(r["stage"] == "Plinth" and r["days"] == 15 for r in interest["rows"])
    assert interest["total"] >= round(want, 2)
    msg = await db.scalar(
        select(CommMessage).where(
            CommMessage.event == "demand_issued", CommMessage.channel == "email"
        )
    )
    assert (
        "Interest of Rs " in msg.body and "10.95% a year" in msg.body and "18% a year" in msg.body
    )
