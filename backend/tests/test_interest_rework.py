"""The interest and demand changes of 15 Dec 2026:
1. interest on the agreement value (the whole stage, whoever pays it); 2. payments split proportionally;
3. part payments: interest runs on the rest; 4. interest stays until paid; 5. cancellation emailed;
6. a revised demand after a part payment, for approval; 7. Interest receipts."""

from datetime import timedelta

from sqlalchemy import select

from app.models import Notification, PostSalesCase, Role
from app.models.comms import CommMessage, CommTemplate
from app.models.demand import Demand, DemandStatus
from app.models.ledger import Ledger
from app.models.postsales import CustomerProfile
from app.services import demand_interest, mis
from app.services import demands as demands_svc
from tests import test_ledger
from tests.test_demand_interest import overdue_plinth
from tests.test_demands import approved_ledger
from tests.test_followups import issued_demand
from tests.test_ledger import TODAY
from tests.test_payments import rec

case = test_ledger.case
URL = "/api/post-sales/cases/{}/receipts"


async def pay(fin, chk, case_id, amount, ref, stage=None, days_ago=0, source="own"):
    body = {
        **rec(amount, ref=ref),
        "received_on": (TODAY - timedelta(days=days_ago)).isoformat(),
        "source": source,
    }
    if stage is not None:
        body["matches"] = [{"stage_seq": stage, "amount": amount}]
    r = await fin.post(URL.format(case_id), json=body)
    assert r.status_code == 201, r.text
    rid = next(x["id"] for x in r.json()["receipts"] if x["reference"] == ref.upper())
    c = await chk.post(f"{URL.format(case_id)}/{rid}/confirm")
    assert c.status_code == 200, c.text
    return rid


def sent_on(day):
    """A sent time whose demand date (IST) is `day`."""
    from datetime import UTC, datetime, time

    return datetime.combine(day, time(6), tzinfo=UTC)


async def make_late(db, case_id, demand_id, days):
    """A sent demand `days` past the due date printed on its letter (its slabs too)."""
    db.expire_all()
    d = await db.get(Demand, demand_id)
    d.due_date = TODAY - timedelta(days=days)
    d.issued_at = sent_on(d.due_date)  # demand date = due date: `days` from either
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case_id))
    for i in ledger.schedule:
        if i.seq in demands_svc.stages_of(d):
            i.due_date = d.due_date
    await db.commit()
    return next(i for i in ledger.schedule if i.seq == d.stage_seq)


async def letter_unpaid(db, case_id, demand_id):
    """(agreement value, GST) still unpaid on a demand's letter: its slabs and earlier dues."""
    from app.models.payment import Receipt

    db.expire_all()
    d = await db.get(Demand, demand_id)
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case_id))
    receipts = list(await db.scalars(select(Receipt).where(Receipt.case_id == case_id)))
    pays = demand_interest.stage_payments(receipts)
    av = gst = 0
    for i in ledger.schedule:
        if i.seq in demand_interest.letter_stages(ledger, d, TODAY):
            pa, pg = demand_interest.paid_split(i.amount, i.gst, pays.get(i.seq, []))
            av, gst = av + i.amount - pa, gst + i.gst - pg
    return av, gst


def expected(av, gst, days):
    """Total dues towards interest, straight from the formula."""
    i = round(demand_interest.simple(av, 10.85, days) + demand_interest.simple(gst, 18, days), 2)
    return round(i * 1.18, 2)


async def test_interest_is_on_the_whole_stage_even_with_a_home_loan(login_as, db, case):
    await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    ledger.loan_sanctioned = (
        5_000_000  # most of the price is the bank's: the stage still attracts interest in full
    )
    await db.commit()
    c = await db.get(PostSalesCase, case)
    row = (await demand_interest.block(db, c, ledger, None, TODAY))["rows"][0]
    assert row["own_unpaid"] == plinth.amount and row["own_interest"] == round(
        demand_interest.simple(plinth.amount, 10.85, 15), 2
    )


async def test_interest_stays_after_a_late_payment_until_an_interest_receipt_clears_it(
    login_as, db, case
):
    fin, chk = await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    await pay(
        fin, chk, case, plinth.amount + plinth.gst, "UTR-FULL", plinth.seq, days_ago=5
    )  # 10 days late
    c = await db.get(PostSalesCase, case)
    b = await demand_interest.block(db, c, ledger, None, TODAY)
    row = b["rows"][0]
    want = round(demand_interest.simple(plinth.amount, 10.85, 10), 2) + round(
        demand_interest.simple(plinth.gst, 18, 10), 2
    )
    assert row["paid_late"] and row["own_unpaid"] == 0 and row["days"] == 10
    gst_on = round(want * 0.18, 2)  # GST on interest: a flat 18% of the interest
    assert b["total"] == round(want, 2) and b["payable"] == round(want + gst_on, 2)
    # an interest payment isn't matched to stages; it settles the interest (including GST on it)
    bad = await fin.post(
        URL.format(case),
        json={
            **rec(100, ref="UTR-X"),
            "source": "interest",
            "matches": [{"stage_seq": plinth.seq, "amount": 100}],
        },
    )
    assert bad.status_code == 422 and "interest payment" in bad.text
    before = (await fin.get(URL.format(case))).json()["balances"]
    await pay(fin, chk, case, int(round(b["payable"])), "UTR-INT", source="interest")
    after = (await fin.get(URL.format(case))).json()
    assert (
        after["balances"]["received"] == before["received"]
        and after["balances"]["unapplied"] == before["unapplied"]
    )
    assert next(x for x in after["receipts"] if x["reference"] == "UTR-INT")["matches"] == []
    db.expire_all()
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    b2 = await demand_interest.block(db, await db.get(PostSalesCase, case), ledger, None, TODAY)
    assert b2["total"] <= 0.01 and b2["accrued"] == b["accrued"]


async def customer_email(db, case_id):
    """The customer's email, and the cancellation template (the migration adds it, approved)."""
    from app.services import comms

    p = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == case_id))
    p.email = "anita@example.com"
    e = comms.EVENTS["demand_cancelled"]
    db.add(
        CommTemplate(
            event="demand_cancelled",
            channel="email",
            version=1,
            subject=e["subject"],
            body=e["email"],
            mandatory=True,
            status="approved",
        )
    )
    await db.commit()


async def test_a_part_payment_prepares_a_revised_demand_for_approval(login_as, db, case):
    fin, chk, d = await issued_demand(login_as, db, case)
    did, total, seq = d.id, d.total_due, d.stage_seq
    await customer_email(db, case)
    db.expire_all()
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    stage = next(i for i in ledger.schedule if i.seq == seq)
    stage.due_date = original_due = mis.today() - timedelta(
        days=5
    )  # already overdue when the part payment comes
    await db.commit()
    await pay(fin, chk, case, 100_000, "UTR-PART1", seq)
    url = f"/api/post-sales/cases/{case}/demands"
    ds = (await fin.get(url)).json()["demands"]
    rev = next(x for x in ds if x["supersedes"] == f"DMD-{did:05d}")
    assert (
        rev["status"] == "pending_approval"
        and rev["revised_for"] == "part_payment"
        and rev["version"] == 2
    )
    assert (
        rev["total_due"] == total - 100_000
        and rev["note"] == "Revised after part payment " + rev["note"].split()[-1]
    )
    assert await db.scalar(select(Notification).where(Notification.type == "demand_revised"))
    # a second part payment updates the same revision
    await pay(fin, chk, case, 50_000, "UTR-PART2", seq)
    ds = (await fin.get(url)).json()["demands"]
    revs = [x for x in ds if x["supersedes"] == f"DMD-{did:05d}" and x["status"] != "cancelled"]
    assert len(revs) == 1 and revs[0]["total_due"] == total - 150_000
    # approve and send: the old letter is cancelled and the customer told; the stage's due date doesn't move
    crm, _ = await login_as(Role.crm_manager)
    await chk.post(f"{url}/{rev['id']}/approve")
    r = await crm.post(f"{url}/{rev['id']}/issue", json={"method": "email"})
    assert r.status_code == 200, r.text
    db.expire_all()
    assert (await db.get(Demand, did)).status == DemandStatus.cancelled
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    rev_due = (await db.get(Demand, rev["id"])).due_date
    # the revised letter restarts the count from its own due date (manager's working, 22 Dec 2026)
    assert next(i for i in ledger.schedule if i.seq == seq).due_date == rev_due != original_due
    msg = await db.scalar(select(CommMessage).where(CommMessage.event == "demand_cancelled"))
    assert (
        msg is not None
        and f"DMD-{did:05d}" in msg.body
        and "part payment" in msg.body
        and f"DMD-{rev['id']:05d} v2" in msg.body
    )


async def test_paying_in_full_withdraws_the_waiting_revision(login_as, db, case):
    fin, chk, d = await issued_demand(login_as, db, case)
    did, seq = d.id, d.stage_seq
    stage_unpaid = d.stage_amount  # this demand's own stage (its total also carries earlier dues)
    await pay(fin, chk, case, 100_000, "UTR-A", seq)
    await pay(fin, chk, case, stage_unpaid - 100_000, "UTR-B", seq)
    ds = (await fin.get(f"/api/post-sales/cases/{case}/demands")).json()["demands"]
    rev = next(x for x in ds if x["supersedes"] == f"DMD-{did:05d}")
    assert rev["status"] == "cancelled" and "paid in full" in rev["cancel_reason"]


async def test_cancelling_an_issued_demand_emails_the_customer(login_as, db, case):
    fin, chk, d = await issued_demand(login_as, db, case)
    did = d.id
    await customer_email(db, case)
    url = f"/api/post-sales/cases/{case}/demands"
    r = await chk.post(
        f"{url}/{did}/cancel", json={"reason": "Wrong stage amount", "reissue": True}
    )
    assert r.status_code == 200, r.text
    msg = await db.scalar(select(CommMessage).where(CommMessage.event == "demand_cancelled"))
    assert msg is not None and msg.status == "queued", getattr(msg, "reason", None)
    assert f"DMD-{did:05d}" in msg.body and "Wrong stage amount" in msg.body and "v2" in msg.body
    new = next(x for x in r.json()["demands"] if x["supersedes"] == f"DMD-{did:05d}")
    assert new["revised_for"] == "correction"
    # cancelling the not-yet-sent correction tells no one
    await chk.post(f"{url}/{new['id']}/cancel", json={"reason": "Not needed", "reissue": False})
    assert (
        len(
            list(
                await db.scalars(select(CommMessage).where(CommMessage.event == "demand_cancelled"))
            )
        )
        == 1
    )


async def test_demands_carry_their_interest(login_as, db, case):
    fin, chk, d = await issued_demand(login_as, db, case)
    did, seq = d.id, d.stage_seq
    db.expire_all()
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    stage = next(i for i in ledger.schedule if i.seq == seq)
    stage.due_date = mis.today() - timedelta(days=20)  # long overdue now
    await db.commit()
    await pay(fin, chk, case, 10_000, "UTR-S", seq)
    ds = (await fin.get(f"/api/post-sales/cases/{case}/demands")).json()["demands"]
    rev = next(x for x in ds if x["supersedes"] == f"DMD-{did:05d}")
    assert rev["interest_due"] > 0  # 20 days of interest on the stage, with GST on it


async def test_interest_matches_the_hand_calculation_for_a_demand_past_its_due_date(
    login_as, db, case
):
    """DMD-00053 (Sonal Rathore): unpaid slabs x 10.85% / 365 x days past the letter's due date, plus GST unpaid x 18%
    / 365 x days, plus 18% GST on the interest. A stage's provisional date from when its milestone was reached must not
    count once the letter gives it a due date."""
    from tests.test_demands import BANK, LEGAL, project_id, register_agreement, report

    fin, chk = await approved_ledger(login_as, case)
    pid = await project_id(db, case)
    admin, _ = await login_as(Role.admin)
    await admin.put(f"/api/projects/{pid}/legal", json=LEGAL)
    await admin.put(f"/api/projects/{pid}/bank", json=BANK)
    site, _ = await login_as(Role.site)
    crm, _ = await login_as(Role.crm_manager)
    m = (await report(site, pid)).json()
    await crm.post(f"/api/projects/{pid}/milestones/{m['id']}/verify")
    url = f"/api/post-sales/cases/{case}/demands"
    d = (await fin.get(url)).json()["demands"][0]
    await fin.post(f"{url}/{d['id']}/submit")
    await chk.post(f"{url}/{d['id']}/approve")
    await register_agreement(db, case, on=TODAY - timedelta(days=90))  # agreed well before
    # the milestone was reached long ago: the stage carries a provisional due date 10 days back
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    seq = d["stage_seq"]
    stage = next(i for i in ledger.schedule if i.seq == seq)
    stage.due_date = TODAY - timedelta(days=10)
    await db.commit()
    await crm.post(f"{url}/{d['id']}/issue", json={"method": "email"})
    issued = next(x for x in (await fin.get(url)).json()["demands"] if x["id"] == d["id"])
    assert (
        issued["interest_due"] == 0
    )  # not yet due on the letter's own date: no interest on the day it's sent
    # five days past the letter's due date, nothing paid
    stage = await make_late(db, case, d["id"], 5)
    hand = expected(*await letter_unpaid(db, case, d["id"]), 5)  # all unpaid on the letter
    row = next(x for x in (await fin.get(url)).json()["demands"] if x["id"] == d["id"])
    assert abs(row["interest_today"] - hand) <= 1, (row["interest_today"], hand)
    letter = (await fin.get(f"{url}/{d['id']}/letter")).json()
    assert (
        abs(letter["interest_today"]["payable"] - hand) <= 0.02
        and letter["interest_today"]["rows"][0]["days"] == 5
    )


async def test_the_manual_sheet_one_day_late(login_as, db, case):
    """The manual working (18 Dec 2026): 24,75,000 + GST 24,750 one day late, SBI MCLR 8.85% + 2%:
    interest 736 + interest on GST 12 + GST on interest @18% 135 = 883 (whole rupees)."""
    from app.models.project import Project

    await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    plinth.amount, plinth.gst, plinth.due_date = 2_475_000, 24_750, TODAY - timedelta(days=1)
    c = await db.get(PostSalesCase, case)
    p = await db.get(Project, c.booking.project_id)
    assert "interest_base_pct" not in (p.cost_sheet or {})  # the built-in rate: 8.85% + 2%
    await db.commit()
    b = await demand_interest.block(db, c, ledger, None, TODAY)
    row = next(r for r in b["rows"] if r["seq"] == plinth.seq)
    assert (row["own_interest"], row["gst_interest"]) == (735.72, 12.21)
    assert (round(row["own_interest"]), round(row["gst_interest"])) == (736, 12)
    assert row["gst_on_interest"] == 134.63 and round(row["gst_on_interest"]) == 135
    assert demand_interest.rupees(b["payable"]) == 883


async def test_no_interest_before_the_agreement(login_as, db, case):
    """Ankur Raj: no interest until the agreement is registered; then an amount that fell due earlier and
    is still unpaid carries interest from the registration date (not from its own due date)."""
    from app.models.agreement import Agreement

    await approved_ledger(login_as, case)
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    plinth = next(i for i in ledger.schedule if i.name == "Plinth")
    plinth.demanded_on, plinth.due_date = TODAY - timedelta(days=45), TODAY - timedelta(days=30)
    c = await db.get(PostSalesCase, case)
    c.booking.agreement_date = TODAY - timedelta(
        days=40
    )  # marked "Agreement done" in pre-sales only
    a = Agreement(case_id=case, status="execution_prep", executed_on=TODAY - timedelta(days=20))
    db.add(a)
    await db.commit()
    b = await demand_interest.block(db, c, ledger, None, TODAY)
    assert (
        b["rows"] == [] and b["payable"] == 0 and b["agreement_on"] is None
    )  # signed, not registered
    assert b["no_interest_why"][plinth.seq].startswith("Agreement not registered yet")
    # registered 10 days ago: Plinth (due 30 days ago, unpaid) carries 10 days' interest
    a.status, a.registered_on = "registered", TODAY - timedelta(days=10)
    await db.commit()
    b = await demand_interest.block(db, c, ledger, None, TODAY)
    row = next(r for r in b["rows"] if r["stage"] == "Plinth")
    assert row["days"] == 10 and row["interest_from"] == (TODAY - timedelta(days=10)).isoformat()
    assert row["own_interest"] == round(demand_interest.simple(plinth.amount, 10.85, 10), 2)


async def test_a_stage_due_after_the_agreement_carries_interest(login_as, db, case):
    from app.models.agreement import Agreement

    await approved_ledger(login_as, case)
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    plinth = next(i for i in ledger.schedule if i.name == "Plinth")
    plinth.demanded_on, plinth.due_date = TODAY - timedelta(days=20), TODAY - timedelta(days=5)
    db.add(Agreement(case_id=case, status="registered", registered_on=TODAY - timedelta(days=30)))
    await db.commit()
    c = await db.get(PostSalesCase, case)
    b = await demand_interest.block(db, c, ledger, None, TODAY)
    assert [r["stage"] for r in b["rows"]] == ["Plinth"]  # the booking amount, due before, has none
    row = b["rows"][0]
    assert row["days"] == 5 and row["own_interest"] == round(
        demand_interest.simple(plinth.amount, 10.85, 5), 2
    )


async def test_a_corrected_letter_counts_from_its_own_due_date(login_as, db, case):
    """DMD-00057 (manager's working): a corrected letter sent 16 Dec, due 17 Dec, is 5 days late on 22 Dec,
    whatever the due date of the letter it replaced. Its slabs are due on its own due date."""
    fin, chk, d = await issued_demand(login_as, db, case)
    did, seq = d.id, d.stage_seq
    await customer_email(db, case)
    stage = await make_late(db, case, did, 5)
    original_due = stage.due_date
    url = f"/api/post-sales/cases/{case}/demands"
    before = next(x for x in (await fin.get(url)).json()["demands"] if x["id"] == did)
    assert before["interest_today"] > 0
    r = await chk.post(f"{url}/{did}/cancel", json={"reason": "Wrong address", "reissue": True})
    new = next(x for x in r.json()["demands"] if x["supersedes"] == f"DMD-{did:05d}")
    if new["status"] == "draft":
        await fin.post(f"{url}/{new['id']}/submit")
    await chk.post(f"{url}/{new['id']}/approve")
    crm, _ = await login_as(Role.crm_manager)
    r = await crm.post(f"{url}/{new['id']}/issue", json={"method": "email"})
    assert r.status_code == 200, r.text
    db.expire_all()
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    new_due = (await db.get(Demand, new["id"])).due_date
    assert next(i for i in ledger.schedule if i.seq == seq).due_date == new_due != original_due
    after = next(x for x in (await fin.get(url)).json()["demands"] if x["id"] == new["id"])
    # not yet due: only the interest carried from the letter it replaced (manager's working, 28 Dec)
    db.expire_all()
    c = await db.get(PostSalesCase, case)
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    nd = await db.get(Demand, new["id"])
    carried = await demand_interest.carried_before(
        db, c, ledger, nd, demand_interest.letter_stages(ledger, nd, TODAY)
    )
    assert carried["gross"] > 0
    assert after["interest_today"] == demand_interest.rupees(carried["gross"])
    # 5 days after the corrected letter's due date: 5 days of interest, not counted from the old date
    stage = await make_late(db, case, new["id"], 5)
    late = next(x for x in (await fin.get(url)).json()["demands"] if x["id"] == new["id"])
    want = expected(*await letter_unpaid(db, case, new["id"]), 5)
    assert abs(late["interest_today"] - want) <= 1


async def test_centralize_shows_each_customers_interest_and_why_a_demand_has_none(
    login_as, db, case
):
    fin, chk, d = await issued_demand(login_as, db, case)
    did = d.id
    url = f"/api/post-sales/cases/{case}/demands"
    fresh = next(x for x in (await fin.get(url)).json()["demands"] if x["id"] == did)
    assert fresh["interest_today"] == 0 and fresh["interest_note"].startswith(
        "Not past its due date yet"
    )
    await make_late(db, case, did, 5)
    late = next(x for x in (await fin.get(url)).json()["demands"] if x["id"] == did)
    assert late["interest_today"] > 0 and late["interest_note"] is None
    c = (await fin.get("/api/collections")).json()
    row = next(r for r in c["rows"] if r["case_id"] == case)
    assert row["interest"] == late["interest_today"] and c["totals"]["interest"] == row["interest"]
    csv_text = (await fin.get("/api/collections/export")).text
    assert csv_text.splitlines()[0].endswith(",Interest") and csv_text.splitlines()[1].endswith(
        f",{row['interest']}"
    )


async def test_the_repair_puts_back_a_due_date_a_correction_moved(login_as, db, case):
    """The Dec 2026 data repair: a stage whose due date a corrected letter moved goes back to the first one."""
    import importlib.util
    from pathlib import Path

    from sqlalchemy import text

    fin, chk, d = await issued_demand(login_as, db, case)
    did, seq = d.id, d.stage_seq
    url = f"/api/post-sales/cases/{case}/demands"
    r = await chk.post(f"{url}/{did}/cancel", json={"reason": "Wrong address", "reissue": True})
    new = next(x for x in r.json()["demands"] if x["supersedes"] == f"DMD-{did:05d}")
    db.expire_all()
    first = await db.get(Demand, did)
    first.due_date = original = mis.today() - timedelta(days=5)  # the first letter's due date
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    next(i for i in ledger.schedule if i.seq == seq).due_date = mis.today() + timedelta(
        days=15
    )  # moved
    await db.commit()
    path = next(
        Path(__file__).parent.parent.joinpath("alembic", "versions").glob("*7c2e9d4a1b3f*.py")
    )
    spec = importlib.util.spec_from_file_location("repair_due_dates", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    stmt = m.REPAIR_SQL
    await db.execute(text(stmt))
    await db.commit()
    db.expire_all()
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    assert next(i for i in ledger.schedule if i.seq == seq).due_date == original
    assert new["id"] != did


async def test_the_interest_check_command_explains_a_demand(login_as, db, case):
    from app.services import interest_check

    fin, chk, d = await issued_demand(login_as, db, case)
    did = d.id
    lines = await interest_check.explain(db, did, mis.today())
    text = "\n".join(lines)
    assert f"DMD-{did:05d}" in lines[0] and "agreement registered on: 20" in text
    assert "no interest: Not past its due date yet" in text  # sent today, due in 15 days
    await make_late(db, case, did, 5)
    text = "\n".join(await interest_check.explain(db, did, mis.today()))
    assert "total dues towards interest now" in text and "Rs 0.00" not in text.split("now")[-1]
    assert interest_check.demand_id("DMD-00058") == 58


async def test_a_letter_only_charges_interest_on_its_own_stages(login_as, db, case):
    """DMD-00062 (Deep Singh): the letter's (C) included interest on a stage after the demand, which
    isn't in its (A). A demand's interest covers only the stages up to its last one."""
    await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    later = next(i for i in ledger.schedule if i.seq > plinth.seq)
    later.demanded_on, later.due_date = TODAY - timedelta(days=20), TODAY - timedelta(days=8)
    await db.commit()
    c = await db.get(PostSalesCase, case)
    everything = await demand_interest.block(db, c, ledger, None, TODAY)
    assert {r["seq"] for r in everything["rows"]} >= {plinth.seq, later.seq}
    mine = await demand_interest.block(db, c, ledger, plinth.seq, TODAY)
    assert later.seq not in {r["seq"] for r in mine["rows"]}
    assert mine["payable"] < everything["payable"]
    assert mine["payable"] == demand_interest.for_stages(everything, plinth.seq)


async def test_dmd_00062_matches_the_managers_working(login_as, db, case):
    """Manager's working (22 Dec 2026): a demand charges interest only on the slabs it demands.
    DMD-00062: 4th + 5th + 6th Slab, Rs 6,01,800 of agreement value, 4 days late:
    6,01,800 x 10.85% / 365 x 4 = 715.57 (Rs 716). An earlier instalment, also late, isn't charged."""
    await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)  # an earlier instalment, 15 days late
    slabs = [i for i in sorted(ledger.schedule, key=lambda x: x.seq) if i.seq > plinth.seq][:3]
    for i, (amt, gst) in zip(
        slabs, [(181_800, 0), (210_000, 2_100), (210_000, 2_100)], strict=True
    ):
        i.amount, i.gst = amt, gst
        i.demanded_on, i.due_date = TODAY - timedelta(days=5), TODAY - timedelta(days=4)
    await db.commit()
    c = await db.get(PostSalesCase, case)
    own = {i.seq for i in slabs}
    b = await demand_interest.block(db, c, ledger, max(own), TODAY, own)
    assert {r["seq"] for r in b["rows"]} == own  # Plinth isn't in this demand
    av = sum(r["own_interest"] for r in b["rows"])
    gst = sum(r["gst_interest"] for r in b["rows"])
    assert round(av, 2) == 715.57 and round(av) == 716
    assert round(gst, 2) == round(demand_interest.simple(4_200, 18, 4), 2)  # 8.28
    assert b["payable"] == round(round(av + gst, 2) * 1.18, 2)


async def test_interest_paid_on_one_slab_doesnt_reduce_another_demands_interest(login_as, db, case):
    """A customer's interest receipts are applied oldest slab first across all their slabs: paying
    Plinth's interest leaves the 1st Slab demand's interest as it is."""
    fin, chk = await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)  # 15 days late
    slab = next(i for i in sorted(ledger.schedule, key=lambda x: x.seq) if i.seq > plinth.seq)
    slab.demanded_on, slab.due_date = TODAY - timedelta(days=10), TODAY - timedelta(days=5)
    await db.commit()
    c = await db.get(PostSalesCase, case)
    before = await demand_interest.block(db, c, ledger, slab.seq, TODAY, {slab.seq})
    p = await demand_interest.block(db, c, ledger, plinth.seq, TODAY, {plinth.seq})
    await pay(fin, chk, case, int(round(p["payable"])), "UTR-INT-P", source="interest")
    db.expire_all()
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    c = await db.get(PostSalesCase, case)
    assert (await demand_interest.block(db, c, ledger, plinth.seq, TODAY, {plinth.seq}))[
        "payable"
    ] == 0
    after = await demand_interest.block(db, c, ledger, slab.seq, TODAY, {slab.seq})
    # (paise from rounding the receipt to whole rupees go to the next slab)
    assert before["payable"] > 0 and abs(after["payable"] - before["payable"]) <= 0.5


async def test_the_repair_puts_each_slab_on_its_live_letters_due_date(login_as, db, case):
    import importlib.util
    from pathlib import Path

    from sqlalchemy import text

    fin, chk, d = await issued_demand(login_as, db, case)
    did, seq = d.id, d.stage_seq
    db.expire_all()
    letter_due = (await db.get(Demand, did)).due_date
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    next(i for i in ledger.schedule if i.seq == seq).due_date = mis.today() - timedelta(days=12)
    await db.commit()
    path = next(
        Path(__file__).parent.parent.joinpath("alembic", "versions").glob("*a1f5c3e7b9d2*.py")
    )
    spec = importlib.util.spec_from_file_location("repair_live_due", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    await db.execute(text(m.REPAIR_SQL))
    await db.commit()
    db.expire_all()
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    assert next(i for i in ledger.schedule if i.seq == seq).due_date == letter_due


async def test_no_interest_paid_shows_as_none_received(login_as, db, case):
    """DMD-00058 showed "interest received Rs 0.03" with no interest paid (rounding GST on interest per
    slab vs on the total). With no Interest receipt, nothing is received."""
    await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    # DMD-00058's slabs: 2 x 4,50,000 + 4,500 GST and 7 x 2,25,000 + 2,250 GST, 5 days late
    later = [i for i in sorted(ledger.schedule, key=lambda x: x.seq) if i.seq > plinth.seq][:8]
    amounts = [(450_000, 4_500)] * 2 + [(225_000, 2_250)] * 7
    for i, (amt, gst) in zip([plinth, *later], amounts, strict=False):
        i.amount, i.gst = amt, gst
        i.demanded_on, i.due_date = TODAY - timedelta(days=6), TODAY - timedelta(days=5)
    await db.commit()
    c = await db.get(PostSalesCase, case)
    own = {plinth.seq, *(i.seq for i in later)}
    b = await demand_interest.block(db, c, ledger, max(own), TODAY, own)
    assert b["received_gross"] == 0 and b["received"] == 0
    assert b["payable"] == round(b["accrued"] + b["gst_on_accrued"], 2)


async def test_the_all_demands_check(login_as, db, case):
    """interest_check --all: each sent demand's interest, the CRM's and straight from the formula."""
    from app.services import interest_check

    fin, chk, d = await issued_demand(login_as, db, case)
    did, seq = d.id, d.stage_seq
    await make_late(db, case, did, 5)
    amount, gst = await letter_unpaid(db, case, did)  # its slab and earlier unpaid dues
    rows = await interest_check.audit(db, mis.today())
    r = next(x for x in rows if x["demand"].startswith(f"DMD-{did:05d}"))
    want = round(
        round(demand_interest.simple(amount, 10.85, 5) + demand_interest.simple(gst, 18, 5), 2)
        * 1.18,
        2,
    )
    assert (r["days"], r["av_unpaid"], r["gst_unpaid"]) == ("5", amount, gst)
    assert r["formula"] == want and abs(r["crm"] - want) < 1 and r["result"] == "MATCH"
    # a part payment 2 days ago, during the delay: the CRM counts each day's unpaid amount
    await pay(fin, chk, case, 100_000, "UTR-PART", stage=seq, days_ago=2)
    db.expire_all()
    r = next(
        x
        for x in await interest_check.audit(db, mis.today())
        if x["demand"].startswith(f"DMD-{did:05d}")
    )
    # the rest counts from the day after the payment: the CRM and the straight formula agree
    assert r["result"] in ("MATCH", "EXPLAINED") and abs(r["crm"] - r["formula"]) < 1
    assert "the rest counts from the day after the payment" in r["why"]
    text = "\n".join(interest_check.audit_lines([r], mis.today()))
    assert f"DMD-{did:05d}" in text and "0 to check" in text


async def test_dmd_00047_counts_from_the_due_date_printed_on_the_letter(login_as, db, case):
    """Manager's working (23 Dec 2026): "Please make the following payments within 1 days, i.e. by
    15-12-2026" -- days count from that printed date to today: 7 days on 22-12-2026, even if the slab's
    date in the schedule (or the agreement registration) is later."""
    fin, chk, d = await issued_demand(login_as, db, case)
    did, seq = d.id, d.stage_seq
    db.expire_all()
    d = await db.get(Demand, did)
    d.due_date = mis.today() - timedelta(days=7)  # printed on the letter
    d.issued_at = sent_on(d.due_date)
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    stage = next(i for i in ledger.schedule if i.seq == seq)
    stage.due_date = mis.today() - timedelta(days=4)  # a later date in the schedule
    amount, gst = stage.amount, stage.gst
    await db.commit()
    url = f"/api/post-sales/cases/{case}/demands"
    row = next(x for x in (await fin.get(url)).json()["demands"] if x["id"] == did)
    av = round(demand_interest.simple(amount, 10.85, 7), 2)
    g = round(demand_interest.simple(gst, 18, 7), 2)
    assert abs(row["interest_today"] - expected(*await letter_unpaid(db, case, did), 7)) <= 1
    letter = (await fin.get(f"{url}/{did}/letter")).json()["interest_today"]
    r = next(x for x in letter["rows"] if x["seq"] == seq)
    assert (r["days"], r["own_interest"], r["gst_interest"]) == (7, av, g)
    assert {x["days"] for x in letter["rows"]} == {7}  # every unpaid amount on it, from its date
    # Receipts' "interest due" and Centralize add up the demands' own figures
    rec = (await fin.get(f"/api/post-sales/cases/{case}/receipts")).json()["interest"]
    assert demand_interest.rupees(rec["payable"]) == row["interest_today"]
    c = next(x for x in (await fin.get("/api/collections")).json()["rows"] if x["case_id"] == case)
    assert c["interest"] == row["interest_today"]


async def test_dmd_00047_charges_interest_on_everything_unpaid_on_its_letter(login_as, db, case):
    """Manager's working (Priya Singh, 22 Dec 2026): DMD-00047's letter (by 15-12-2026) carries its own
    Rs 4,00,000 and DMD-00046's unpaid Rs 2,65,346 (GST 4,000 + 2,654). 7 days late:
    6,65,346 x 10.85% / 365 x 7 = 1,384 and 6,654 x 18% / 365 x 7 = 23."""
    from types import SimpleNamespace

    await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    nxt = next(i for i in sorted(ledger.schedule, key=lambda x: x.seq) if i.seq > plinth.seq)
    plinth.amount, plinth.gst = 265_346, 2_654  # DMD-00046's slab, still unpaid
    nxt.amount, nxt.gst = 400_000, 4_000  # DMD-00047's slab
    for i in (plinth, nxt):
        i.demanded_on, i.due_date = TODAY - timedelta(days=8), TODAY - timedelta(days=7)
    await db.commit()
    c = await db.get(PostSalesCase, case)
    dmd_47 = SimpleNamespace(
        issued_at=sent_on(TODAY - timedelta(days=7)),
        due_date=TODAY - timedelta(days=7),
        stage_seq=nxt.seq,
        covers=None,
    )
    b = await demand_interest.for_demand(db, c, ledger, dmd_47, TODAY)
    rows = {r["seq"]: r for r in b["rows"]}
    av = rows[plinth.seq]["own_interest"] + rows[nxt.seq]["own_interest"]
    gst = rows[plinth.seq]["gst_interest"] + rows[nxt.seq]["gst_interest"]
    assert round(av) == 1_384 and round(gst) == 23
    assert {r["days"] for r in rows.values()} == {7}
    # a slab paid before the letter's date carries nothing (DMD-00062: earlier slabs paid on 14 Dec)
    plinth.amount, plinth.gst = 0, 0
    await db.commit()
    b = await demand_interest.for_demand(db, c, ledger, dmd_47, TODAY)
    assert plinth.seq not in {r["seq"] for r in b["rows"]}


async def test_a_customers_total_counts_each_unpaid_slab_once(login_as, db, case):
    """Two sent letters: Plinth's (10 days late) and the 1st Slab's (3 days late), which also shows
    Plinth as unpaid. Each letter charges what's unpaid on it from its own date; the customer's total
    (Centralize, Receipts) counts Plinth once, from its first letter, and the 1st Slab from its own."""
    from types import SimpleNamespace

    await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    slab = next(i for i in sorted(ledger.schedule, key=lambda x: x.seq) if i.seq > plinth.seq)
    plinth.demanded_on, plinth.due_date = TODAY - timedelta(days=12), TODAY - timedelta(days=10)
    slab.demanded_on, slab.due_date = TODAY - timedelta(days=5), TODAY - timedelta(days=3)
    for seq, due in ((plinth.seq, plinth.due_date), (slab.seq, slab.due_date)):
        db.add(
            Demand(
                case_id=case,
                stage_seq=seq,
                stage_name=f"stage {seq}",
                stage_amount=1,
                previous_dues=0,
                total_due=1,
                demanded_on=due - timedelta(days=1),
                due_date=due,
                status=DemandStatus.issued,
                issued_at=sent_on(due),
            )
        )
    await db.commit()
    c = await db.get(PostSalesCase, case)
    first = SimpleNamespace(
        issued_at=sent_on(plinth.due_date),
        due_date=plinth.due_date,
        stage_seq=plinth.seq,
        covers=None,
    )
    later_letter = SimpleNamespace(
        issued_at=sent_on(slab.due_date), due_date=slab.due_date, stage_seq=slab.seq, covers=None
    )
    on_first = demand_interest.letter_stages(ledger, first, TODAY)
    on_later = demand_interest.letter_stages(ledger, later_letter, TODAY)
    assert plinth.seq in on_first and plinth.seq in on_later  # Plinth is on both letters
    # each unpaid stage once, from the first letter that shows it
    want = 0.0
    for seq in on_first | on_later:
        due = plinth.due_date if seq in on_first else slab.due_date
        one = await demand_interest.block(db, c, ledger, None, TODAY, {seq}, None, {seq: due})
        want += one["payable"]
    total = await demand_interest.for_case(db, c, ledger, TODAY)
    latest = await db.scalar(
        select(Demand).where(Demand.case_id == case, Demand.stage_seq == slab.seq)
    )
    # the latest letter carries Plinth's interest from its first letter (manager's working, 28 Dec)
    assert (
        total["payable"]
        == (await demand_interest.for_demand(db, c, ledger, latest, TODAY))["payable"]
    )
    nd = await db.get(Demand, latest.id)
    carried = await demand_interest.carried_before(
        db, c, ledger, nd, demand_interest.letter_stages(ledger, nd, TODAY)
    )
    assert carried["gross"] > 0 and total["payable"] > carried["gross"]
    letters = (await demand_interest.for_demand(db, c, ledger, first, TODAY))["payable"] + (
        await demand_interest.for_demand(db, c, ledger, later_letter, TODAY)
    )["payable"]
    assert total["payable"] < letters  # adding up the letters would count Plinth twice
    b = await demand_interest.for_demand(db, c, ledger, later_letter, TODAY)
    assert {r["seq"]: r["days"] for r in b["rows"] if r["seq"] in (plinth.seq, slab.seq)} == {
        plinth.seq: 3,
        slab.seq: 3,
    }  # the 1st Slab letter: everything unpaid on it, from its own date


async def test_interest_counts_from_the_demand_date_once_the_due_date_has_passed(
    login_as, db, case
):
    """Manager's working (24 Dec 2026): interest is counted from the date the demand was generated,
    but only shows once its due date has passed; paid by the due date, there is none."""
    from datetime import UTC, datetime, time
    from types import SimpleNamespace

    await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    plinth.amount, plinth.gst = 4_00_000, 4_000
    await db.commit()
    c = await db.get(PostSalesCase, case)
    sent = datetime.combine(TODAY - timedelta(days=9), time(6), tzinfo=UTC)  # demand date
    dmd = SimpleNamespace(
        issued_at=sent, due_date=TODAY - timedelta(days=8), stage_seq=plinth.seq, covers=None
    )
    assert demand_interest.demand_date(dmd) == TODAY - timedelta(days=9)
    b = await demand_interest.for_demand(db, c, ledger, dmd, TODAY)
    row = next(r for r in b["rows"] if r["seq"] == plinth.seq)
    assert row["days"] == 9  # from the demand date, not the due date
    assert row["own_interest"] == round(demand_interest.simple(4_00_000, 10.85, 9), 2)
    # not yet past the due date: nothing shows
    early = SimpleNamespace(
        issued_at=datetime.now(UTC),
        due_date=TODAY + timedelta(days=1),
        stage_seq=plinth.seq,
        covers=None,
    )
    assert (await demand_interest.for_demand(db, c, ledger, early, TODAY))["rows"] == []
    # paid in full by the due date: none
    pays = [(dmd.due_date, None, 4_04_000, False)]
    on_time = demand_interest.stage_interest(
        SimpleNamespace(amount=4_00_000, gst=4_000, due_date=dmd.due_date),
        pays,
        TODAY,
        10.85,
        18,
        None,
        demand_interest.demand_date(dmd),
    )
    assert on_time is None or (on_time["own_interest"], on_time["gst_interest"]) == (0, 0)


def test_after_a_part_payment_interest_on_the_rest_starts_the_next_day():
    """Manager's working (24 Dec 2026): if a demand is part paid, interest on what is left starts the
    day after the payment. DMD-00057: dated 16-12, part paid 16-12, Rs 48,000 left; on 22-12 that is
    5 days (from 17-12): 48,000 x 10.85% / 365 x 5 = Rs 71.34."""
    from types import SimpleNamespace

    sim = demand_interest.simple
    demand_on, due = TODAY - timedelta(days=6), TODAY - timedelta(days=5)
    item = SimpleNamespace(seq=7, name="4th Slab", amount=2_10_000, gst=0, due_date=due)
    paid_on_demand_date = demand_interest.stage_interest(
        item, [(demand_on, None, 1_62_000, False)], TODAY, 10.85, 18, None, demand_on
    )
    assert paid_on_demand_date["days"] == 5 and paid_on_demand_date["own_unpaid"] == 48_000
    assert paid_on_demand_date["own_interest"] == round(sim(48_000, 10.85, 5), 2) == 71.34

    # part paid after the due date: only what is left, from the day after that payment
    paid_on = TODAY - timedelta(days=3)
    late = demand_interest.stage_interest(
        item, [(paid_on, None, 1_05_000, False)], TODAY, 10.85, 18, None, demand_on
    )
    assert late["days"] == 2 and late["interest_from"] == (paid_on + timedelta(days=1)).isoformat()
    assert late["own_interest"] == round(sim(1_05_000, 10.85, 2), 2)

    # a payment before the demand date only reduces what is unpaid: days still from the demand date
    early = demand_interest.stage_interest(
        item,
        [(demand_on - timedelta(days=2), None, 1_05_000, False)],
        TODAY,
        10.85,
        18,
        None,
        demand_on,
    )
    assert early["days"] == 6 and early["own_unpaid"] == 1_05_000


async def test_dmd_00063_carries_the_earlier_letters_interest(login_as, db, case):
    """Manager's working (28 Dec 2026, Harsh): the earlier letter's interest (Rs 4,414.30) is carried
    into DMD-00063, and each day of delay adds interest on the unpaid Rs 9,89,250 (and on the carried
    interest too): one day -> 4,414 + 9,89,250 x 10.85% / 365 (294.06) = 4,708 (+ GST lines)."""
    from datetime import UTC, datetime, time

    await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    plinth.amount, plinth.gst = 9_89_250, 9_000
    await db.commit()

    def sent(days_ago):
        return datetime.combine(TODAY - timedelta(days=days_ago), time(6), tzinfo=UTC)

    old = Demand(  # the earlier letter, replaced
        case_id=case,
        stage_seq=plinth.seq,
        stage_name="Plinth",
        stage_amount=1,
        previous_dues=0,
        total_due=1,
        demanded_on=TODAY - timedelta(days=7),
        due_date=TODAY - timedelta(days=6),
        status=DemandStatus.cancelled,
        cancel_reason="Revised after part payment",
        cancelled_at=sent(1),
        issued_at=sent(7),
    )
    db.add(old)
    await db.flush()
    new = Demand(
        case_id=case,
        stage_seq=plinth.seq,
        stage_name="Plinth",
        stage_amount=1,
        previous_dues=0,
        total_due=1,
        demanded_on=TODAY - timedelta(days=1),
        due_date=TODAY - timedelta(days=1),
        status=DemandStatus.issued,
        issued_at=sent(1),
        supersedes_id=old.id,
    )
    db.add(new)
    await db.commit()
    c = await db.get(PostSalesCase, case)
    on_letter = demand_interest.letter_stages(ledger, new, TODAY)
    carried = await demand_interest.carried_before(db, c, ledger, new, on_letter)
    sim = demand_interest.simple
    # the old letter's interest: 6 days (its demand date to the new one's) on all that was unpaid
    av_old = round(sim(9_89_250, 10.85, 5), 2)  # to the day before the new letter
    assert carried["own"] >= av_old and carried["gross"] > 0
    b = await demand_interest.for_demand(db, c, ledger, new, TODAY)
    row = next(r for r in b["rows"] if r.get("carried"))
    own = next(r for r in b["rows"] if r["seq"] == plinth.seq)
    assert own["days"] == 1 and own["own_interest"] == round(sim(9_89_250, 10.85, 1), 2) == 294.06
    assert row["compound_interest"] == round(sim(carried["gross"], 10.85, 1), 2)
    one_day = row["compound_interest"] + sum(
        r["own_interest"] + r["gst_interest"] for r in b["rows"] if not r.get("carried")
    )  # every unpaid amount on the letter, 1 day, plus interest on the carried interest
    assert abs(b["payable"] - (carried["gross"] + one_day * 1.18)) < 0.05


async def test_interest_built_up_before_a_part_payment_is_carried_into_the_revised_letter(
    login_as, db, case
):
    """DMD-00063 (Harsh): DMD-00058 was sent, its due date passed, then a part payment (RCT-00051)
    and a revised letter. The interest built up on DMD-00058 until then (Rs 4,414.30 for Harsh) is
    carried into DMD-00063 in full -- the part payment only reduces what is unpaid from that day."""
    fin, chk = await approved_ledger(login_as, case)
    ledger, plinth = await overdue_plinth(db, case)
    plinth.amount, plinth.gst = 10_00_000, 10_000
    await db.commit()
    old_on, old_due = TODAY - timedelta(days=12), TODAY - timedelta(days=11)
    paid_on, new_on = TODAY - timedelta(days=6), TODAY - timedelta(days=5)
    await pay(fin, chk, case, 5_05_000, "RCT-PART", stage=plinth.seq, days_ago=6)  # half, late
    old = Demand(
        case_id=case,
        stage_seq=plinth.seq,
        stage_name="Plinth",
        stage_amount=1,
        previous_dues=0,
        total_due=1,
        demanded_on=old_on,
        due_date=old_due,
        status=DemandStatus.cancelled,
        cancel_reason="Revised after part payment",
        cancelled_at=sent_on(new_on),
        issued_at=sent_on(old_on),
    )
    db.add(old)
    await db.flush()
    new = Demand(
        case_id=case,
        stage_seq=plinth.seq,
        stage_name="Plinth",
        stage_amount=1,
        previous_dues=0,
        total_due=1,
        demanded_on=old_on,
        due_date=new_on + timedelta(days=1),
        status=DemandStatus.issued,
        issued_at=sent_on(new_on),
        supersedes_id=old.id,
        revised_for="part_payment",
    )
    db.add(new)
    await db.commit()
    new_id = new.id
    db.expire_all()
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    c = await db.get(PostSalesCase, case)
    new = await db.get(Demand, new_id)
    carried = await demand_interest.carried_before(
        db, c, ledger, new, demand_interest.letter_stages(ledger, new, TODAY)
    )
    sim = demand_interest.simple
    # Plinth on the old letter: all of it from its demand date to the payment, then half until the
    # revised letter's date (other unpaid instalments on that letter are carried too)
    # all of it until the day before the payment (the payment's day isn't charged)
    plinth_av = sim(10_00_000, 10.85, (paid_on - old_on).days - 1)
    assert carried["own"] >= round(plinth_av, 2) - 0.05
    assert carried["gross"] > round(plinth_av * 1.18, 2)  # not wiped by the part payment


async def test_dmd_00063_harsh_matches_the_managers_working(login_as, db, case):
    """Harsh (case 12): DMD-00058 sent 16-12 (due 17-12) for Rs 24,75,000; RCT-00051 Rs 15,00,000 on
    23-12 across Registration..3rd Slab (+ Rs 1,500 GST); DMD-00063 sent 23-12, due 24-12. On 25-12
    (1 day late) the manager has 4,414.30 (24,75,000 x 10.85% / 365 x 6, 16-12 to 22-12) + 294.06
    (9,89,250 for 1 day, from 24-12) = 4,708 on the agreement value."""
    from app.models.agreement import Agreement

    fin, chk = await approved_ledger(login_as, case)
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    stages = sorted(ledger.schedule, key=lambda x: x.seq)
    old_on = TODAY - timedelta(days=9)  # "16-12"
    paid_on = new_on = TODAY - timedelta(days=2)  # "23-12"
    booking, letter = stages[0], stages[1:10]
    for k, i in enumerate(letter):
        i.amount, i.gst = (450_000, 4_500) if k < 2 else (225_000, 2_250)
        i.demanded_on, i.due_date = old_on, new_on + timedelta(days=1)
    booking.amount, booking.gst = 0, 0  # Harsh's booking is paid in full
    db.add(Agreement(case_id=case, status="registered", registered_on=old_on))
    await db.commit()
    seqs = [i.seq for i in letter]
    body = {
        **rec(15_00_000, ref="RCT-51"),
        "received_on": paid_on.isoformat(),
        "source": "own",
        "matches": [
            {"stage_seq": s, "amount": a}
            for s, a in zip(seqs[:5], [454_500, 454_500, 227_250, 227_250, 136_500], strict=True)
        ],
    }
    r = await fin.post(URL.format(case), json=body)
    assert r.status_code == 201, r.text
    rid = next(x["id"] for x in r.json()["receipts"] if x["reference"] == "RCT-51")
    assert (await chk.post(f"{URL.format(case)}/{rid}/confirm")).status_code == 200
    await pay(fin, chk, case, 1_500, "RCT-52", stage=seqs[4], days_ago=2, source="gst")
    old = Demand(
        case_id=case,
        stage_seq=seqs[-1],
        stage_name="Registration..7th Slab",
        stage_amount=1,
        previous_dues=0,
        total_due=1,
        demanded_on=old_on,
        due_date=old_on + timedelta(days=1),
        status=DemandStatus.cancelled,
        cancel_reason="Revised after part payment",
        cancelled_at=sent_on(new_on),
        issued_at=sent_on(old_on),
        covers=seqs,
    )
    db.add(old)
    await db.flush()
    new = Demand(
        case_id=case,
        stage_seq=seqs[-1],
        stage_name="Registration..7th Slab",
        stage_amount=1,
        previous_dues=0,
        total_due=1,
        demanded_on=old_on,
        due_date=new_on + timedelta(days=1),
        status=DemandStatus.issued,
        issued_at=sent_on(new_on),
        covers=seqs,
        supersedes_id=old.id,
        version=2,
    )
    db.add(new)
    await db.commit()
    new_id = new.id
    db.expire_all()
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    c = await db.get(PostSalesCase, case)
    nd = await db.get(Demand, new_id)
    b = await demand_interest.for_demand(db, c, ledger, nd, TODAY)
    carried = next(r for r in b["rows"] if r.get("carried"))
    own = [r for r in b["rows"] if not r.get("carried")]
    assert b["carried"] > 0
    unpaid = sum(r["own_unpaid"] for r in own)
    assert abs(unpaid - 9_89_250) < 2_000  # AV left after RCT-51 (its GST split aside)
    assert {r["days"] for r in own} == {1} and carried["days"] == 1  # from 24-12, the day after
    own_av = sum(r["own_interest"] for r in own)
    carried_av = carried["own_interest"] - carried["compound_interest"]
    assert round(carried_av, 2) == 4_414.32  # 24,75,000 x 10.85% / 365 x 6
    assert round(carried_av + own_av) in (4_708, 4_707, 4_709)  # the manager's 4,708
