"""Paid from: GST payment. The customer's own money, but it clears a stage's GST before
its principal."""

from sqlalchemy import select

from app.models import PostSalesCase, Role
from app.models.ledger import Ledger
from app.models.payment import Receipt
from app.services import demand_doc, demand_interest, payments, receipt_doc
from tests import test_ledger
from tests.test_ledger import PAID, TODAY, generated
from tests.test_payments import rec, receipts

case = test_ledger.case


def test_gst_payments_clear_gst_first():
    s = payments.split
    assert s(1000, 50, 1050, 0) == (1000, 50)  # ordinary payment: principal first, then GST
    assert s(1000, 50, 30, 0) == (30, 0)
    assert s(1000, 50, 50, 50) == (0, 50)  # GST payment: GST first
    assert s(1000, 50, 30, 30) == (0, 30)
    assert s(1000, 50, 100, 100) == (50, 50)  # more than the GST: the rest to the principal
    assert s(1000, 50, 1050, 50) == (1000, 50)


async def confirmed_gst_receipt(login_as, db, case_id, amount, stage_seq):
    fin, _, _ = await generated(login_as, case_id)
    chk, _ = await login_as(Role.finance_approver)
    for r0 in (await receipts(fin, case_id))["receipts"]:  # the booking amount
        await chk.post(f"/api/post-sales/cases/{case_id}/receipts/{r0['id']}/confirm")
    body = {
        **rec(amount, ref="UTR-GST1", matches=[{"stage_seq": stage_seq, "amount": amount}]),
        "source": "gst",
    }
    r = await fin.post(f"/api/post-sales/cases/{case_id}/receipts", json=body)
    assert r.status_code == 201, r.text
    rid = next(x["id"] for x in r.json()["receipts"] if x["reference"] == "UTR-GST1")
    await chk.post(f"/api/post-sales/cases/{case_id}/receipts/{rid}/confirm")
    return fin, rid


async def test_recorded_listed_and_counted_as_own_money(login_as, db, case):
    fin, rid = await confirmed_gst_receipt(login_as, db, case, 3_225, 1)  # the Booking stage's GST
    listed = next(x for x in (await receipts(fin, case))["receipts"] if x["id"] == rid)
    assert listed["source"] == "gst"
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    pos = payments.position(
        ledger, list(await db.scalars(select(Receipt).where(Receipt.case_id == case)))
    )
    assert pos["received_gst"] == 3_225 and pos["received_own"] == PAID + 3_225
    # the receipt document puts it against GST
    rows = await receipt_doc.rows_for(db, await db.get(Receipt, rid))
    assert rows == [{"name": "Booking", "cons": 0, "gst": 3_225}]


async def test_a_gst_payment_before_the_principal_counts_as_gst_received(login_as, db, case):
    fin, rid = await confirmed_gst_receipt(
        login_as, db, case, 3_225, 3
    )  # Plinth's GST, principal not yet paid
    ledger0 = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    plinth = next(i for i in ledger0.schedule if i.seq == 3)
    plinth.demanded_on = plinth.due_date = TODAY
    await db.commit()
    c = await db.get(PostSalesCase, case)
    from app.services.demands import receipts_for

    f = demand_doc.figures(ledger0, await receipts_for(db, c.id), 3, TODAY)
    # Plinth's GST is paid by the GST payment (GST first); the booking payment covers the booking
    # stage's consideration and GST in its own ratio (proportionally)
    booking = next(i for i in ledger0.schedule if i.seq == 1)
    cons, gst = demand_interest.paid_split(booking.amount, booking.gst, [(TODAY, 0, PAID, False)])
    assert f["gst_received"] == 3_225 + gst
    assert f["received"] == cons and cons + gst == PAID
