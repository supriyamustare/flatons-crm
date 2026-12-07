"""Credit notes, debit notes and waivers: proposed by finance, approved by someone else, then applied to the
approved ledger (a new version) or, for interest waivers, taken off the interest in demand letters."""

import pytest

from app.models import PostSalesCase, Role
from app.services import demand_interest
from app.services.adjustments import interest_waivers
from tests import test_ledger
from tests.test_demand_interest import overdue_plinth
from tests.test_demands import approved_ledger
from tests.test_ledger import TODAY

case = test_ledger.case


def url(case_id, tail=""):
    return f"/api/post-sales/cases/{case_id}/adjustments{tail}"


async def ledger(c, case_id):
    return (await c.get(f"/api/post-sales/cases/{case_id}/ledger")).json()


async def test_credit_note_on_a_stage_moves_agreement_value_and_gst(login_as, case):
    fin, chk = await approved_ledger(login_as, case)
    before = await ledger(fin, case)
    last = before["schedule"][-1]
    s = (await fin.get(url(case))).json()
    assert s["can_propose"] is True and s["ledger_status"] == "approved" and s["items"] == []

    r = await fin.post(
        url(case),
        json={
            "kind": "credit_note",
            "target": "stage",
            "stage_seq": last["seq"],
            "amount": 100_000,
            "reason": "Festive offer",
        },
    )
    assert r.status_code == 201, r.text
    a = r.json()["items"][0]
    assert a["number"].startswith("CN-") and a["status"] == "pending" and a["gst"] == 1_000
    assert a["what"] == last["name"] and a["can_decide"] is False and a["can_cancel"] is True
    assert (await ledger(fin, case))["totals"][
        "agreement_value"
    ] == 3_225_000  # nothing changes yet

    assert (
        await fin.post(url(case, f"/{a['id']}/approve"), json={})
    ).status_code == 403  # finance isn't a checker
    s = (await chk.get(url(case))).json()
    assert s["items"][0]["can_decide"] is True and s["can_propose"] is False
    r = await chk.post(url(case, f"/{a['id']}/approve"), json={"note": "OK as per offer letter"})
    assert r.status_code == 200, r.text
    a = r.json()["items"][0]
    assert a["status"] == "approved" and a["ledger_version"] == before["version"] + 1

    led = await ledger(fin, case)
    t = led["totals"]
    assert t["agreement_value"] == 3_125_000 and t["gst"] == 31_250 == t["schedule_gst"]
    assert (
        led["status"] == "approved"
        and led["version"] == before["version"] + 1
        and led["problems"] == []
    )
    assert led["schedule"][-1]["amount"] == last["amount"] - 100_000
    assert led["schedule"][-1]["gst"] == last["gst"] - 1_000
    assert any(
        c["head"] == "discount" and c["amount"] == -100_000 and c["label"].startswith(a["number"])
        for c in led["charges"]
    )
    again = await chk.post(url(case, f"/{a['id']}/approve"), json={})
    assert again.status_code == 409


async def test_debit_note_on_a_stage_and_charge_notes(login_as, case):
    fin, chk = await approved_ledger(login_as, case)
    last = (await ledger(fin, case))["schedule"][-1]
    no_head = await fin.post(
        url(case),
        json={
            "kind": "debit_note",
            "target": "stage",
            "stage_seq": last["seq"],
            "amount": 300_000,
            "reason": "Extra parking",
        },
    )
    assert no_head.status_code == 422 and "parking" in no_head.text
    r = await fin.post(
        url(case),
        json={
            "kind": "debit_note",
            "target": "stage",
            "stage_seq": last["seq"],
            "head": "parking",
            "amount": 300_000,
            "reason": "Extra parking",
        },
    )
    dn = r.json()["items"][0]
    assert (
        dn["number"].startswith("DN-")
        and dn["gst"] == 3_000
        and dn["what"] == f"{last['name']} (Parking)"
    )

    # charges: credit legal, more than it is, debit other, waive the rest of legal
    over = await fin.post(
        url(case),
        json={
            "kind": "credit_note",
            "target": "charge",
            "head": "legal",
            "amount": 20_000,
            "reason": "x" * 5,
        },
    )
    assert over.status_code == 422 and "only Rs 10,000" in over.text
    cn = (
        await fin.post(
            url(case),
            json={
                "kind": "credit_note",
                "target": "charge",
                "head": "legal",
                "amount": 4_000,
                "reason": "Legal fee revised",
            },
        )
    ).json()["items"][0]
    other = (
        await fin.post(
            url(case),
            json={
                "kind": "debit_note",
                "target": "charge",
                "head": "other",
                "amount": 5_000,
                "reason": "Name change fee",
            },
        )
    ).json()["items"][0]
    for x in (dn, cn, other):
        assert (await chk.post(url(case, f"/{x['id']}/approve"), json={})).status_code == 200
    led = await ledger(fin, case)
    heads = {}
    for c in led["charges"]:
        heads[c["head"]] = heads.get(c["head"], 0) + c["amount"]
    assert (
        heads["parking"] == 300_000
        and heads["gst"] == 35_250
        and heads["legal"] == 6_000
        and heads["other"] == 5_000
    )
    assert led["problems"] == [] and led["schedule"][-1]["gst"] == last["gst"] + 3_000
    wv = (
        await fin.post(
            url(case),
            json={
                "kind": "waiver",
                "target": "charge",
                "head": "legal",
                "amount": 6_000,
                "reason": "Waived by management",
            },
        )
    ).json()["items"][0]
    assert wv["number"].startswith("WV-")
    assert (await chk.post(url(case, f"/{wv['id']}/approve"), json={})).status_code == 200
    assert "legal" not in {c["head"] for c in (await ledger(fin, case))["charges"]}


async def test_rules_reject_withdraw_and_who(login_as, case):
    fin, chk = await approved_ledger(login_as, case)
    led = await ledger(fin, case)
    booking = led["schedule"][0]  # the booking amount receipt is matched to it
    r = await fin.post(
        url(case),
        json={
            "kind": "credit_note",
            "target": "stage",
            "stage_seq": booking["seq"],
            "amount": 5_000,
            "reason": "Rounding",
        },
    )
    assert r.status_code == 422 and "are matched to Booking" in r.text
    r = await fin.post(
        url(case),
        json={
            "kind": "waiver",
            "target": "stage",
            "stage_seq": led["schedule"][-1]["seq"],
            "amount": 1_000,
            "reason": "Nope",
        },
    )
    assert r.status_code == 422 and "credit note" in r.text
    r = await fin.post(
        url(case),
        json={
            "kind": "credit_note",
            "target": "interest",
            "stage_seq": 2,
            "waive_pct": 50,
            "reason": "Nope",
        },
    )
    assert r.status_code == 422 and "Only a waiver" in r.text
    r = await fin.post(
        url(case),
        json={
            "kind": "credit_note",
            "target": "charge",
            "head": "base_price",
            "amount": 1_000,
            "reason": "Nope",
        },
    )
    assert r.status_code == 422 and "statutory or other" in r.text

    a = (
        await fin.post(
            url(case),
            json={
                "kind": "credit_note",
                "target": "charge",
                "head": "legal",
                "amount": 1_000,
                "reason": "Revised",
            },
        )
    ).json()["items"][0]
    bad = await chk.post(url(case, f"/{a['id']}/reject"), json={"note": ""})
    assert bad.status_code == 422
    r = await chk.post(url(case, f"/{a['id']}/reject"), json={"note": "No approval mail"})
    assert (
        r.json()["items"][0]["status"] == "rejected"
        and r.json()["items"][0]["check_note"] == "No approval mail"
    )
    b = (
        await fin.post(
            url(case),
            json={
                "kind": "credit_note",
                "target": "charge",
                "head": "legal",
                "amount": 1_000,
                "reason": "Revised again",
            },
        )
    ).json()["items"][0]
    assert (await chk.post(url(case, f"/{b['id']}/cancel"))).status_code == 403  # not theirs
    assert (await fin.post(url(case, f"/{b['id']}/cancel"))).json()["items"][0][
        "status"
    ] == "cancelled"
    assert {c["head"]: c["amount"] for c in (await ledger(fin, case))["charges"]}["legal"] == 10_000

    # an admin can't approve their own proposal; others can't propose at all
    adm, _ = await login_as(Role.admin)
    c = (
        await adm.post(
            url(case),
            json={
                "kind": "credit_note",
                "target": "charge",
                "head": "legal",
                "amount": 500,
                "reason": "Admin's own",
            },
        )
    ).json()["items"][0]
    r = await adm.post(url(case, f"/{c['id']}/approve"), json={})
    assert r.status_code == 403 and "Someone other" in r.text
    ex, _ = await login_as(Role.postsales_exec)
    assert (await ex.get(url(case))).status_code == 200
    assert (
        await ex.post(
            url(case),
            json={
                "kind": "credit_note",
                "target": "charge",
                "head": "legal",
                "amount": 500,
                "reason": "Exec",
            },
        )
    ).status_code == 403


async def test_not_while_the_ledger_is_a_draft(login_as, case):
    fin, _, _ = await test_ledger.generated(login_as, case)
    r = await fin.post(
        url(case),
        json={
            "kind": "credit_note",
            "target": "charge",
            "head": "legal",
            "amount": 500,
            "reason": "Too early",
        },
    )
    assert r.status_code == 422 and "change it directly" in r.text
    assert (await fin.get(url(case))).json()["can_propose"] is False


def test_largest_interest_waiver_counts():
    from types import SimpleNamespace as N

    rows = [
        N(target="interest", stage_seq=3, waive_pct=25),
        N(target="interest", stage_seq=3, waive_pct=60),
        N(target="stage", stage_seq=4, waive_pct=None),
    ]
    assert interest_waivers(rows) == {3: 60.0}


async def fresh(db, case_id):
    from sqlalchemy import select

    from app.models.ledger import Ledger

    db.expunge_all()
    return await db.get(PostSalesCase, case_id), await db.scalar(
        select(Ledger).where(Ledger.case_id == case_id)
    )


async def test_interest_waiver_in_demand_letters(login_as, db, case):
    fin, chk = await approved_ledger(login_as, case)
    led_obj, plinth = await overdue_plinth(db, case)
    pseq = plinth.seq
    c = await db.get(PostSalesCase, case)
    full = next(
        r
        for r in (await demand_interest.block(db, c, led_obj, pseq + 1, TODAY))["rows"]
        if r["stage"] == "Plinth"
    )
    before = (await ledger(fin, case))["version"]
    a = (
        await fin.post(
            url(case),
            json={
                "kind": "waiver",
                "target": "interest",
                "stage_seq": pseq,
                "waive_pct": 50,
                "reason": "Delay due to bank",
            },
        )
    ).json()["items"][0]
    assert a["what"] == "50% of the interest on Plinth"
    assert (await chk.post(url(case, f"/{a['id']}/approve"), json={})).status_code == 200
    assert (await ledger(fin, case))["version"] == before  # interest isn't in the ledger
    c, led_obj = await fresh(db, case)
    row = next(
        r
        for r in (await demand_interest.block(db, c, led_obj, pseq + 1, TODAY))["rows"]
        if r["stage"] == "Plinth"
    )
    assert row["waived_pct"] == 50 and row["own_interest"] == pytest.approx(
        full["own_interest"] / 2, abs=0.01
    )
    full_waiver = (
        await fin.post(
            url(case),
            json={
                "kind": "waiver",
                "target": "interest",
                "stage_seq": pseq,
                "waive_pct": 100,
                "reason": "Fully waived",
            },
        )
    ).json()["items"][0]
    await chk.post(url(case, f"/{full_waiver['id']}/approve"), json={})
    c, led_obj = await fresh(db, case)
    assert all(
        r["stage"] != "Plinth"
        for r in (await demand_interest.block(db, c, led_obj, pseq + 1, TODAY))["rows"]
    )

    mgmt, _ = await login_as(Role.management)
    f = (await mgmt.get("/api/mis/reports/finance")).json()
    assert "waivers" not in f["not_available"]
    refs = {r["reference"]: r for r in f["adjustments"]}
    assert refs[a["number"]]["kind"] == "Waiver" and refs[a["number"]]["status"] == "approved"
