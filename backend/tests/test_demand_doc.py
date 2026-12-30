"""The demand letter in the company's format (Demand & Tax Invoice): made for every demand when it's approved, made
again (as of the day) when it's sent unless staff edited it, and emailed as a PDF with the architect's certificate."""

import io
import zipfile
from datetime import timedelta

import pytest
from pypdf import PdfReader
from sqlalchemy import select

from app.api import demand_doc as api
from app.models import Role
from app.models.comms import CommMessage, CommTemplate
from app.models.demand import Demand, DemandStatus
from app.models.demand_doc import DemandDoc
from app.models.ledger import Ledger
from app.services import comms
from app.services import demand_doc as svc
from tests import test_ledger
from tests.test_demands import BANK, LEGAL, approved_ledger, project_id, register_agreement, report
from tests.test_interest_rework import sent_on
from tests.test_ledger import TODAY

case = test_ledger.case


def text_of(path) -> str:
    z = zipfile.ZipFile(io.BytesIO(path.read_bytes()))
    return "".join(
        z.read(n).decode("utf8")
        for n in z.namelist()
        if n.startswith("word/") and n.endswith(".xml")
    )


async def approved(login_as, db, case_id, name="Plinth"):
    """Ledger approved, project details in, agreement registered, `name` verified; its demand approved."""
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
    fin, chk = await approved_ledger(login_as, case_id)
    pid = await project_id(db, case_id)
    admin, _ = await login_as(Role.admin)
    await admin.put(f"/api/projects/{pid}/legal", json=LEGAL)
    await admin.put(f"/api/projects/{pid}/bank", json=BANK)
    pm, _ = await login_as(Role.project_manager)
    crm, _ = await login_as(Role.crm_manager)
    await register_agreement(db, case_id, on=TODAY - timedelta(days=90))  # agreed well before
    m = (await report(pm, pid, name=name)).json()
    await crm.post(f"/api/projects/{pid}/milestones/{m['id']}/verify")
    url = f"/api/post-sales/cases/{case_id}/demands"
    d = next(x for x in (await fin.get(url)).json()["demands"] if x["stage_name"] == name)
    await fin.post(f"{url}/{d['id']}/submit")
    await chk.post(f"{url}/{d['id']}/approve")
    return pid, crm, url, d["id"]


async def test_every_approved_demand_gets_the_letter_in_the_company_format(login_as, db, case):
    pid, crm, url, did = await approved(login_as, db, case)
    s = (await crm.get(f"{url}/{did}/doc")).json()
    assert s["demand_no"] == f"DMD-{did:05d}" and [v["source"] for v in s["versions"]] == [
        "template"
    ]
    assert s["versions"][0]["pdf_url"]
    doc = await db.scalar(select(DemandDoc).where(DemandDoc.demand_id == did))
    xml = text_of(svc.path_of(doc.file_path))
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    upto = [i for i in ledger.schedule if i.name in ("Booking", "Registration", "Plinth")]
    for want in (
        f"DMD-{did:05d}",
        "Anita Desai",
        "Habitat",
        LEGAL["developer_legal_name"],
        LEGAL["gstin"],
        BANK["account_number"],
        BANK["ifsc"],
        "Escrow",
        svc.money(sum(i.amount for i in upto if i.name != "Registration" or i.demanded_on)),
    ):
        assert want in xml, want
    assert "{{" not in xml and "{%" not in xml and "Company Logo" not in xml
    assert xml.count("______") == 1  # only the address, which this test customer has not given


def test_principal_and_gst_follow_the_ledger():
    """(A) and (B): stages demanded so far, less payments, each of which covers a stage's consideration and GST
    in the stage's own ratio (a GST payment clears GST first)."""
    from types import SimpleNamespace as S

    from app.models.payment import FundSource, ReceiptStatus

    stages = [
        S(seq=1, amount=1000, gst=50, demanded_on=TODAY, due_date=TODAY, trigger_type=None),
        S(seq=2, amount=2000, gst=100, demanded_on=TODAY, due_date=TODAY, trigger_type=None),
        S(seq=3, amount=3000, gst=150, demanded_on=None, due_date=None, trigger_type=None),
    ]
    ledger = S(schedule=stages)

    def pay(rid, source, **by_stage):
        allocs = [S(stage_seq=int(k[1:]), amount=v) for k, v in by_stage.items()]
        return S(
            id=rid,
            status=ReceiptStatus.confirmed,
            source=source,
            received_on=TODAY,
            allocations=allocs,
        )

    import app.services.demand_doc as m

    orig_due = m.ledger_svc.is_due
    m.ledger_svc.is_due = lambda i, d: i.demanded_on is not None
    try:
        f = svc.figures(ledger, [pay(1, FundSource.own, s1=1030, s2=500)], 2, TODAY)
        g = svc.figures(
            ledger, [pay(2, FundSource.gst, s2=100), pay(3, FundSource.own, s2=1000)], 2, TODAY
        )
    finally:
        m.ledger_svc.is_due = orig_due
    # 1,030 on stage 1 = 981 + 49 GST (1000:50); 500 on stage 2 = 476 + 24 GST (2000:100). Stage 3 isn't demanded yet.
    assert f["due"] == 3000 and f["received"] == 981 + 476 and f["A"] == 3000 - 1457
    assert f["cgst"] + f["sgst"] == 150 and f["gst_received"] == 49 + 24 and f["B"] == 150 - 73
    # a GST payment clears GST first; then 1,000 own funds can only go to consideration
    assert g["gst_received"] == 100 and g["received"] == 1000 and g["B"] == 50


async def test_sending_attaches_the_letter_made_as_of_that_day(login_as, db, case):
    pid, crm, url, did = await approved(login_as, db, case)
    assert (await crm.post(f"{url}/{did}/issue", json={"method": "email"})).status_code == 200
    vs = (await crm.get(f"{url}/{did}/doc")).json()["versions"]
    assert [v["version"] for v in vs] == [2, 1]  # made again when sent
    m = await db.scalar(
        select(CommMessage).where(
            CommMessage.event == "demand_issued", CommMessage.channel == "email"
        )
    )
    assert m.attachment_name == f"Demand DMD-{did:05d}.pdf"
    assert (
        len(PdfReader(io.BytesIO(comms.attachment_file(m.attachment_path).read_bytes())).pages) == 1
    )
    d = await db.get(Demand, did)
    xml = text_of(
        svc.path_of(
            (
                await db.scalar(
                    select(DemandDoc).where(DemandDoc.demand_id == did, DemandDoc.version == 2)
                )
            ).file_path
        )
    )
    assert d.due_date.strftime("%d-%m-%Y") in xml  # the real due date, 15 days from sending


async def test_a_letter_edited_by_staff_is_the_one_sent(login_as, db, case):
    pid, crm, url, did = await approved(login_as, db, case)
    d = await db.get(Demand, did)
    edited = await api._new_version(db, d, b"PK edited letter", "edited", None)
    await db.commit()
    assert (await crm.post(f"{url}/{did}/issue", json={"method": "email"})).status_code == 200
    vs = (await crm.get(f"{url}/{did}/doc")).json()["versions"]
    assert [v["version"] for v in vs] == [edited.version, 1] and vs[0]["source"] == "edited"


@pytest.mark.real_demand_pdf
async def test_no_pdf_no_sending(login_as, db, case, monkeypatch):
    async def broken(doc):
        doc.pdf_error = "The PDF couldn't be made (RuntimeError: editor down)"

    monkeypatch.setattr(api, "make_pdf", broken)
    pid, crm, url, did = await approved(login_as, db, case)
    r = await crm.post(f"{url}/{did}/issue", json={"method": "email"})
    assert r.status_code == 422 and "letter's PDF isn't ready" in r.text and "editor down" in r.text
    assert (await db.get(Demand, did)).status == DemandStatus.approved
    assert await db.scalar(select(CommMessage).where(CommMessage.event == "demand_issued")) is None


@pytest.mark.real_demand_pdf
async def test_one_click_skips_a_customer_whose_letter_failed(login_as, db, case, monkeypatch):
    from tests.conftest import blank_pdf
    from tests.test_demand_bulk import second_customer

    bad_case = {"id": None}

    async def make(doc):
        if doc.case_id == bad_case["id"]:
            doc.pdf_error = "editor down"
        else:
            doc.pdf_path, doc.pdf_error = svc.store(blank_pdf(), "pdf"), None

    monkeypatch.setattr(api, "make_pdf", make)
    pid, crm, url, did = await approved(login_as, db, case)
    other = await second_customer(db, login_as, case)
    await register_agreement(db, other)
    bad_case["id"] = other
    r = (await crm.post(f"/api/projects/{pid}/demands/send", json={})).json()
    assert r["sent"] == 1 and [f["case_id"] for f in r["failed"]] == [other]
    assert "1 not sent" in r["message"]
    assert all(
        x.status != DemandStatus.issued
        for x in await db.scalars(select(Demand).where(Demand.case_id == other))
    )


async def test_who_can_prepare_it(login_as, db, case):
    pid, crm, url, did = await approved(login_as, db, case)
    aud, _ = await login_as(Role.auditor)
    s = (await aud.get(f"{url}/{did}/doc")).json()
    assert s["can_edit"] is False and s["versions"]
    assert (await aud.post(f"{url}/{did}/doc/create", json={"replace": True})).status_code == 403
    site, _ = await login_as(Role.site)
    assert (await site.get(f"{url}/{did}/doc")).status_code == 403
    assert (await crm.post(f"{url}/{did}/doc/create", json={})).status_code == 409
    s = (await crm.post(f"{url}/{did}/doc/create", json={"replace": True})).json()
    assert [v["version"] for v in s["versions"]] == [2, 1]


async def test_interest_shows_in_the_letter(login_as, db, case):
    pid, crm, url, did = await approved(login_as, db, case, name="1st Slab")
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    # the slab this demand asks for is 15 days past due; Plinth (another instalment) 20 days
    slab = next(i for i in ledger.schedule if i.name == "1st Slab")
    slab.demanded_on, slab.due_date = TODAY - timedelta(days=30), TODAY - timedelta(days=15)
    plinth = next(i for i in ledger.schedule if i.name == "Plinth")
    plinth.demanded_on, plinth.due_date = TODAY - timedelta(days=35), TODAY - timedelta(days=20)
    await db.commit()
    s = (await crm.post(f"{url}/{did}/doc/create", json={"replace": True})).json()
    doc = await db.get(DemandDoc, s["versions"][0]["id"])
    xml = text_of(svc.path_of(doc.file_path))
    from app.services.demand_interest import simple

    own = simple(slab.amount, 10.85, 15)  # only this demand's slab: none on Plinth
    assert svc.money(own + simple(plinth.amount, 10.85, 20)) not in xml
    assert (
        svc.money(own) in xml
        and "8.85% + 2% = 10.85% per annum" in xml
        and "GST on interest @18%" in xml
    )


async def test_the_sent_letter_counts_interest_from_its_own_due_date(login_as, db, case):
    """The letter emailed is filled after the stages take the letter's due date: a slab whose milestone
    was reached long ago (provisional due date already past) isn't charged interest on the day it's sent."""
    import re

    pid, crm, url, did = await approved(login_as, db, case, name="1st Slab")
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    slab = next(i for i in ledger.schedule if i.name == "1st Slab")
    slab.demanded_on, slab.due_date = TODAY - timedelta(days=40), TODAY - timedelta(days=25)
    await db.commit()
    r = await crm.post(f"{url}/{did}/issue", json={"method": "email"})
    assert r.status_code == 200, r.text
    doc = await db.scalar(
        select(DemandDoc).where(DemandDoc.demand_id == did).order_by(DemandDoc.version.desc())
    )
    t = " ".join(re.sub(r"<[^>]+>", " ", text_of(svc.path_of(doc.file_path))).split())
    assert "Total Dues Towards Interest 0.00" in t, t[t.find("Interest on delayed") :][:300]


async def test_a_sent_letter_can_be_updated_with_todays_interest_and_emailed(login_as, db, case):
    """The letter sent on time shows no interest (section C is 0.00). Once its due date passes, staff can
    fill it again as of today (a new version, the sent one stays) and email it to the customer."""
    import re

    from app.models.postsales import CustomerProfile
    from app.services import demands as dsvc

    pid, crm, url, did = await approved(login_as, db, case, name="Plinth")
    assert (await crm.post(f"{url}/{did}/issue", json={"method": "email"})).status_code == 200
    doc_url = f"{url}/{did}/doc"
    first = (await crm.get(doc_url)).json()["versions"][0]

    async def interest_text(version_id):
        v = await db.get(DemandDoc, version_id)
        t = " ".join(re.sub(r"<[^>]+>", " ", text_of(svc.path_of(v.file_path))).split())
        return t[t.find("Total Dues Towards Interest") :][:45]

    assert (await interest_text(first["id"])).startswith("Total Dues Towards Interest 0.00")
    # the customer doesn't pay: 5 days past the due date
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    d = await db.get(Demand, did)
    stage = next(i for i in ledger.schedule if i.seq == d.stage_seq)
    stage.due_date = d.due_date = TODAY - timedelta(days=5)  # the letter's due date too
    d.issued_at = sent_on(d.due_date)  # and its demand date
    await db.commit()
    live = next(x for x in (await crm.get(url)).json()["demands"] if x["id"] == did)
    assert live["interest_today"] > 0
    # only a sent demand can be updated; an ordinary version can't be "sent again"
    r = await crm.post(f"{doc_url}/{first['id']}/send")
    assert r.status_code == 422 and "today's interest" in r.json()["detail"]
    s = (await crm.post(f"{doc_url}/create", json={"replace": True, "as_of_today": True})).json()
    new = s["versions"][0]
    assert new["source"] == "interest" and new["as_of"] == TODAY.isoformat() and s["issued"]
    assert first["id"] in [v["id"] for v in s["versions"][1:]]  # the sent version stays
    shown = await interest_text(new["id"])
    amount = float(shown.split()[4].replace(",", ""))
    assert amount > 0 and round(amount) == live["interest_today"], shown
    # email it
    p = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == case))
    p.email = "anita@example.com"
    e = comms.EVENTS["demand_interest_update"]
    db.add(
        CommTemplate(
            event="demand_interest_update",
            channel="email",
            version=1,
            subject=e["subject"],
            body=e["email"],
            mandatory=True,
            status="approved",
        )
    )
    await db.commit()
    r = await crm.post(f"{doc_url}/{new['id']}/send")
    assert r.status_code == 200, r.text
    assert (
        r.json()["message"]
        == f"Sent to the customer: {dsvc.code(d)} with interest of Rs {live['interest_today']:,}"
    )
    assert r.json()["versions"][0]["sent_to"] == "anita@example.com"
    m = await db.scalar(select(CommMessage).where(CommMessage.event == "demand_interest_update"))
    assert m is not None and f"Rs {live['interest_today']:,}" in m.body and m.attachment_path
    # the same version isn't sent twice
    assert (await crm.post(f"{doc_url}/{new['id']}/send")).status_code == 422


async def test_every_customers_letter_can_be_updated_with_todays_interest(
    login_as, db, case, monkeypatch
):
    """Centralize › Interest letters: every sent demand with interest due on its own slabs, updated with
    today's interest and optionally emailed."""
    import re

    from app.models.postsales import CustomerProfile
    from app.services import interest_letters
    from app.tasks import postsales as tasks
    from tests.test_demands import report

    pid, crm, url, plinth_id = await approved(login_as, db, case, name="Plinth")
    assert (await crm.post(f"{url}/{plinth_id}/issue", json={"method": "email"})).status_code == 200
    fin, _ = await login_as(Role.finance)
    assert (await fin.get("/api/collections/interest-letters")).json()["rows"] == []  # not late yet
    # the next slab is demanded and sent too
    pm, _ = await login_as(Role.project_manager)
    chk, _ = await login_as(Role.finance_approver)
    m = (await report(pm, pid, name="1st Slab", when=TODAY)).json()
    await crm.post(f"/api/projects/{pid}/milestones/{m['id']}/verify")
    slab = next(x for x in (await fin.get(url)).json()["demands"] if x["stage_name"] == "1st Slab")
    await fin.post(f"{url}/{slab['id']}/submit")
    await chk.post(f"{url}/{slab['id']}/approve")
    assert (
        await crm.post(f"{url}/{slab['id']}/issue", json={"method": "email"})
    ).status_code == 200
    # Plinth isn't paid: 5 days past its due date
    db.expire_all()
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    d = await db.get(Demand, plinth_id)
    next(i for i in ledger.schedule if i.seq == d.stage_seq).due_date = TODAY - timedelta(days=5)
    d.due_date = TODAY - timedelta(days=5)  # the letter's due date
    d.issued_at = sent_on(d.due_date)  # and its demand date
    p = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == case))
    p.email = "anita@example.com"
    e = comms.EVENTS["demand_interest_update"]
    db.add(
        CommTemplate(
            event="demand_interest_update",
            channel="email",
            version=1,
            subject=e["subject"],
            body=e["email"],
            mandatory=True,
            status="approved",
        )
    )
    await db.commit()
    live = next(x for x in (await fin.get(url)).json()["demands"] if x["id"] == plinth_id)
    rows = (await fin.get("/api/collections/interest-letters")).json()["rows"]
    slab_live = next(x for x in (await fin.get(url)).json()["demands"] if x["id"] == slab["id"])
    # the 1st Slab letter isn't late, but it carries the Plinth letter's interest (28 Dec 2026)
    assert [(r["demand_id"], r["interest"]) for r in rows] == [
        (plinth_id, live["interest_today"]),
        (slab["id"], slab_live["interest_today"]),
    ]
    assert 0 < slab_live["interest_today"] <= live["interest_today"]
    # staff start it; it runs in the background
    queued = []
    monkeypatch.setattr(tasks.interest_letters, "delay", lambda *a: queued.append(a))
    mgmt, _ = await login_as(Role.management)  # sees Centralize, doesn't send letters
    assert (await mgmt.post("/api/collections/interest-letters", json={})).status_code == 403
    r = await fin.post("/api/collections/interest-letters", json={"email": True})
    assert r.status_code == 200 and r.json()["queued"] == 2
    user_id, ids, email = queued[0]
    assert ids == [plinth_id, slab["id"]] and email is True
    # what the background job does
    done = await interest_letters.update(db, TODAY, user_id, ids, email)
    assert (done["updated"], done["emailed"], done["failed"]) == (2, 2, [])
    v = await db.scalar(
        select(DemandDoc).where(DemandDoc.demand_id == plinth_id).order_by(DemandDoc.version.desc())
    )
    assert v.source == "interest" and v.as_of == TODAY and v.sent_to == "anita@example.com"
    t = " ".join(re.sub(r"<[^>]+>", " ", text_of(svc.path_of(v.file_path))).split())
    shown = t[t.find("Total Dues Towards Interest") :].split()[4]
    assert round(float(shown.replace(",", ""))) == live["interest_today"]
    # the 1st Slab letter is updated too, with the interest carried from the Plinth letter
    assert (
        await db.scalar(
            select(DemandDoc).where(
                DemandDoc.demand_id == slab["id"], DemandDoc.source == "interest"
            )
        )
        is not None
    )
    assert "2 letter(s) updated with today's interest, 2 emailed" == interest_letters.summary(
        done, True
    )


async def test_the_interest_letters_job_tells_whoever_asked(login_as, db):
    from app.models.notification import Notification
    from app.tasks import postsales as tasks

    _, user = await login_as(Role.finance)
    text = await tasks._interest_letters(user.id, [], False)  # nothing to update
    assert text == "0 letter(s) updated with today's interest"
    n = await db.scalar(select(Notification).where(Notification.user_id == user.id))
    assert n.type == "interest_letters" and n.body == text and n.link == "/collections"


async def test_interest_counts_from_the_due_date_printed_on_the_sent_letter(login_as, db, case):
    """DMD-00047 (manager's working): the letter was made on its demand date and edited in Word, so it
    went out as it was: "within 1 days, i.e. by 15-12-2026 (calculated from the demand date)", though it
    was sent later. Interest counts from that printed date, not from a date counted from the send day."""
    from app.api import demand_doc as doc_api
    from app.models.postsales import PostSalesCase

    pid, crm, url, did = await approved(login_as, db, case, name="Plinth")
    c = await db.get(PostSalesCase, case)
    d = await db.get(Demand, did)
    made_on, printed = TODAY - timedelta(days=8), TODAY - timedelta(days=7)
    v = await doc_api.generate(db, c, d, None, made_on, printed)
    data = svc.path_of(v.file_path).read_bytes()
    edited = await doc_api._new_version(db, d, data, "edited", None)  # saved in the Word editor
    await db.commit()
    assert svc.printed_due(svc.path_of(edited.file_path)) == printed
    if not edited.pdf_path:
        await doc_api.make_pdf(edited)
        await db.commit()
    r = await crm.post(f"{url}/{did}/issue", json={"method": "email"})
    assert r.status_code == 200, r.text
    db.expire_all()
    d = await db.get(Demand, did)
    d.issued_at = sent_on(made_on)  # demand date: the day the letter was made
    await db.commit()
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    assert d.due_date == printed
    assert next(i for i in ledger.schedule if i.seq == d.stage_seq).due_date == printed
    fin, _ = await login_as(Role.finance)
    row = next(x for x in (await fin.get(url)).json()["demands"] if x["id"] == did)
    from tests.test_interest_rework import expected, letter_unpaid

    want = expected(
        *await letter_unpaid(db, case, did), 7
    )  # all unpaid on it, from the due date printed on it
    assert abs(row["interest_today"] - want) <= 1


async def test_the_repair_reads_the_due_date_from_each_sent_letter(login_as, db, case):
    import importlib.util
    from pathlib import Path

    pid, crm, url, did = await approved(login_as, db, case, name="Plinth")
    assert (await crm.post(f"{url}/{did}/issue", json={"method": "email"})).status_code == 200
    db.expire_all()
    d = await db.get(Demand, did)
    sent_due = d.due_date
    # the stored due date drifted from the one printed in the sent letter
    d.due_date = sent_due + timedelta(days=3)
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    next(i for i in ledger.schedule if i.seq == d.stage_seq).due_date = sent_due + timedelta(days=3)
    await db.commit()
    path = next(
        Path(__file__).parent.parent.joinpath("alembic", "versions").glob("*b7d2e4f6a8c1*.py")
    )
    spec = importlib.util.spec_from_file_location("repair_printed_due", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    changed = await db.run_sync(lambda s: m.repair(s.connection()))
    await db.commit()
    assert changed == 1
    db.expire_all()
    d = await db.get(Demand, did)
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    assert d.due_date == sent_due
    assert next(i for i in ledger.schedule if i.seq == d.stage_seq).due_date == sent_due
