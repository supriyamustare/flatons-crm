"""Customer portal part 2: My Requests, document bundles, My Loan, Possession, Warranties & Defects."""

import io
import zipfile

from sqlalchemy import select

from app.models import Role
from app.models.aftersales import Defect, WarrantyItem
from app.models.loan import Disbursement, DisbursementStatus, Loan
from app.models.possession import PossessionFile, Snag
from app.models.postsales import PostSalesCase
from app.models.ticket import Ticket
from tests import test_ledger
from tests.test_ledger import TODAY
from tests.test_portal import PDF, customer, portal_on, second_case, sign_in  # noqa: F401

case = test_ledger.case


async def test_requests_raise_reply_and_confirm(db, login_as, case, portal_on):  # noqa: F811
    await customer(db, case)
    c = await sign_in(portal_on)
    base = f"/api/portal/cases/{case}/requests"
    r = (await c.get(base)).json()
    assert r["items"] == [] and "kyc" not in {x["value"] for x in r["categories"]}
    assert (
        await c.post(base, json={"category": "kyc", "title": "Name", "description": "Fix my name"})
    ).status_code == 422
    assert (
        await c.post(
            base,
            json={"category": "document", "title": "<b>x</b>", "description": "Need my receipt"},
        )
    ).status_code == 422
    r = await c.post(
        base,
        json={
            "category": "document",
            "title": "Missing receipt",
            "description": "Receipt for my November payment isn't in My Documents",
        },
    )
    assert r.status_code == 201, r.text
    req = r.json()["request"]
    assert (
        req["status"] == "Received"
        and req["category"] == "Document download request"
        and req["can_reply"]
    )
    t = await db.get(Ticket, req["id"])
    assert t.channel == "portal" and t.raised_by_id is None

    crm, _ = await login_as(Role.crm_manager)
    tid = req["id"]
    assert (
        await crm.post(
            f"/api/tickets/{tid}/acknowledge", json={"text": "We're checking with finance"}
        )
    ).status_code == 200
    await crm.post(f"/api/tickets/{tid}/notes", json={"text": "Internal: finance owes this one"})
    await crm.post(
        f"/api/tickets/{tid}/status", json={"status": "waiting_customer", "note": "Asked for UTR"}
    )
    mine = (await c.get(base)).json()["items"][0]
    texts = [e["text"] for e in mine["timeline"]]
    assert "We're checking with finance" in texts and not any(
        "Internal" in (x or "") for x in texts
    )
    assert mine["status"] == "Waiting for your reply"

    r = await c.post(f"{base}/{tid}/messages", json={"text": "UTR is HDFC123"})
    assert r.status_code == 200 and r.json()["status"] == "Being worked on"
    assert (
        await c.post(f"{base}/{tid}/confirmation", json={"confirmed": True})
    ).status_code == 422  # nothing proposed yet
    assert (
        await crm.post(
            f"/api/tickets/{tid}/propose", json={"text": "Receipt RCT-00001 is now in My Documents"}
        )
    ).status_code == 200
    mine = (await c.get(base)).json()["items"][0]
    assert mine["can_confirm"] and mine["resolution"] == "Receipt RCT-00001 is now in My Documents"
    assert (
        await c.post(f"{base}/{tid}/confirmation", json={"confirmed": False})
    ).status_code == 422
    r = await c.post(
        f"{base}/{tid}/confirmation", json={"confirmed": True, "rating": 5, "comment": "Thanks"}
    )
    assert r.status_code == 200
    await db.refresh(t)
    assert t.customer_confirmed is True and t.csat == 5

    # another customer can't see or touch it
    other = await second_case(db, login_as)
    await customer(db, other, email="rohan@example.com")
    c2 = await sign_in(portal_on, "rohan@example.com")
    assert (await c2.get(base)).status_code == 404
    assert (
        await c2.post(f"/api/portal/cases/{other}/requests/{tid}/messages", json={"text": "hello"})
    ).status_code == 404


async def test_document_bundle(db, login_as, case, portal_on):  # noqa: F811
    await customer(db, case)
    site, _ = await login_as(Role.site)
    crm, _ = await login_as(Role.crm_manager)
    admin, _ = await login_as(Role.admin)
    ids = []
    for title in ("Allotment letter", "Possession letter", "Internal note"):
        docs = (
            await site.post(
                f"/api/post-sales/cases/{case}/documents",
                data={"category": "possession", "doc_type": "Letter", "title": title},
                files={"file": ("letter.pdf", PDF + title.encode(), "application/pdf")},
            )
        ).json()["documents"]
        ids.append(next(x["id"] for x in docs if x["title"] == title))
    for did in ids[:2]:
        await admin.post(f"/api/post-sales/documents/{did}/approve")
        await crm.post(f"/api/post-sales/documents/{did}/release")
    c = await sign_in(portal_on)
    url = f"/api/portal/cases/{case}/documents-bundle"
    r = await c.get(url, params={"ids": f"{ids[0]},{ids[1]}"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert names == ["letter.pdf", "letter (1).pdf"]  # same file names kept apart
    assert (
        await c.get(url, params={"ids": f"{ids[0]},{ids[2]}"})
    ).status_code == 404  # not released
    assert (await c.get(url, params={"ids": "x"})).status_code == 422


async def test_loan_possession_and_defects(db, login_as, case, portal_on):  # noqa: F811
    await customer(db, case)
    c = await sign_in(portal_on)
    base = f"/api/portal/cases/{case}"
    assert (await c.get(f"{base}/loan")).json() == {"has_loan": False}
    loan = Loan(
        case_id=case,
        lender="HDFC Bank",
        application_no="APP-SECRET-1",
        sanctioned_amount=2_500_000,
        sanction_date=TODAY,
        rm_name="Priya (HDFC)",
    )
    loan.disbursements = [
        Disbursement(
            request_date=TODAY,
            for_stage="Plinth",
            expected_amount=500_000,
            status=DisbursementStatus.received,
            actual_amount=500_000,
            actual_date=TODAY,
            utr="UTR-SECRET",
        ),
        Disbursement(
            request_date=TODAY,
            for_stage="1st Slab",
            expected_amount=300_000,
            status=DisbursementStatus.awaited,
        ),
    ]
    db.add(loan)
    await db.commit()
    r = await c.get(f"{base}/loan")
    d = r.json()
    assert (
        d["lender"] == "HDFC Bank"
        and d["disbursed"] == 500_000
        and d["not_yet_disbursed"] == 2_000_000
    )
    assert [x["status"] for x in d["disbursements"]] == ["Received", "Expected from the bank"]
    assert "SECRET" not in r.text  # no application number or UTR

    p = (await c.get(f"{base}/possession")).json()
    assert p["started"] is False and p["status"] == "Not ready" and p["snags"] == []

    kase = await db.get(PostSalesCase, case)
    f = PossessionFile(case_id=case, finance={}, documents={}, readiness={}, meters={}, handover={})
    db.add(f)
    await db.flush()
    s = Snag(
        file_id=f.id, description="Bathroom tile cracked", location="Bathroom", status="closed"
    )
    db.add(s)
    await db.commit()
    p = (await c.get(f"{base}/possession")).json()
    assert (
        p["started"]
        and p["snags"][0]["can_respond"]
        and "Check the fixed snags" in " ".join(p["for_you"])
    )
    assert (
        await c.post(f"{base}/possession/snags/{s.id}/response", json={"response": "disputed"})
    ).status_code == 422
    r = await c.post(f"{base}/possession/snags/{s.id}/response", json={"response": "accepted"})
    assert r.status_code == 200 and r.json()["snags"][0]["your_response"] == "accepted"
    assert (
        await c.post(f"{base}/possession/snags/{s.id}/response", json={"response": "accepted"})
    ).status_code == 422

    w = WarrantyItem(
        project_id=kase.booking.project_id,
        name="Waterproofing",
        category="waterproofing",
        period_months=60,
        starts_from="possession",
        active=True,
    )
    db.add(w)
    await db.commit()
    v = (await c.get(f"{base}/warranties")).json()
    assert v["warranties"][0]["name"] == "Waterproofing" and v["defects"] == []
    assert (
        await c.post(
            f"{base}/defects",
            json={
                "category": "plumbing",
                "description": "Kitchen sink leaks",
                "warranty_item_id": 999999,
            },
        )
    ).status_code == 422
    r = await c.post(
        f"{base}/defects",
        json={
            "category": "plumbing",
            "description": "Kitchen sink leaks",
            "location": "Kitchen",
            "warranty_item_id": w.id,
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["defects"][0]["status"] == "Received" and "DEF-" in r.json()["message"]
    dfx = await db.scalar(select(Defect).where(Defect.case_id == case))
    assert dfx.channel == "portal" and dfx.raised_by_id is None and dfx.complaint_date == TODAY
