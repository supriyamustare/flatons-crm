"""Stage 2 onboarding link: staff send it, the customer verifies with a code, reviews details (filling empty
ones, correcting others by request), adds joint purchasers, uploads KYC, consents and submits."""

import re

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.main import app
from app.models import PostSalesCase, Role
from app.models.comms import CommMessage
from app.models.postsales import CoApplicant, CustomerProfile, KycDocument
from app.models.ticket import Ticket
from app.services import comms
from tests import test_ledger
from tests.test_comms import approved
from tests.test_portal import PDF, portal_on, second_case  # noqa: F401

case = test_ledger.case


async def send_link(login_as, db, case_id):
    crm, _ = await login_as(Role.crm_manager)
    r = await crm.post(f"/api/post-sales/cases/{case_id}/onboarding-link")
    assert r.status_code == 200, r.text
    m = await db.scalar(
        select(CommMessage)
        .where(CommMessage.case_id == case_id, CommMessage.event == "onboarding_link")
        .order_by(CommMessage.id.desc())
    )
    token = re.search(r"/portal/onboarding/([\w-]+)", m.body).group(1)
    return crm, r.json(), m, token


def client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def verify(c, outbox, token):
    assert (
        await c.post(f"/api/onboarding/{token}/code", json={"channel": "email"})
    ).status_code == 200
    code = re.search(r"\b(\d{6})\b", outbox[-1][2]).group(1)
    r = await c.post(f"/api/onboarding/{token}/verify", json={"channel": "email", "code": code})
    assert r.status_code == 200, r.text
    return r.json()


async def test_link_is_staff_sent_and_needs_the_portal(login_as, db, case, monkeypatch):
    crm, _ = await login_as(Role.crm_manager)
    s = (await crm.get(f"/api/post-sales/cases/{case}/onboarding-link")).json()
    assert s["portal_ready"] is False and s["can_send"] is False and s["invite"] is None
    r = await crm.post(f"/api/post-sales/cases/{case}/onboarding-link")
    assert r.status_code == 422 and "customer portal" in r.text
    fin, _ = await login_as(Role.finance)
    assert (await fin.post(f"/api/post-sales/cases/{case}/onboarding-link")).status_code == 403


async def test_full_onboarding(login_as, db, case, portal_on):  # noqa: F811
    await approved(
        login_as,
        event="onboarding_link",
        subject=comms.EVENTS["onboarding_link"]["subject"],
        body=comms.EVENTS["onboarding_link"]["email"],
    )
    crm, s, m, token = await send_link(login_as, db, case)
    assert (
        s["invite"]["email"] == "m9000000001@example.com"
        and s["onboarding_status"] == "otp_verification"
    )
    assert (
        m.status == "queued" and m.recipient == "m9000000001@example.com"
    )  # before consent: a service email
    # a new link replaces the old one
    _, _, _, token = await send_link(login_as, db, case)
    old = re.search(
        r"/portal/onboarding/([\w-]+)",
        (
            await db.scalars(
                select(CommMessage.body)
                .where(CommMessage.event == "onboarding_link")
                .order_by(CommMessage.id)
            )
        ).first(),
    ).group(1)
    c = client()
    assert (await c.get(f"/api/onboarding/{old}")).status_code == 404
    info = (await c.get(f"/api/onboarding/{token}")).json()
    assert (
        info["email"].startswith("m9")
        and "*" in info["email"]
        and info["signed_in"] is False
        and info["unit"] == "1101"
    )
    assert (await c.get(f"/api/onboarding/{token}/details")).status_code == 401

    # the code: wrong, then right
    await c.post(f"/api/onboarding/{token}/code", json={"channel": "email"})
    assert portal_on[-1][0] == "m9000000001@example.com"
    bad = await c.post(
        f"/api/onboarding/{token}/verify",
        json={
            "channel": "email",
            "code": "000000" if "000000" not in portal_on[-1][2] else "111111",
        },
    )
    assert bad.status_code == 400
    assert (await verify(c, portal_on, token))["verified"] is True
    assert (await db.get(PostSalesCase, case)).onboarding_status.value == "documents_pending"
    # someone else's browser with the link but no code gets nowhere
    assert (await client().get(f"/api/onboarding/{token}/details")).status_code == 401

    d = (await c.get(f"/api/onboarding/{token}/details")).json()
    assert (
        {"legal_name", "mobile", "email"} <= set(d["locked"])
        and "pan" not in d["locked"]
        and d["can_edit"]
    )
    base = f"/api/onboarding/{token}"
    r = await c.put(f"{base}/details", json={"legal_name": "Someone Else"})
    assert r.status_code == 409 and "request a correction" in r.text
    assert (await c.put(f"{base}/details", json={"pan": "abcde1234x"})).json()["profile"][
        "pan"
    ] == "ABCDE1234X"
    assert (
        await c.put(f"{base}/details", json={"pan": "ABCDE9999Z"})
    ).status_code == 409  # on file now
    assert (await c.put(f"{base}/details", json={"pan": "123"})).status_code == 422
    d = (
        await c.put(
            f"{base}/details",
            json={
                "correspondence_address": "Flat 2, Lotus Apartments, Pune 411001",
                "preferred_language": "Marathi",
                "contact_whatsapp": True,
                "consent_portal": True,
                "consent_electronic": True,
            },
        )
    ).json()
    assert d["profile"]["preferred_language"] == "Marathi" and d["consents"] == {
        "portal": True,
        "electronic": True,
        "data": False,
    }

    r = await c.post(
        f"{base}/corrections",
        json={"field": "legal_name", "new_value": "Anita R. Desai", "note": "As on my PAN"},
    )
    assert r.status_code == 201 and "TKT-" in r.json()["message"]
    t = await db.scalar(select(Ticket).where(Ticket.subcategory == "Onboarding correction"))
    assert t.case_id == case and "Anita R. Desai" in t.description and t.channel == "portal"
    assert (await db.get(CustomerProfile, case)).legal_name != "Anita R. Desai"  # never overwritten

    # joint purchasers: the customer's own can be removed, staff-entered ones can't
    db.add(CoApplicant(case_id=case, name="Staff Entered", sort_order=1))
    await db.commit()
    d = (
        await c.post(
            f"{base}/co-applicants",
            json={
                "name": "Raj Desai",
                "relation": "Spouse",
                "pan": "fghij5678k",
                "ownership_pct": "50",
            },
        )
    ).json()
    mine = next(x for x in d["co_applicants"] if x["name"] == "Raj Desai")
    staffs = next(x for x in d["co_applicants"] if x["name"] == "Staff Entered")
    assert mine["can_remove"] and not staffs["can_remove"] and mine["pan"] == "FGHIJ5678K"
    assert (await c.delete(f"{base}/co-applicants/{staffs['id']}")).status_code == 404
    d = (await c.delete(f"{base}/co-applicants/{mine['id']}")).json()
    assert [x["name"] for x in d["co_applicants"]] == ["Staff Entered"]
    await db.delete(await db.get(CoApplicant, staffs["id"]))
    await db.commit()

    # submit: needs confirmation, consent and every document
    r = await c.post(f"{base}/submit")
    assert (
        r.status_code == 422
        and "Confirm that your details" in r.text
        and "Consent for processing" in r.text
        and "PAN card" in r.text
    )
    d = (await c.get(f"{base}/details")).json()
    for i, req in enumerate(d["requirements"]):
        r = await c.post(
            f"{base}/kyc",
            data={"doc_type": req["accepted_types"][0]},
            files={"file": (f"doc{i}.pdf", PDF + bytes([i]) * 10, "application/pdf")},
        )
        assert r.status_code == 201, r.text
    assert (
        await db.get(PostSalesCase, case)
    ).onboarding_status.value == "documents_pending"  # waits for the customer's submit
    doc = await db.scalar(select(KycDocument).where(KycDocument.case_id == case))
    assert doc.uploaded_by_id is None
    await c.put(f"{base}/details", json={"consent_data": True, "confirm_details": True})
    d = (await c.post(f"{base}/submit")).json()
    assert d["status"] == "under_review" and d["can_edit"] is False and d["submitted_at"]
    assert (await c.put(f"{base}/details", json={"preferred_language": "Hindi"})).status_code == 422
    s = (await crm.get(f"/api/post-sales/cases/{case}/onboarding-link")).json()
    assert (
        s["invite"]["submitted_at"] and s["invite"]["email_verified_at"] and s["can_send"] is False
    )


async def test_sent_automatically_on_accept(login_as, db, case, portal_on):  # noqa: F811
    other = await second_case(db, login_as)  # books and accepts with the portal on
    msgs = list(await db.scalars(select(CommMessage.event).where(CommMessage.case_id == other)))
    assert (
        "onboarding_pending" not in msgs
    )  # the link replaces the plain "onboarding pending" email
    crm, _ = await login_as(Role.crm_manager)
    s = (await crm.get(f"/api/post-sales/cases/{other}/onboarding-link")).json()
    assert s["invite"] is not None and s["onboarding_status"] == "otp_verification"


async def test_codes_are_limited(login_as, db, case, portal_on):  # noqa: F811
    await approved(
        login_as,
        event="onboarding_link",
        subject=comms.EVENTS["onboarding_link"]["subject"],
        body=comms.EVENTS["onboarding_link"]["email"],
    )
    _, _, _, token = await send_link(login_as, db, case)
    c = client()
    for _ in range(5):
        assert (
            await c.post(f"/api/onboarding/{token}/code", json={"channel": "email"})
        ).status_code == 200
    assert (
        await c.post(f"/api/onboarding/{token}/code", json={"channel": "email"})
    ).status_code == 429
    for _ in range(5):
        await c.post(f"/api/onboarding/{token}/verify", json={"channel": "email", "code": "000001"})
    code = re.search(r"\b(\d{6})\b", portal_on[-1][2]).group(1)
    assert (
        await c.post(f"/api/onboarding/{token}/verify", json={"channel": "email", "code": code})
    ).status_code == 400  # too many tries
    assert (
        await c.post(f"/api/onboarding/{token}/code", json={"channel": "sms"})
    ).status_code == 422  # no SMS provider yet
