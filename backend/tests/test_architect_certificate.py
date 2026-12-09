"""The architect's certificate: uploaded per milestone (PDF), required before that milestone's demand is sent, and
attached to the demand email (merged into one PDF when several stages go in one email)."""

import io

import pytest
from pypdf import PdfReader
from sqlalchemy import select

from app.models import Role
from app.models.comms import CommMessage, CommTemplate
from app.services import comms
from tests import test_ledger
from tests.test_demand_bulk import CERT, setup, upload_certificate
from tests.test_demands import BANK, LEGAL, approved_ledger, project_id, register_agreement, report

case = test_ledger.case
pytestmark = pytest.mark.certificates


async def approve_demand_email(db):
    e = comms.EVENTS["demand_issued"]
    db.add(
        CommTemplate(
            event="demand_issued",
            channel="email",
            version=1,
            subject=e["subject"],
            body=e["email"],
            status="approved",
        )
    )
    await db.commit()


async def approved_demand(login_as, db, case_id):
    """Plinth verified, its demand submitted and approved, the agreement registered. No certificate yet."""
    await approve_demand_email(db)
    fin, chk = await approved_ledger(login_as, case_id)
    pid = await project_id(db, case_id)
    admin, _ = await login_as(Role.admin)
    await admin.put(f"/api/projects/{pid}/legal", json=LEGAL)
    await admin.put(f"/api/projects/{pid}/bank", json=BANK)
    pm, _ = await login_as(Role.project_manager)
    crm, _ = await login_as(Role.crm_manager)
    m = (await report(pm, pid)).json()
    await crm.post(f"/api/projects/{pid}/milestones/{m['id']}/verify")
    url = f"/api/post-sales/cases/{case_id}/demands"
    d = (await fin.get(url)).json()["demands"][0]
    await fin.post(f"{url}/{d['id']}/submit")
    await chk.post(f"{url}/{d['id']}/approve")
    await register_agreement(db, case_id)
    return pid, m["id"], crm, pm, url, d["id"]


async def test_the_demand_waits_for_the_certificate_and_carries_it(login_as, db, case):
    pid, mid, crm, pm, url, did = await approved_demand(login_as, db, case)
    d = (await crm.get(url)).json()["demands"][0]
    assert d["needs_certificate"] == "Plinth" and d["can_issue"] is False
    r = await crm.post(f"{url}/{did}/issue", json={"method": "email"})
    assert r.status_code == 422 and "architect's certificate for Plinth" in r.text
    out = await upload_certificate(pm, pid, mid)  # the project manager uploads it
    assert out["architect_certificate"]["file_name"] == "Plinth architect certificate.pdf"
    d = (await crm.get(url)).json()["demands"][0]
    assert d["needs_certificate"] is None and d["can_issue"] is True
    assert (await crm.post(f"{url}/{did}/issue", json={"method": "email"})).status_code == 200
    m = await db.scalar(
        select(CommMessage).where(
            CommMessage.event == "demand_issued", CommMessage.channel == "email"
        )
    )
    # one PDF: the demand letter (company format), then the architect's certificate
    assert m.attachment_name == f"Demand DMD-{did:05d}.pdf"
    pdf = PdfReader(io.BytesIO(comms.attachment_file(m.attachment_path).read_bytes()))
    assert len(pdf.pages) == 2
    assert "architect's certificate" in m.body


async def test_upload_rules(login_as, db, case):
    pid, mid, crm, pm, _, _ = await approved_demand(login_as, db, case)
    path = f"/api/projects/{pid}/milestones/{mid}/architect-certificate"
    for role in (Role.site, Role.finance, Role.postsales_exec):
        c, _ = await login_as(role)
        assert (
            await c.post(path, files={"file": ("c.pdf", CERT, "application/pdf")})
        ).status_code == 403
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    r = await pm.post(path, files={"file": ("photo.png", png, "image/png")})
    assert r.status_code == 422 and "must be a PDF" in r.text
    r = await pm.post(
        path, files={"file": ("broken.pdf", b"%PDF-1.4 not really", "application/pdf")}
    )
    assert r.status_code == 422 and "couldn't be opened" in r.text
    await upload_certificate(pm, pid, mid)
    again = await upload_certificate(crm, pid, mid, name="Plinth v2")  # a new upload replaces it
    assert again["architect_certificate"]["file_name"] == "Plinth v2 architect certificate.pdf"
    f = await crm.get(again["architect_certificate"]["url"].removeprefix("/api").join(["/api", ""]))
    assert f.status_code == 200 and f.content == CERT
    ms = (await crm.get(f"/api/projects/{pid}/milestones")).json()
    assert next(x for x in ms if x["name"] == "Plinth")["architect_certificate"]["by"]


async def test_one_click_lists_milestones_without_certificate_and_merges_several(
    login_as, db, case
):
    pid, other, crm, ids = await setup(db, login_as, case, certify=False)
    for c in (case, other):
        await register_agreement(db, c)
    p = (await crm.get(f"/api/projects/{pid}/demands/send-preview")).json()
    assert p["missing_certificates"] == ["1st Slab", "Plinth"] and p["to_send"] == []
    for name, mid in ids.items():
        await upload_certificate(crm, pid, mid, name)
    p = (await crm.get(f"/api/projects/{pid}/demands/send-preview")).json()
    assert p["missing_certificates"] == [] and p["demands"] == 2 and p["stages"] == 4
    await crm.post(f"/api/projects/{pid}/demands/send", json={})
    msgs = list(
        await db.scalars(
            select(CommMessage).where(
                CommMessage.event == "demand_issued", CommMessage.channel == "email"
            )
        )
    )
    assert len(msgs) == 2 and all(m.attachment_name.startswith("Demand DMD-") for m in msgs)
    merged = comms.attachment_file(msgs[0].attachment_path).read_bytes()
    assert (
        len(PdfReader(io.BytesIO(merged)).pages) == 3
    )  # the letter + Plinth + 1st Slab certificates
