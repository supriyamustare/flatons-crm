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
    gst_part = round(PAID * booking["gst"] / (booking["amount"] + booking["gst"]))
    h = by_head(led)
    assert h["base_price"]["paid"] == PAID - gst_part and h["base_price"]["balance"] == h[
        "base_price"
    ]["amount"] - (PAID - gst_part)
    assert h["gst"]["paid"] == gst_part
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
