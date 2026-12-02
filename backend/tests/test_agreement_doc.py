import io
import zipfile

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api import agreement_doc as api
from app.main import app
from app.models import PostSalesCase, Role
from app.models.agreement_doc import AgreementDoc
from app.models.comms import CommMessage, CommTemplate
from app.services import agreement_doc as svc
from app.services import comms
from tests import test_ledger
from tests.test_comms import profile
from tests.test_ledger import PRICE

case = test_ledger.case
SECRET = "onlyoffice-test-secret-0123456789abcdef"


def text_of(data: bytes) -> str:
    return zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf8")


@pytest.fixture
async def optima(db, case):
    c = await db.get(PostSalesCase, case)
    c.booking.project.name = "Optima Heights"
    await db.commit()
    return case


@pytest.fixture
def editor_on(monkeypatch):
    s = comms.get_settings()
    for k, v in {
        "onlyoffice_url": "http://crm.test/onlyoffice",
        "onlyoffice_internal_url": "http://127.0.0.1:8085",
        "onlyoffice_jwt_secret": SECRET,
        "crm_internal_url": "http://172.17.0.1",
    }.items():
        monkeypatch.setattr(s, k, v)


async def test_the_draft_is_filled_for_the_customer(login_as, db, optima):
    pse, _ = await login_as(Role.postsales_exec)
    await profile(db, optima)
    s = (await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/create", json={})).json()
    assert (
        s["template_available"]
        and s["versions"][0]["version"] == 1
        and s["versions"][0]["source"] == "template"
    )
    d = await db.scalar(select(AgreementDoc))
    xml = text_of(svc.path_of(d.file_path).read_bytes())
    c = await db.get(PostSalesCase, optima)
    assert "Anita Desai" in xml and c.booking.unit.unit_no in xml and svc.inr(PRICE) in xml
    assert (
        "{{" not in xml
        and "{%" not in xml
        and "ramdas" not in xml.lower()
        and "Shubhangi" not in xml
    )  # no sample customer, no co-applicant block
    assert (
        await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/create", json={})
    ).status_code == 409
    s = (
        await pse.post(
            f"/api/post-sales/cases/{optima}/agreement-doc/create", json={"replace": True}
        )
    ).json()
    assert [v["version"] for v in s["versions"]] == [2, 1]
    site, _ = await login_as(Role.site)
    assert (
        await site.post(
            f"/api/post-sales/cases/{optima}/agreement-doc/create", json={"replace": True}
        )
    ).status_code == 403


async def test_every_project_gets_the_draft_with_its_own_name(login_as, db, case):
    from app.models.inventory import Building

    pse, _ = await login_as(Role.postsales_exec)
    await profile(db, case)
    s = (await pse.post(f"/api/post-sales/cases/{case}/agreement-doc/create", json={})).json()
    assert s["template_available"] and s["versions"][0]["version"] == 1
    c = await db.get(PostSalesCase, case)
    b = await db.get(Building, c.booking.unit.building_id) if c.booking.unit.building_id else None
    xml = text_of(svc.path_of((await db.scalar(select(AgreementDoc))).file_path).read_bytes())
    assert (
        c.booking.project.name.upper() in xml and "OPTIMA" not in xml
    )  # this project's name, not Optima Heights'
    if b:
        assert f"\u201c{b.name}\u201d" in xml or b.name in xml


async def test_a_clear_message_when_there_is_no_draft_at_all(login_as, case, monkeypatch, tmp_path):
    monkeypatch.setattr(svc, "TEMPLATES", tmp_path)
    pse, _ = await login_as(Role.postsales_exec)
    r = await pse.post(f"/api/post-sales/cases/{case}/agreement-doc/create", json={})
    assert r.status_code == 422 and "no agreement template" in r.text


async def test_editor_settings_links_and_saves(login_as, db, optima, monkeypatch, editor_on):
    pse, me = await login_as(Role.postsales_exec)
    await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/create", json={})
    e = (await pse.get(f"/api/post-sales/cases/{optima}/agreement-doc/editor")).json()
    cfg = e["config"]
    assert (
        e["api_js"] == "http://crm.test/onlyoffice/web-apps/apps/api/documents/api.js"
        and cfg["editorConfig"]["mode"] == "edit"
    )
    signed = jwt.decode(cfg["token"], SECRET, algorithms=["HS256"])
    assert signed["document"]["key"] == cfg["document"]["key"] and cfg["document"][
        "url"
    ].startswith("http://172.17.0.1/api/agreement-doc-files/")
    aud, _ = await login_as(Role.auditor)
    assert (await aud.get(f"/api/post-sales/cases/{optima}/agreement-doc/editor")).json()["config"][
        "editorConfig"
    ]["mode"] == "view"
    raw = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    file_url = cfg["document"]["url"].replace("http://172.17.0.1", "")
    assert (await raw.get(file_url)).status_code == 200
    assert (await raw.get(file_url[:-3] + "abc")).status_code == 403  # tampered link
    cb = cfg["editorConfig"]["callbackUrl"].replace("http://172.17.0.1", "")
    edited = b"PK edited docx bytes"

    async def fake_fetch(url):
        assert url == "http://cache.test/file.docx"
        return edited

    monkeypatch.setattr(api, "fetch", fake_fetch)
    forged = jwt.encode(
        {"status": 6, "url": "http://cache.test/file.docx", "users": [str(me.id)]},
        "a-wrong-secret-0123456789abcdefghij",
        algorithm="HS256",
    )
    assert (await raw.post(cb, json={"token": forged})).status_code == 403
    r = await raw.post(
        cb,
        json={
            "token": jwt.encode(
                {
                    "status": 6,
                    "url": "http://cache.test/file.docx",
                    "users": [str(me.id)],
                    "key": cfg["document"]["key"],
                },
                SECRET,
                algorithm="HS256",
            )
        },
    )
    assert r.json() == {"error": 0}
    s = (await pse.get(f"/api/post-sales/cases/{optima}/agreement-doc")).json()
    assert (
        s["versions"][0]["version"] == 2
        and s["versions"][0]["source"] == "edited"
        and s["versions"][0]["by"] == me.full_name
    )
    await raw.post(
        cb,
        json={
            "token": jwt.encode(
                {"status": 6, "url": "http://cache.test/file.docx", "users": [str(me.id)]},
                SECRET,
                algorithm="HS256",
            )
        },
    )
    assert (
        len((await pse.get(f"/api/post-sales/cases/{optima}/agreement-doc")).json()["versions"])
        == 2
    )  # same file: no new version

    async def cmd_ok(p):
        assert p["c"] == "forcesave"
        return {"error": 0}

    monkeypatch.setattr(api, "command", cmd_ok)
    assert (await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/save")).json()[
        "message"
    ] == "Saving…"

    async def cmd_same(p):
        return {"error": 4}

    monkeypatch.setattr(api, "command", cmd_same)
    assert (await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/save")).json()[
        "message"
    ] == "No changes since the last save"


async def test_editor_needs_the_server_settings(login_as, optima):
    pse, _ = await login_as(Role.postsales_exec)
    await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/create", json={})
    r = await pse.get(f"/api/post-sales/cases/{optima}/agreement-doc/editor")
    assert r.status_code == 503 and "isn't set up" in r.text


PDF = b"%PDF-1.7 agreement"


@pytest.fixture
def pdfs(monkeypatch, editor_on):
    made = []

    async def fake_convert(d):
        made.append(d.version)
        return PDF + str(d.version).encode()

    monkeypatch.setattr(api, "convert", fake_convert)
    return made


async def approve_email(db, login_as):
    admin, _ = await login_as(Role.admin)
    tid = await db.scalar(
        select(CommTemplate.id).where(CommTemplate.event == "agreement_draft_sent")
    )
    if tid is None:  # the test database is built from the models, not the migration
        e = comms.EVENTS["agreement_draft_sent"]
        db.add(
            CommTemplate(
                event="agreement_draft_sent",
                channel="email",
                version=1,
                subject=e["subject"],
                body=e["email"],
                status="draft",
            )
        )
        await db.commit()
        tid = await db.scalar(
            select(CommTemplate.id).where(CommTemplate.event == "agreement_draft_sent")
        )
    await admin.post(f"/api/comms/templates/{tid}/approve")


async def test_each_saved_version_gets_a_pdf(login_as, db, optima, monkeypatch, pdfs):
    pse, me = await login_as(Role.postsales_exec)
    s = (await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/create", json={})).json()
    assert pdfs == [1] and s["versions"][0]["pdf_url"] and s["can_send"]
    r = await pse.get(s["versions"][0]["pdf_url"])
    assert (
        r.status_code == 200
        and r.content == PDF + b"1"
        and r.headers["content-type"] == "application/pdf"
    )
    cfg = (await pse.get(f"/api/post-sales/cases/{optima}/agreement-doc/editor")).json()["config"]
    raw = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    async def fake_fetch(url):
        return b"PK edited"

    monkeypatch.setattr(api, "fetch", fake_fetch)
    cb = cfg["editorConfig"]["callbackUrl"].replace("http://172.17.0.1", "")
    await raw.post(
        cb,
        json={
            "token": jwt.encode(
                {"status": 6, "url": "http://cache.test/f.docx", "users": [str(me.id)]},
                SECRET,
                algorithm="HS256",
            )
        },
    )
    s = (await pse.get(f"/api/post-sales/cases/{optima}/agreement-doc")).json()
    assert pdfs == [1, 2] and s["versions"][0]["version"] == 2 and s["versions"][0]["pdf_url"]


async def test_a_failed_pdf_blocks_sending_until_made_again(
    login_as, db, optima, monkeypatch, editor_on
):
    async def broken(d):
        raise RuntimeError("conversion error -4")

    monkeypatch.setattr(api, "convert", broken)
    pse, _ = await login_as(Role.postsales_exec)
    await approve_email(db, login_as)
    await profile(db, optima)
    s = (await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/create", json={})).json()
    v = s["versions"][0]
    assert v["pdf_url"] is None and "conversion error -4" in v["pdf_error"] and not s["can_send"]
    r = await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/send")
    assert r.status_code == 422 and "PDF" in r.text

    async def ok(d):
        return PDF

    monkeypatch.setattr(api, "convert", ok)
    s = (await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/{v['id']}/pdf")).json()
    assert s["message"] == "PDF ready for version 1" and s["can_send"]


async def test_the_customer_gets_only_the_pdf_with_the_agreed_wording(
    login_as, db, optima, monkeypatch, pdfs
):
    pse, _ = await login_as(Role.postsales_exec)
    await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/create", json={})
    r = await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/send")
    assert r.status_code == 422 and "Agreement sent (PDF attached)" in r.text
    await approve_email(db, login_as)
    await profile(db, optima)
    s = (await pse.post(f"/api/post-sales/cases/{optima}/agreement-doc/send")).json()
    assert (
        s["message"] == "Version 1 queued for anita@example.com"
        and s["versions"][0]["sent_to"] == "anita@example.com"
    )
    m = await db.scalar(select(CommMessage).where(CommMessage.event == "agreement_draft_sent"))
    c = await db.get(PostSalesCase, optima)
    assert m.attachment_name.endswith("v1.pdf") and m.attachment_path.endswith(".pdf")
    assert m.body.startswith(
        "Dear Anita Desai,\n\nPlease find attached the agreement for unit "
        + c.booking.unit.unit_no
        + " at Optima Heights for your review."
    )
    assert (
        "Please share any comments or corrections with your relationship executive." in m.body
        and f"Ref PSC-{optima:05d}." in m.body
    )
    got = []
    s_ = comms.get_settings()
    monkeypatch.setattr(s_, "smtp_host", "smtp.test")
    monkeypatch.setattr(s_, "smtp_from", "CRM <crm@test>")
    monkeypatch.setitem(
        comms.SENDERS, "email", lambda to, subj, body, attachment=None: got.append((to, attachment))
    )
    assert (await comms.dispatch(db))["sent"] == 1
    to, (path, name) = got[0]
    assert (
        to == "anita@example.com"
        and name.endswith(".pdf")
        and comms.attachment_file(path).read_bytes().startswith(b"%PDF")
    )
    site, _ = await login_as(Role.site)
    assert (
        await site.post(f"/api/post-sales/cases/{optima}/agreement-doc/send")
    ).status_code == 403


def test_pdf_attachments_are_sent_as_pdf(tmp_path, monkeypatch):
    from email.message import EmailMessage

    s_ = comms.get_settings()
    monkeypatch.setattr(s_, "file_storage_path", str(tmp_path))
    (tmp_path / "agreement_docs").mkdir()
    (tmp_path / "agreement_docs" / "x.pdf").write_bytes(PDF)
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): ...
        def __enter__(self):
            return self

        def __exit__(self, *a): ...
        def starttls(self): ...
        def login(self, *a): ...
        def send_message(self, msg: EmailMessage):
            sent.append(msg)

    monkeypatch.setattr(comms.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(s_, "smtp_host", "smtp.test")
    monkeypatch.setattr(s_, "smtp_from", "CRM <crm@test>")
    comms._send_email("a@b.c", "s", "b", attachment=("agreement_docs/x.pdf", "Agreement v1.pdf"))
    part = next(p for p in sent[0].iter_attachments())
    assert (
        part.get_content_type() == "application/pdf" and part.get_filename() == "Agreement v1.pdf"
    )
