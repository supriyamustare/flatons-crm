"""Interest on late payments, as in the company's formula sheet:
consideration unpaid x (8.85% + 2%) / 365 x days late; GST unpaid x 18% / 365 x days late.
On the whole stage (its share of the agreement value), day by day, with payments split proportionally."""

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
    assert round(demand_interest.simple(300_000, 8.95 + 2, 15), 2) == 1350.0  # sheet row 6
    assert round(demand_interest.simple(15_000, 18, 15), 2) == 110.96  # sheet row 11
    assert demand_interest.simple(15_000, 18, 0) == 0.0 and demand_interest.simple(0, 18, 15) == 0.0


async def overdue_plinth(db, case_id, days=15):
    """Plinth demanded and past its due date by `days`, under an agreement registered long before."""
    from app.models.agreement import Agreement

    if not await db.scalar(select(Agreement).where(Agreement.case_id == case_id)):
        await register_agreement(db, case_id, on=TODAY - timedelta(days=days + 90))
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
    assert row["own_interest"] == round(demand_interest.simple(plinth.amount, 10.85, 15), 2)
    assert row["gst_interest"] == round(demand_interest.simple(plinth.gst, 18, 15), 2)
    assert b["own_rate"] == 10.85 and b["gst_rate"] == 18
    # a stage not yet past its due date has no interest
    assert [r["stage"] for r in b["rows"]] == ["Plinth"]


async def test_a_part_payment_stops_interest_on_what_it_paid_and_the_rest_runs_on(
    login_as, db, case
):
    """Due 15 days ago; half paid 10 days ago (5 days late): interest on the whole for 5 days, then on the
    unpaid half for 10. The payment covers consideration and GST in the stage's ratio."""
    fin, chk = await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    whole = plinth.amount + plinth.gst
    half = whole // 2
    r = (
        await fin.post(
            f"/api/post-sales/cases/{case}/receipts",
            json={
                **rec(half, ref="UTR-P", matches=[{"stage_seq": plinth.seq, "amount": half}]),
                "received_on": (TODAY - timedelta(days=10)).isoformat(),
            },
        )
    ).json()
    rid = next(x["id"] for x in r["receipts"] if x["reference"] == "UTR-P")
    cf = await chk.post(f"/api/post-sales/cases/{case}/receipts/{rid}/confirm")
    assert cf.status_code == 200, cf.text
    c = await db.get(PostSalesCase, case)
    row = next(
        x
        for x in (await demand_interest.block(db, c, ledger, None, TODAY))["rows"]
        if x["stage"] == "Plinth"
    )
    cons_paid = round(half * plinth.amount / whole)
    gst_paid = half - cons_paid
    cu, gu = plinth.amount - cons_paid, plinth.gst - gst_paid
    assert (
        row["own_unpaid"] == cu and row["gst_unpaid"] == gu
    )  # proportional, not consideration first
    assert row["own_interest"] == round(
        demand_interest.simple(plinth.amount, 10.85, 5) + demand_interest.simple(cu, 10.85, 10), 2
    )
    assert row["gst_interest"] == round(
        demand_interest.simple(plinth.gst, 18, 5) + demand_interest.simple(gu, 18, 10), 2
    )
    assert [(s["days"], s["cons_unpaid"]) for s in row["segments"]] == [
        (5, plinth.amount),
        (10, cu),
    ]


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
    assert b["rows"][0]["own_interest"] == round(
        demand_interest.simple(b["rows"][0]["own_unpaid"], 11.5, 10), 2
    )


async def test_a_demand_carries_only_its_own_slabs_interest(login_as, db, case):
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
    await register_agreement(db, case, on=TODAY - timedelta(days=90))  # agreed well before
    # Plinth went out earlier in its own letter and is now 15 days late; then 1st Slab is demanded
    ledger, plinth = await overdue_plinth(db, case)
    from app.models.demand import Demand, DemandStatus

    db.add(
        Demand(
            case_id=case,
            stage_seq=plinth.seq,
            stage_name="Plinth",
            stage_amount=plinth.amount + plinth.gst,
            previous_dues=0,
            total_due=plinth.amount + plinth.gst,
            demanded_on=plinth.demanded_on,
            due_date=plinth.due_date,
            status=DemandStatus.issued,
            covers=[plinth.seq],
        )
    )
    await db.commit()
    m = (await report(pm, pid, name="1st Slab")).json()
    await crm.post(f"/api/projects/{pid}/milestones/{m['id']}/verify")
    url = f"/api/post-sales/cases/{case}/demands"
    d = next(x for x in (await fin.get(url)).json()["demands"] if x["stage_name"] == "1st Slab")
    await fin.post(f"{url}/{d['id']}/submit")
    await chk.post(f"{url}/{d['id']}/approve")
    assert (await crm.post(f"{url}/{d['id']}/issue", json={"method": "email"})).status_code == 200
    # A demand charges interest only on its own slabs: the 1st Slab letter carries none of Plinth's
    letter = (await crm.get(f"{url}/{d['id']}/letter")).json()
    assert letter["interest"]["rows"] == [] and letter["interest"]["payable"] == 0
    msg = await db.scalar(
        select(CommMessage).where(
            CommMessage.event == "demand_issued", CommMessage.channel == "email"
        )
    )
    assert "Interest on delayed payment" not in msg.body
    # Plinth's interest (15 days late) stays on Plinth's own demand
    want = demand_interest.simple(plinth.amount, 10.85, 15) + demand_interest.simple(
        plinth.gst, 18, 15
    )
    p = next(x for x in (await fin.get(url)).json()["demands"] if x["stage_name"] == "Plinth")
    assert p["interest_today"] == demand_interest.rupees(round(want, 2) * 1.18)
