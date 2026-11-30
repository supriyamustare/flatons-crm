from app.models import Role
from tests import test_ledger
from tests.test_demands import approved_ledger
from tests.test_ledger import PAID
from tests.test_payments import rec

case = test_ledger.case


def by_head(led):
    return {c["head"]: c for c in led["charges"]}


async def test_payments_come_off_the_base_price_and_gst_not_the_total(login_as, case):
    fin, chk = await approved_ledger(login_as, case)
    led = (await fin.get(f"/api/post-sales/cases/{case}/ledger")).json()
    assert all(
        c["paid"] == 0 and c["balance"] == c["amount"] for c in led["charges"]
    )  # the booking receipt isn't confirmed yet
    rid = (await chk.get(f"/api/post-sales/cases/{case}/receipts")).json()["receipts"][0]["id"]
    await chk.post(f"/api/post-sales/cases/{case}/receipts/{rid}/confirm")
    led = (await fin.get(f"/api/post-sales/cases/{case}/ledger")).json()
    booking = led["schedule"][0]
    assert (
        booking["paid"] == PAID and booking["balance"] == booking["amount"] + booking["gst"] - PAID
    )
    h = by_head(led)
    assert (
        h["base_price"]["paid"] == PAID
        and h["base_price"]["balance"] == h["base_price"]["amount"] - PAID
    )  # all of it off the agreement cost
    assert h["gst"]["paid"] == 0  # GST only once the agreement cost is fully paid
    b = led["balances"]
    assert (b["agreement_value"], b["agreement_paid"], b["agreement_balance"]) == (
        led["totals"]["agreement_value"],
        PAID,
        led["totals"]["agreement_value"] - PAID,
    )
    assert h["stamp_duty"]["paid"] == 0 and h["stamp_duty"]["balance"] == h["stamp_duty"]["amount"]
    assert sum(c["paid"] for c in led["charges"]) == PAID  # every rupee received is shown once
    for c in led["charges"]:
        assert c["paid"] + c["balance"] == c["amount"]


async def test_stamp_duty_payments_come_off_stamp_duty_only(login_as, case):
    fin, chk = await approved_ledger(login_as, case)
    led = (await fin.get(f"/api/post-sales/cases/{case}/ledger")).json()
    sd = by_head(led)["stamp_duty"]["amount"]
    r = await fin.post(
        f"/api/post-sales/cases/{case}/receipts",
        json=rec(sd, ref="UTR-SD", matches=[{"charge_head": "stamp_duty", "amount": sd}]),
    )
    rid = max(x["id"] for x in r.json()["receipts"])
    await chk.post(f"/api/post-sales/cases/{case}/receipts/{rid}/confirm")
    h = by_head((await fin.get(f"/api/post-sales/cases/{case}/ledger")).json())
    assert h["stamp_duty"]["paid"] == sd and h["stamp_duty"]["balance"] == 0
    assert h["base_price"]["paid"] == 0  # the booking receipt is still unconfirmed


async def test_the_ocr_tab_shows_the_same_charges(login_as, case):
    fin, chk = await approved_ledger(login_as, case)
    rid = (await chk.get(f"/api/post-sales/cases/{case}/receipts")).json()["receipts"][0]["id"]
    await chk.post(f"/api/post-sales/cases/{case}/receipts/{rid}/confirm")
    led = (await fin.get(f"/api/post-sales/cases/{case}/ledger")).json()
    pse, _ = await login_as(Role.postsales_exec)
    ocr = (await pse.get(f"/api/post-sales/cases/{case}/ocr")).json()
    assert [(c["head"], c["amount"], c["paid"], c["balance"]) for c in ocr["charges"]] == [
        (c["head"], c["amount"], c["paid"], c["balance"]) for c in led["charges"]
    ]


def test_gst_only_after_the_agreement_cost_is_paid():
    from types import SimpleNamespace as N

    from app.models.ledger import ChargeHead
    from app.services.ledger import paid_breakdown

    led = N(
        charges=[
            N(id=1, head=ChargeHead.base_price, amount=900),
            N(id=2, head=ChargeHead.parking, amount=100),
            N(id=3, head=ChargeHead.gst, amount=10),
            N(id=4, head=ChargeHead.stamp_duty, amount=60),
        ],
        schedule=[N(seq=1, amount=500, gst=5), N(seq=2, amount=500, gst=5)],
    )
    c, st = paid_breakdown(led, {1: 505, 2: 300}, {})
    assert (c[1], c[2], c[3], c[4]) == (805, 0, 0, 0)  # 805 paid: all off the base price
    c, st = paid_breakdown(led, {1: 505, 2: 505}, {ChargeHead.stamp_duty: 60})
    assert (c[1], c[2], c[3], c[4]) == (
        900,
        100,
        10,
        60,
    )  # base, then parking, then GST; stamp duty its own
