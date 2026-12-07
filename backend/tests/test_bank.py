"""Bank reconciliation: statement import (CSV / Excel), duplicate protection, automatic matching by reference and
amount, suggestions, and finance's actions under maker-checker."""

import io

from sqlalchemy import func, select

from app.models import Role
from app.models.bank import BankTransaction, BankTxnStatus
from app.models.payment import Receipt, ReceiptStatus
from app.services import bank_import as imp
from tests import test_ledger
from tests.test_demands import project_id
from tests.test_ledger import PAID, TODAY, generated
from tests.test_payments import rec, receipts

case = test_ledger.case
D = TODAY.strftime("%d/%m/%y")


def statement(
    *lines: str,
    header="Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance",
) -> bytes:
    return (
        "HDFC BANK Ltd. Statement of account\nAccount No :50200012345678\n"
        + header
        + "\n"
        + "\n".join(lines)
        + "\n"
    ).encode()


async def upload(c, pid, data: bytes, name="hdfc.csv"):
    return await c.post(
        "/api/bank/statements",
        data={"project_id": str(pid)},
        files={"file": (name, data, "text/csv")},
    )


async def setup(login_as, db, case_id):
    """The ledger generated; finance records a NEFT receipt UTR HDFCN52026120345 for Rs 50,000."""
    fin, _, _ = await generated(login_as, case_id)
    r = await fin.post(
        f"/api/post-sales/cases/{case_id}/receipts", json=rec(50_000, ref="HDFCN52026120345")
    )
    assert r.status_code == 201, r.text
    rid = next(x["id"] for x in r.json()["receipts"] if x["reference"] == "HDFCN52026120345")
    return fin, await project_id(db, case_id), rid


def test_reading_statements_with_different_columns():
    lines, read, debits = imp.parse(
        statement(
            f'{D},NEFT CR-HDFC0001234-ROHIT PATIL-HDFCN52026120345,HDFCN52026120345,{D},,"2,00,000.00","12,00,000.00"',
            f"{D},BANK CHARGES,,{D},118.00,,1199882.00",
            f"{D},CHQ DEP 004512 ICICI,000000004512,{D},,587500.50,1787382.50",
            ",Opening balance,,,,,",
        ),
        "s.csv",
    )
    assert read == 3 and debits == 1 and [x.amount_paise for x in lines] == [20_000_000, 58_750_050]
    assert lines[0].reference == "HDFCN52026120345" and lines[0].balance_paise == 120_000_000
    # one Amount column with Cr/Dr, other date style
    other, _, d2 = imp.parse(
        b"Txn Date,Description,Amount,Cr/Dr,Balance\n04-12-2026,UPI/633812004571/SNEHA,287500.00,CR,100\n04-12-2026,ATM WDL,5000,DR,95\n",
        "sbi.csv",
    )
    assert (
        len(other) == 1
        and d2 == 1
        and other[0].amount_paise == 28_750_000
        and other[0].txn_date.isoformat() == "2026-12-04"
    )
    # Excel
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Statement"])
    ws.append(["Value Date", "Particulars", "Credit", "Debit", "Balance"])
    ws.append([TODAY, "RTGS ICICR52026120399 ROHIT", 395000, None, 500000])
    buf = io.BytesIO()
    wb.save(buf)
    xl, _, _ = imp.parse(buf.getvalue(), "icici.xlsx")
    assert xl[0].amount_paise == 39_500_000 and imp.references_in(xl[0].narration) == [
        "ICICR52026120399"
    ]


def test_no_header_or_wrong_file_is_refused():
    for data, name in ((b"just,some,text\n1,2,3\n", "x.csv"), (b"%PDF-1.4", "x.pdf")):
        try:
            imp.parse(data, name)
        except imp.StatementError:
            continue
        raise AssertionError(name)


async def test_import_matches_by_reference_and_never_imports_twice(login_as, db, case):
    fin, pid, rid = await setup(login_as, db, case)
    data = statement(
        f"{D},NEFT CR-ROHIT PATIL-HDFCN52026120345,HDFCN52026120345,{D},,50000.00,150000.00",
        f"{D},INT.PD:50200012345678,,{D},,812.00,150812.00",
    )
    r = await upload(fin, pid, data)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["imported"] == 2 and out["auto_matched"] == 1 and out["duplicates"] == 0
    t = await db.scalar(
        select(BankTransaction).where(BankTransaction.reference == "HDFCN52026120345")
    )
    assert t.status == BankTxnStatus.matched and t.receipt_id == rid and t.match_method == "auto"
    # the receipt shows it, but is still waiting for a finance approver: matching never confirms
    listed = next(x for x in (await receipts(fin, case))["receipts"] if x["id"] == rid)
    assert listed["bank_matched"] is True and listed["status"] == "recorded"
    # the same statement again, plus one new line: nothing doubled
    again = await upload(
        fin,
        pid,
        data[:-1]
        + f"\n{D},NEFT CR-OTHER-SBIN52026129999,SBIN52026129999,{D},,7000.00,157812.00\n".encode(),
    )
    assert again.json()["imported"] == 1 and again.json()["duplicates"] == 2
    assert await db.scalar(select(func.count()).select_from(BankTransaction)) == 3


async def test_suggestions_and_finance_actions(login_as, db, case):
    fin, pid, rid = await setup(login_as, db, case)
    # same amount, different reference: only a suggestion
    await upload(fin, pid, statement(f"{D},CHQ DEP 777111 ANITA,000777111,{D},,50000.00,1"))
    t = await db.scalar(select(BankTransaction))
    assert (
        t.status == BankTxnStatus.unmatched
        and t.suggested_receipt_id == rid
        and "Same amount" in t.suggestion
    )
    lst = (await fin.get(f"/api/bank/transactions?project_id={pid}&status=unmatched")).json()
    assert (
        lst["totals"]["unmatched"]["count"] == 1
        and lst["items"][0]["suggested_receipt"]["id"] == rid
    )
    cands = (await fin.get(f"/api/bank/transactions/{t.id}/candidates")).json()
    assert [c["id"] for c in cands["receipts"]] == [rid]
    m = await fin.post(f"/api/bank/transactions/{t.id}/match", json={"receipt_id": rid})
    assert (
        m.status_code == 200
        and m.json()["status"] == "matched"
        and m.json()["match_method"] == "manual"
    )
    # a receipt can't back two bank lines
    await upload(fin, pid, statement(f"{D},CHQ DEP 777112 ANITA,000777112,{D},,50000.00,2"))
    t2 = await db.scalar(select(BankTransaction).where(BankTransaction.reference == "000777112"))
    assert (
        await fin.post(f"/api/bank/transactions/{t2.id}/match", json={"receipt_id": rid})
    ).status_code == 409
    # amounts must agree
    await upload(fin, pid, statement(f"{D},NEFT ANITA X1,UTRX123456789,{D},,49999.00,3"))
    t3 = await db.scalar(
        select(BankTransaction).where(BankTransaction.reference == "UTRX123456789")
    )
    r = await fin.post(f"/api/bank/transactions/{t3.id}/match", json={"receipt_id": rid})
    assert r.status_code == 422 and "amounts differ" in r.text
    # ignore needs a reason; reopening is a finance approver's
    ig = await fin.post(
        f"/api/bank/transactions/{t3.id}/ignore", json={"reason": "Bank interest credit"}
    )
    assert ig.json()["status"] == "ignored"
    assert (
        await fin.post(f"/api/bank/transactions/{t3.id}/reopen", json={"reason": "wrong"})
    ).status_code == 403
    chk, _ = await login_as(Role.finance_approver)
    ro = await chk.post(
        f"/api/bank/transactions/{t3.id}/reopen", json={"reason": "It was a customer payment"}
    )
    assert ro.json()["status"] == "unmatched"


async def test_creating_a_receipt_from_a_bank_line(login_as, db, case):
    fin, pid, _ = await setup(login_as, db, case)
    await upload(
        fin,
        pid,
        statement(f"{D},RTGS-ICICR52026120399-ANITA DESAI,ICICR52026120399,{D},,25000.00,9"),
    )
    t = await db.scalar(select(BankTransaction))
    assert t.suggested_case_id == case and "name" in t.suggestion  # Anita Desai is in the narration
    r = await fin.post(f"/api/bank/transactions/{t.id}/create-receipt", json={"case_id": case})
    assert r.status_code == 200, r.text
    rc = await db.scalar(select(Receipt).where(Receipt.reference == "ICICR52026120399"))
    assert rc.amount == 25_000 and rc.mode.value == "rtgs" and rc.received_on == TODAY
    assert rc.status == ReceiptStatus.recorded  # waits for a finance approver, like any receipt
    assert r.json()["receipt"]["id"] == rc.id and r.json()["match_method"] == "created"
    # the same UTR can't become a second receipt
    await upload(
        fin,
        pid,
        statement(f"{D},RTGS-ICICR52026120399-ANITA DESAI DUP,ICICR52026120399,{D},,25000.00,10"),
    )
    t2 = await db.scalar(select(BankTransaction).where(BankTransaction.balance_paise == 1000))
    assert (
        await fin.post(f"/api/bank/transactions/{t2.id}/create-receipt", json={"case_id": case})
    ).status_code == 409


async def test_who_can_do_what_and_the_reports(login_as, db, case):
    fin, pid, _ = await setup(login_as, db, case)
    await upload(fin, pid, statement(f"{D},NEFT UNKNOWN PAYER,SBIN52026120001,{D},,12345.00,1"))
    for role in (Role.executive, Role.site, Role.postsales_exec):
        c, _ = await login_as(role)
        assert (await c.get(f"/api/bank/transactions?project_id={pid}")).status_code == 403
    for role in (Role.crm_manager, Role.auditor, Role.management):
        c, _ = await login_as(role)
        lst = (await c.get(f"/api/bank/transactions?project_id={pid}")).json()
        assert lst["can_act"] is False
        assert (
            await upload(c, pid, statement(f"{D},X,REF000000001,{D},,1.00,1"))
        ).status_code == 403
    csv_ = (await fin.get(f"/api/bank/transactions/export?project_id={pid}&status=unmatched")).text
    assert "NEFT UNKNOWN PAYER" in csv_ and "12345.00" in csv_
    mgmt, _ = await login_as(Role.management)
    fin_r = (await mgmt.get(f"/api/mis/reports/finance?project_id={pid}")).json()
    assert [x["reference"] for x in fin_r["unmatched_bank"]] == ["SBIN52026120001"]
    assert "unmatched_bank_transactions" not in fin_r["not_available"]
    assert PAID  # (the booking amount receipt is untouched by all this)
