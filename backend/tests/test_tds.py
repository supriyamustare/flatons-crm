"""TDS (s.194-IA): the buyer's Form 26QB payment recorded as a credit, Form 16B before confirmation, and the
expected-vs-credited reconciliation (also in MIS)."""

import pytest

from app.models import Role
from app.services import tds as svc
from tests import test_ledger
from tests.conftest import blank_pdf
from tests.test_ledger import PAID, TODAY, generated
from tests.test_payments import checker, rec, receipts

case = test_ledger.case


def tds_in(amount, ack="AB12345678", pan="ABCDE1234F", **kw):
    return {
        "amount": amount,
        "deposited_on": TODAY.isoformat(),
        "ack_no": ack,
        "buyer_pan": pan,
        **kw,
    }


@pytest.fixture
def over_threshold(monkeypatch):
    """The test flat is Rs 32.25 lakh; treat it as over the threshold."""
    monkeypatch.setattr(svc, "THRESHOLD", 3_000_000)


def test_financial_year():
    from datetime import date

    assert svc.financial_year(date(2026, 3, 31)) == "2025-26"
    assert svc.financial_year(date(2026, 4, 1)) == "2026-27"


async def test_below_50_lakh_no_tds_is_expected(login_as, case):
    fin, _, _ = await generated(login_as, case)
    t = (await fin.get(f"/api/post-sales/cases/{case}/tds")).json()
    assert t["applicable"] is False and t["expected"] == 0 and t["shortfall"] == 0
    assert t["agreement_value"] == 3_225_000 and t["can_record"] is True


async def test_record_certificate_confirm(login_as, case, over_threshold):
    fin, _, _ = await generated(login_as, case)
    base = f"/api/post-sales/cases/{case}/tds"
    t = (await fin.get(base)).json()
    # the booking amount (Rs 3,22,500, waiting for confirmation) is principal: 1% of it is expected
    assert t["applicable"] is True and t["principal_paid"] == PAID
    assert t["expected"] == 3_225 and t["shortfall"] == 3_225 and t["entries"] == []

    # the ordinary receipt form can't take TDS
    r = await fin.post(
        f"/api/post-sales/cases/{case}/receipts",
        json=rec(3_225, mode="other", ref="AB1", source="tds"),
    )
    assert r.status_code == 422 and "Record TDS" in r.text

    assert (await fin.post(base, json=tds_in(3_225, pan="ABCDE12345"))).status_code == 422
    assert (await fin.post(base, json=tds_in(3_225, ack="AB-12"))).status_code == 422
    big = await fin.post(base, json=tds_in(400_000))
    assert big.status_code == 422 and "check the amount" in big.text

    r = await fin.post(base, json=tds_in(3_225, ack="ab 1234 5678", pan="abcde1234f"))
    assert r.status_code == 201, r.text
    t = r.json()
    e = t["entries"][0]
    assert (
        e["ack_no"] == "AB12345678" and e["buyer_pan"] == "ABCDE1234F" and e["status"] == "recorded"
    )
    assert e["certificate"] is False and e["can_upload"] is True
    assert t["awaiting"] == 3_225 and t["shortfall"] == 0 and t["certificates_missing"] == 1
    dup = await fin.post(base, json=tds_in(3_225, ack="AB12345678"))
    assert dup.status_code == 409 and e["receipt_no"] in dup.text

    # the receipts list shows it as TDS; the approver can't confirm it before the Form 16B is uploaded
    chk = await checker(login_as)
    row = next(x for x in (await receipts(chk, case))["receipts"] if x["id"] == e["receipt_id"])
    assert (
        row["source"] == "tds"
        and row["tds"]["certificate"] is False
        and row["can_confirm"] is False
    )
    confirm = f"/api/post-sales/cases/{case}/receipts/{e['receipt_id']}/confirm"
    r = await chk.post(confirm)
    assert r.status_code == 422 and "Form 16B" in r.text

    cert = f"{base}/{e['receipt_id']}/certificate"
    bad = await fin.post(
        cert, files={"file": ("16b.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64, "image/png")}
    )
    assert bad.status_code == 422
    r = await fin.post(
        cert,
        files={"file": ("Form16B.pdf", blank_pdf(), "application/pdf")},
        data={"form16b_no": "abcdefg"},
    )
    assert r.status_code == 200, r.text
    e = r.json()["entries"][0]
    assert (
        e["certificate"] is True and e["form16b_no"] == "ABCDEFG" and e["certificate_url"] == cert
    )
    got = await chk.get(cert)
    assert got.status_code == 200 and got.content.startswith(b"%PDF")

    assert (await chk.post(confirm)).status_code == 200
    t = (await fin.get(base)).json()
    assert t["verified"] == 3_225 and t["awaiting"] == 0 and t["certificates_missing"] == 0
    assert t["entries"][0]["can_upload"] is False
    # a confirmed TDS credit counts as the customer's money in the balances
    bal = (await receipts(fin, case))["balances"]
    assert bal["received_own"] == 3_225 and bal["received"] == 3_225
    late = await fin.post(cert, files={"file": ("again.pdf", blank_pdf(), "application/pdf")})
    assert late.status_code == 422


async def test_roles_and_mis(login_as, case, over_threshold):
    fin, _, _ = await generated(login_as, case)
    base = f"/api/post-sales/cases/{case}/tds"
    ex, _ = await login_as(Role.postsales_exec)
    assert (await ex.get(base)).status_code == 200
    assert (await ex.post(base, json=tds_in(3_225))).status_code == 403
    chk = await checker(login_as)
    assert (
        await chk.post(base, json=tds_in(3_225))
    ).status_code == 403  # the approver doesn't record

    mgmt, _ = await login_as(Role.management)
    f = (await mgmt.get("/api/mis/reports/finance")).json()
    assert "tax_tds" not in f["not_available"]
    row = next(r for r in f["tds"] if r["case_id"] == case)
    assert row["expected"] == 3_225 and row["shortfall"] == 3_225 and row["verified"] == 0
    exp = await mgmt.get("/api/mis/export/finance/tds")
    assert exp.status_code == 200 and "shortfall" in exp.text.splitlines()[0]
