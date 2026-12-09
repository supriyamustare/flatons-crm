"""The welcome email (queued when a flat is booked) and the CRM introduction (queued when a CRM is assigned),
from the company's formats."""

from sqlalchemy import select

from app.models import PostSalesCase, Role, Unit
from app.models.comms import CommMessage
from app.services import comms
from tests import test_ledger
from tests.conftest import new_project
from tests.test_comms import approved
from tests.test_ledger import HABITAT, PAID, PRICE, TODAY

case = test_ledger.case


async def messages(db, case_id, event):
    return list(
        await db.scalars(
            select(CommMessage)
            .where(CommMessage.case_id == case_id, CommMessage.event == event)
            .order_by(CommMessage.id)
        )
    )


async def book(db, login_as, commitments=None, channel_partner=None, signer=None):
    admin, _ = await login_as(Role.admin)
    project = await new_project(db, "Optima Heights")
    project.cost_sheet = {
        **HABITAT,
        "possession_timeline": "December 2028, with a grace period of 6 months",
        "specifications": "Vitrified flooring, modular kitchen, clubhouse and pool",
        "welcome_signer_id": signer,
    }
    await db.commit()
    b = (await admin.post(f"/api/projects/{project.id}/buildings", json={"name": "Tower A"})).json()
    await admin.post(
        f"/api/buildings/{b['id']}/generate",
        json={"floor_from": 5, "floor_to": 5, "units_per_floor": 1, "unit_type": "2bhk"},
    )
    unit = await db.scalar(select(Unit).where(Unit.project_id == project.id))
    unit.carpet_sqft = 650
    await db.commit()
    lead = (
        await admin.post(
            "/api/leads",
            json={
                "name": "Rahul Sharma",
                "mobile": "9000000005",
                "email": "rahul@example.com",
                "source": "99acres",
            },
        )
    ).json()["lead"]
    r = await admin.post(
        "/api/bookings",
        json={
            "lead_id": lead["id"],
            "unit_id": unit.id,
            "booking_date": TODAY.isoformat(),
            "agreed_price": PRICE,
            "booking_amount": PAID,
            "commitments": commitments,
            "channel_partner": channel_partner,
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["commitments"] == commitments
    return project, await db.scalar(
        select(PostSalesCase.id).where(PostSalesCase.booking_id == r.json()["id"])
    )


async def test_welcome_email_on_booking(login_as, db):
    await approved(
        login_as,
        event="booking_welcome",
        subject=comms.EVENTS["booking_welcome"]["subject"],
        body=comms.EVENTS["booking_welcome"]["email"],
    )
    admin, _ = await login_as(Role.admin)
    sonal = (
        await admin.post(
            "/api/users",
            json={
                "email": "sonal@flatons.in",
                "full_name": "Sonal Rathore",
                "role": "crm_manager",
                "password": "Str0ng-Passw0rd!",
                "mobile": "98765 43210",
            },
        )
    ).json()
    assert sonal["mobile"] == "+919876543210"
    project, case_id = await book(
        db,
        login_as,
        commitments="Free modular kitchen upgrade",
        channel_partner="Square Realty",
        signer=sonal["id"],
    )
    assert await messages(db, case_id, "booking_welcome") == []  # not automatic any more
    crm, _ = await login_as(Role.crm_manager)
    st = (await crm.get(f"/api/post-sales/cases/{case_id}/customer-emails")).json()
    assert st["welcome"]["template_ready"] and st["welcome"]["last"] is None and st["can_send"]
    r = await crm.post(f"/api/post-sales/cases/{case_id}/customer-emails/welcome")
    assert r.status_code == 200, r.text
    assert (
        r.json()["welcome"]["last"]["status"] == "queued" and r.json()["welcome"]["times_sent"] == 1
    )
    [m] = await messages(db, case_id, "booking_welcome")
    # no onboarding consent yet: it still goes to the email given at booking
    assert (
        m.status == "queued"
        and m.recipient == "rahul@example.com"
        and m.subject
        == "Welcome to Optima Heights – Confirmation of Flat Details & Commercial Terms"
    )
    body = m.body
    for line in (
        "Dear Rahul Sharma,",
        f"Date: {TODAY.strftime('%d %b %Y')}",
        "Building/Tower: Tower A",
        "Floor: 5",
        "Flat Configuration: 2 BHK",
        "Carpet Area: 650 sq ft",
        "Channel Partner: Square Realty",
        "Basic Sale Price: ₹ 32,25,000",
        "Taxes/GST (if applicable): ₹ 32,250",
        "Total Agreement Value (excluding GST): ₹ 32,25,000",
        "Stamp duty ₹ 2,25,800",
        "Booking Amount Paid: ₹ 3,22,500",
        "Payment Plan: Booking 10%",
        "Possession Timeline: December 2028, with a grace period of 6 months",
        "Specifications & Amenities: Vitrified flooring",
        "Maintenance & Other Charges: As per the Agreement for Sale",
        "Additional Commitments, if any: Free modular kitchen upgrade",
        "Sonal Rathore\nCustomer Relationship Manager\nOptima Heights\nMobile: +919876543210",
    ):
        assert line in body, line
    assert "{" not in body and "}" not in body

    # the project can name who signs it; only an active CRM manager
    asha = (
        await admin.post(
            "/api/users",
            json={
                "email": "asha@flatons.in",
                "full_name": "Asha Kulkarni",
                "role": "crm_manager",
                "password": "Str0ng-Passw0rd!",
            },
        )
    ).json()
    tpl = (await admin.get(f"/api/projects/{project.id}/cost-sheet")).json()
    ex, exu = await login_as(Role.postsales_exec)
    bad = await admin.put(
        f"/api/projects/{project.id}/cost-sheet", json={**tpl, "welcome_signer_id": exu.id}
    )
    assert bad.status_code == 422
    r = await admin.put(
        f"/api/projects/{project.id}/cost-sheet",
        json={
            **tpl,
            "welcome_signer_id": asha["id"],
            "maintenance_terms": "Rs 3 per sq ft a month",
        },
    )
    assert r.status_code == 200, r.text
    from app.services.welcome import welcome_context

    db.expunge_all()
    ctx = await welcome_context(db, await db.get(PostSalesCase, case_id))
    assert (
        ctx["crm_name"] == "Asha Kulkarni"
        and ctx["crm_mobile"] == "—"
        and ctx["maintenance"] == "Rs 3 per sq ft a month"
    )


async def test_no_approved_template_means_no_email(login_as, db):
    _, case_id = await book(db, login_as)
    crm, _ = await login_as(Role.crm_manager)
    r = await crm.post(f"/api/post-sales/cases/{case_id}/customer-emails/welcome")
    assert r.status_code == 422 and "isn't approved yet" in r.text
    assert await messages(db, case_id, "booking_welcome") == []
    fin, _ = await login_as(Role.finance)
    assert (
        await fin.post(f"/api/post-sales/cases/{case_id}/customer-emails/welcome")
    ).status_code == 403


async def test_introduction_by_button(login_as, db, case):
    await approved(
        login_as,
        event="crm_introduction",
        subject=comms.EVENTS["crm_introduction"]["subject"],
        body=comms.EVENTS["crm_introduction"]["email"],
    )
    admin, _ = await login_as(Role.admin)
    crm, _ = await login_as(Role.crm_manager)
    priya = (
        await admin.post(
            "/api/users",
            json={
                "email": "priya@flatons.in",
                "full_name": "Priya Nair",
                "role": "postsales_exec",
                "password": "Str0ng-Passw0rd!",
                "mobile": "9123456780",
            },
        )
    ).json()
    _, exu = await login_as(Role.postsales_exec)
    # assigning a CRM no longer sends anything by itself
    assert (
        await crm.post(f"/api/post-sales/cases/{case}/assign", json={"owner_id": priya["id"]})
    ).status_code == 200
    assert await messages(db, case, "crm_introduction") == []
    st = (await crm.get(f"/api/post-sales/cases/{case}/customer-emails")).json()
    assert st["default_crm_id"] == priya["id"] and {c["name"] for c in st["crms"]} >= {
        "Priya Nair",
        exu.full_name,
    }
    fin, finu = await login_as(Role.finance)
    bad = await crm.post(
        f"/api/post-sales/cases/{case}/customer-emails/introduction", json={"crm_id": finu.id}
    )
    assert bad.status_code == 422
    r = await crm.post(
        f"/api/post-sales/cases/{case}/customer-emails/introduction", json={"crm_id": priya["id"]}
    )
    assert r.status_code == 200, r.text
    assert r.json()["introduction"]["last"]["signed_by"] == "Priya Nair"
    [m] = await messages(db, case, "crm_introduction")
    assert (
        m.status == "queued" and m.subject == "Welcome & Introduction – Your Dedicated CRM Manager"
    )
    assert (
        "My name is Priya Nair" in m.body
        and "Mobile: +919123456780" in m.body
        and "Email: priya@flatons.in" in m.body
    )
    # it can be sent again, from someone else too
    await crm.post(
        f"/api/post-sales/cases/{case}/customer-emails/introduction", json={"crm_id": priya["id"]}
    )
    await crm.post(
        f"/api/post-sales/cases/{case}/customer-emails/introduction", json={"crm_id": exu.id}
    )
    intros = await messages(db, case, "crm_introduction")
    assert (
        len(intros) == 3
        and f"My name is {exu.full_name}" in intros[2].body
        and "Mobile: —" in intros[2].body
    )

    # clearing a mobile
    r = await admin.patch(f"/api/users/{priya['id']}", json={"mobile": None})
    assert r.status_code == 200 and r.json()["mobile"] is None


async def test_welcome_can_be_sent_again(login_as, db):
    await approved(
        login_as,
        event="booking_welcome",
        subject=comms.EVENTS["booking_welcome"]["subject"],
        body=comms.EVENTS["booking_welcome"]["email"],
    )
    _, case_id = await book(db, login_as)
    crm, _ = await login_as(Role.crm_manager)
    for _ in range(2):
        assert (
            await crm.post(f"/api/post-sales/cases/{case_id}/customer-emails/welcome")
        ).status_code == 200
    assert len(await messages(db, case_id, "booking_welcome")) == 2
    assert await messages(db, case_id, "crm_introduction") == []  # nothing goes with it by itself


async def test_no_welcome_no_introduction_at_booking(login_as, db):
    await approved(
        login_as,
        event="crm_introduction",
        subject=comms.EVENTS["crm_introduction"]["subject"],
        body=comms.EVENTS["crm_introduction"]["email"],
    )
    _, case_id = await book(db, login_as)
    assert (
        await messages(db, case_id, "booking_welcome") == []
        and await messages(db, case_id, "crm_introduction") == []
    )
