"""Payment receipt as a Word document: filled from the receipt format, edited in the Word editor, sent as a PDF."""

import io
import zipfile

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api import agreement_doc as agr
from app.api import receipt_doc as api
from app.main import app
from app.models import Role
from app.models.comms import CommMessage, CommTemplate
from app.models.receipt_doc import ReceiptDoc
from app.services import comms
from app.services import receipt_doc as svc
from tests import test_ledger
from tests.test_agreement_doc import SECRET, editor_on  # noqa: F401 - fixture
from tests.test_comms import profile
from tests.test_demands import LEGAL, project_id
from tests.test_ledger import PAID, generated
from tests.test_payments import rec, receipts

case = test_ledger.case
PDF = b"%PDF-1.7 receipt"


def text_of(data: bytes) -> str:
    return zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf8")


@pytest.fixture
def pdfs(monkeypatch, editor_on):  # noqa: F811
    made = []

    async def fake_convert(d):
        made.append(d.version)
        return PDF + str(d.version).encode()

    monkeypatch.setattr(api, "convert", fake_convert)
    return made


async def confirmed(login_as, db, case_id):
    """The booking amount confirmed, the developer's legal details in, and the customer's details filled."""
    fin, _, _ = await generated(login_as, case_id)
    chk, _ = await login_as(Role.finance_approver)
    rid = (await receipts(fin, case_id))["receipts"][0]["id"]
    await chk.post(f"/api/post-sales/cases/{case_id}/receipts/{rid}/confirm")
    admin, _ = await login_as(Role.admin)
    await admin.put(
        f"/api/projects/{await project_id(db, case_id)}/legal",
        json={**LEGAL, "cin": "U45200MH2010PTC123456"},
    )
    await profile(db, case_id)
    return fin, chk, rid


async def approve_email(db, login_as):
    admin, _ = await login_as(Role.admin)
    e = comms.EVENTS["receipt_sent"]
    db.add(
        CommTemplate(
            event="receipt_sent",
            channel="email",
            version=1,
            subject=e["subject"],
            body=e["email"],
            status="draft",
        )
    )
    await db.commit()
    tid = await db.scalar(select(CommTemplate.id).where(CommTemplate.event == "receipt_sent"))
    await admin.post(f"/api/comms/templates/{tid}/approve")


async def test_the_receipt_is_filled_from_the_format(login_as, db, case):
    fin, chk, rid = await confirmed(login_as, db, case)
    s = (await fin.post(f"/api/post-sales/cases/{case}/receipts/{rid}/doc/create", json={})).json()
    assert s["receipt_no"] == f"RCT-{rid:05d}" and s["versions"][0]["source"] == "template"
    d = await db.scalar(select(ReceiptDoc))
    xml = text_of(svc.path_of(d.file_path).read_bytes())
    for want in (
        "Anita Desai",
        "9000000001",
        f"RCT-{rid:05d}",
        "Habitat",
        "Avnee Estates LLP",
        "Kharadi, Pune 411014",
        "U45200MH2010PTC123456",
        "27ABCFA1234K1ZP",
        "Three Lakh Twenty Two Thousand Five Hundred",
        "3,22,500",
    ):
        assert want in xml, want
    assert (
        "{{" not in xml
        and "{%" not in xml
        and "BUILDER NAME" not in xml
        and "Company Logo" not in xml
    )
    assert "Booking" in xml and "Advance" not in xml  # fully matched to the Booking stage


async def test_paid_from_decides_the_column(login_as, db, case):
    """Own funds go entirely under Towards Consideration (an unmatched rest is an advance); a GST payment goes
    entirely under ST/GST, never split between the two."""
    from app.models.payment import Receipt

    fin, chk, _ = await confirmed(login_as, db, case)
    own = rec(10_000, ref="UTR-OWN", matches=[{"stage_seq": 1, "amount": 3_225}])
    r2 = (await fin.post(f"/api/post-sales/cases/{case}/receipts", json=own)).json()["receipts"][0][
        "id"
    ]
    await chk.post(f"/api/post-sales/cases/{case}/receipts/{r2}/confirm")
    assert await svc.rows_for(db, await db.get(Receipt, r2)) == [
        {"name": "Booking", "cons": 3_225, "gst": 0},
        {"name": "Advance (to be adjusted)", "cons": 6_775, "gst": 0},
    ]
    gst = rec(5_000, ref="UTR-GST", source="gst", matches=[{"stage_seq": 2, "amount": 4_000}])
    r3 = (await fin.post(f"/api/post-sales/cases/{case}/receipts", json=gst)).json()["receipts"][0][
        "id"
    ]
    await chk.post(f"/api/post-sales/cases/{case}/receipts/{r3}/confirm")
    rows = await svc.rows_for(db, await db.get(Receipt, r3))
    assert [(x["cons"], x["gst"]) for x in rows] == [(0, 4_000), (0, 1_000)]
    assert rows[1]["name"] == "Advance (to be adjusted)"


async def test_only_confirmed_receipts_and_only_staff_who_prepare_them(login_as, db, case):
    fin, _, _ = await generated(login_as, case)
    rid = (await receipts(fin, case))["receipts"][0]["id"]  # recorded, not yet confirmed
    r = await fin.post(f"/api/post-sales/cases/{case}/receipts/{rid}/doc/create", json={})
    assert r.status_code == 422 and "confirmed" in r.text
    site, _ = await login_as(Role.site)
    assert (await site.get(f"/api/post-sales/cases/{case}/receipts/{rid}/doc")).status_code == 403
    aud, _ = await login_as(Role.auditor)
    s = (await aud.get(f"/api/post-sales/cases/{case}/receipts/{rid}/doc")).json()
    assert s["can_edit"] is False and s["confirmed"] is False
    assert (
        await aud.post(f"/api/post-sales/cases/{case}/receipts/{rid}/doc/create", json={})
    ).status_code == 403


async def test_edit_save_new_version_with_pdf(login_as, db, case, monkeypatch, pdfs):
    fin, _, rid = await confirmed(login_as, db, case)
    base = f"/api/post-sales/cases/{case}/receipts/{rid}/doc"
    await fin.post(f"{base}/create", json={})
    assert pdfs == [1]
    assert (await fin.post(f"{base}/create", json={})).status_code == 409
    cfg = (await fin.get(f"{base}/editor")).json()["config"]
    assert (
        jwt.decode(cfg["token"], SECRET, algorithms=["HS256"])["document"]["key"]
        == cfg["document"]["key"]
    )
    assert (
        cfg["editorConfig"]["mode"] == "edit"
        and "/api/receipt-doc-files/" in cfg["document"]["url"]
    )
    raw = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    file_url = cfg["document"]["url"].replace("http://172.17.0.1", "")
    assert (await raw.get(file_url)).status_code == 200
    assert (await raw.get(file_url[:-3] + "abc")).status_code == 403
    # an agreement-document link can't open a receipt (different purpose)
    d = await db.scalar(select(ReceiptDoc))
    assert (
        await raw.get(f"/api/receipt-doc-files/{d.id}?t={agr.signed(d.id, 'file')}")
    ).status_code == 403

    async def fake_fetch(url):
        return b"PK edited receipt"

    monkeypatch.setattr(agr, "fetch", fake_fetch)
    cb = cfg["editorConfig"]["callbackUrl"].replace("http://172.17.0.1", "")
    token = jwt.encode(
        {"status": 6, "url": "http://cache.test/r.docx", "users": ["1"]}, SECRET, algorithm="HS256"
    )
    assert (await raw.post(cb, json={"token": token})).json() == {"error": 0}
    s = (await fin.get(base)).json()
    assert [v["version"] for v in s["versions"]] == [2, 1] and s["versions"][0][
        "source"
    ] == "edited"
    assert pdfs == [1, 2] and s["versions"][0]["pdf_url"] and s["can_send"] is True


async def test_the_customer_gets_the_pdf(login_as, db, case, monkeypatch, pdfs):
    fin, _, rid = await confirmed(login_as, db, case)
    base = f"/api/post-sales/cases/{case}/receipts/{rid}/doc"
    await fin.post(f"{base}/create", json={})
    r = await fin.post(f"{base}/send")
    assert r.status_code == 422 and "Payment receipt sent (PDF attached)" in r.text
    await approve_email(db, login_as)
    s = (await fin.post(f"{base}/send")).json()
    assert s["message"] == f"Receipt RCT-{rid:05d} queued for anita@example.com"
    assert s["versions"][0]["sent_to"] == "anita@example.com"
    listed = next(x for x in (await receipts(fin, case))["receipts"] if x["id"] == rid)
    assert listed["doc_sent_at"] is not None
    m = await db.scalar(select(CommMessage).where(CommMessage.event == "receipt_sent"))
    assert m.attachment_name == f"Receipt RCT-{rid:05d} v1.pdf" and m.attachment_path.endswith(
        ".pdf"
    )
    assert m.body.startswith("Dear Anita Desai,\n\nThank you for your payment of ")
    assert comms.money(PAID) in m.body and f"receipt RCT-{rid:05d}" in m.body
    assert comms.attachment_file(m.attachment_path).read_bytes().startswith(b"%PDF")
