from sqlalchemy import select

from app.models import PostSalesCase, Role
from app.models.comms import CommMessage, CommTemplate
from app.services import comms
from tests import test_ledger
from tests.test_comms import profile
from tests.test_loans import loan

case = test_ledger.case
PDF = b"%PDF-1.4\nkyc"


async def approve(db, login_as, event):
    admin, _ = await login_as(Role.admin)
    tid = await db.scalar(select(CommTemplate.id).where(CommTemplate.event == event))
    if tid is None:  # the test database is built from the models, not the migrations
        e = comms.EVENTS[event]
        db.add(
            CommTemplate(
                event=event,
                channel="email",
                version=1,
                subject=e["subject"],
                body=e["email"],
                status="draft",
            )
        )
        await db.commit()
        tid = await db.scalar(select(CommTemplate.id).where(CommTemplate.event == event))
    await admin.post(f"/api/comms/templates/{tid}/approve")


async def upload(c, case_id, category="kyc", title="PAN card"):
    r = await c.post(
        f"/api/post-sales/cases/{case_id}/documents",
        data={"category": category, "doc_type": title, "title": title},
        files={"file": ("pan.pdf", PDF + title.encode(), "application/pdf")},
    )
    assert r.status_code in (200, 201), r.text
    return next(d for d in r.json()["documents"] if d["title"] == title)


async def test_send_a_document_to_the_customer(login_as, db, case):
    pse, _ = await login_as(Role.postsales_exec)
    d = await upload(pse, case)
    r = await pse.post(f"/api/post-sales/documents/{d['id']}/send", json={"to": "customer"})
    assert r.status_code == 422 and "Document sent to the customer" in r.text
    await approve(db, login_as, "document_shared")
    r = await pse.post(f"/api/post-sales/documents/{d['id']}/send", json={"to": "customer"})
    assert r.status_code == 422 and "consent" in r.text  # nothing recorded
    await profile(db, case)
    r = (
        await pse.post(f"/api/post-sales/documents/{d['id']}/send", json={"to": "customer"})
    ).json()
    assert r["to"] == "anita@example.com"
    m = await db.scalar(select(CommMessage).where(CommMessage.event == "document_shared"))
    assert (
        m.attachment_name == "pan.pdf"
        and m.attachment_path.startswith("case_docs/")
        and "PAN card" in m.body
    )
    assert comms.attachment_file(m.attachment_path).read_bytes().startswith(b"%PDF")
    site, _ = await login_as(Role.site)
    assert (
        await site.post(f"/api/post-sales/documents/{d['id']}/send", json={"to": "customer"})
    ).status_code in (403, 404)


async def test_send_a_document_to_the_bank(login_as, db, case):
    pse, _ = await login_as(Role.postsales_exec)
    d = await upload(pse, case, "loan", "Allotment letter")
    await approve(db, login_as, "document_to_bank")
    r = await pse.post(f"/api/post-sales/documents/{d['id']}/send", json={"to": "bank"})
    assert r.status_code == 422 and "no home loan" in r.text
    await loan(pse, case)
    r = (await pse.post(f"/api/post-sales/documents/{d['id']}/send", json={"to": "bank"})).json()
    assert (
        r["to"] == "suresh@example.com"
    )  # the bank's relationship manager, no customer consent needed
    m = await db.scalar(select(CommMessage).where(CommMessage.event == "document_to_bank"))
    assert (
        m.recipient == "suresh@example.com"
        and "Dear Suresh Iyer" in m.body
        and "HDFC Bank" in m.body
        and m.case_id == case
    )
    got = []
    s = comms.get_settings()
    import pytest

    mp = pytest.MonkeyPatch()
    mp.setattr(s, "smtp_host", "smtp.test")
    mp.setattr(s, "smtp_from", "CRM <crm@test>")
    mp.setitem(
        comms.SENDERS, "email", lambda to, subj, body, attachment=None: got.append((to, attachment))
    )
    try:
        assert (await comms.dispatch(db))["sent"] == 1
    finally:
        mp.undo()
    assert got[0][0] == "suresh@example.com" and got[0][1][1] == "pan.pdf"


async def test_parking_on_the_handover_tab(login_as, db, case):
    c = await db.get(PostSalesCase, case)
    mgr, _ = await login_as(Role.manager)
    keep = dict(
        (await mgr.get(f"/api/units/{c.booking.unit_id}/cost-sheet")).json()["overrides"] or {}
    )
    await mgr.put(
        f"/api/units/{c.booking.unit_id}/cost-sheet",
        json={**keep, "parking_no": "P-12", "parking_charges": 300_000},
    )
    pse, _ = await login_as(Role.postsales_exec)
    p = (await pse.get(f"/api/post-sales/cases/{case}/parking")).json()
    assert (p["parking_no"], p["parking_cost"], p["source"]) == ("P-12", 300_000, "cost sheet")
    fin, _ = await login_as(Role.finance)
    await fin.post(f"/api/post-sales/cases/{case}/ledger/generate")
    p = (await pse.get(f"/api/post-sales/cases/{case}/parking")).json()
    assert (p["parking_cost"], p["source"]) == (300_000, "ledger")
