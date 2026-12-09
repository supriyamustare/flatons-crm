"""One click (CRM manager or admin): every completed milestone's demand is approved and sent to every booked customer."""

import pytest
from sqlalchemy import func, select

from app.models import PostSalesCase, Role
from app.models.comms import CommMessage
from app.models.demand import Demand, DemandStatus
from app.models.inventory import Building, Unit
from tests import test_ledger
from tests.test_demands import BANK, LEGAL, approved_ledger, project_id, register_agreement, report
from tests.test_ledger import PAID, PRICE, TODAY

case = test_ledger.case
pytestmark = pytest.mark.certificates  # the architect's certificate is required here


async def second_customer(db, login_as, case_id, floor=15, name="Rohit Patil", mobile="9000000002"):
    """Another booked flat in the same building, on a higher floor."""
    admin, _ = await login_as(Role.admin)
    building = await db.scalar(select(Building.id))
    await admin.post(
        f"/api/buildings/{building}/generate",
        json={"floor_from": floor, "floor_to": floor, "units_per_floor": 1, "unit_type": "studio"},
    )
    used = select(func.count()).select_from(Unit)
    assert await db.scalar(used) >= 2
    from app.models.booking import Booking

    taken = set(await db.scalars(select(Booking.unit_id)))
    unit_id = await db.scalar(select(Unit.id).where(Unit.id.not_in(taken)).order_by(Unit.id.desc()))
    lead = (
        await admin.post(
            "/api/leads",
            json={
                "name": name,
                "mobile": mobile,
                "email": f"m{mobile}@example.com",
                "source": "99acres",
            },
        )
    ).json()["lead"]
    bk = (
        await admin.post(
            "/api/bookings",
            json={
                "lead_id": lead["id"],
                "unit_id": unit_id,
                "booking_date": TODAY.isoformat(),
                "agreed_price": PRICE,
                "booking_amount": PAID,
            },
        )
    ).json()
    cid = await db.scalar(select(PostSalesCase.id).where(PostSalesCase.booking_id == bk["id"]))
    pse, _ = await login_as(Role.postsales_exec)
    await pse.post(f"/api/post-sales/cases/{cid}/accept")
    await approved_ledger(login_as, cid)
    return cid


def _pdf() -> bytes:
    import io

    from pypdf import PdfWriter

    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


CERT = _pdf()


async def upload_certificate(c, pid, mid, name="Plinth"):
    r = await c.post(
        f"/api/projects/{pid}/milestones/{mid}/architect-certificate",
        files={"file": (f"{name} architect certificate.pdf", CERT, "application/pdf")},
    )
    assert r.status_code == 200, r.text
    return r.json()


async def setup(db, login_as, case_id, milestones=("Plinth", "1st Slab"), certify=True):
    from app.models.comms import CommTemplate
    from app.services import comms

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
    await approved_ledger(login_as, case_id)
    other = await second_customer(db, login_as, case_id)
    pid = await project_id(db, case_id)
    admin, _ = await login_as(Role.admin)
    await admin.put(f"/api/projects/{pid}/legal", json=LEGAL)
    await admin.put(f"/api/projects/{pid}/bank", json=BANK)
    pm, _ = await login_as(Role.project_manager)
    crm, _ = await login_as(Role.crm_manager)
    ids = {}
    for name in milestones:
        m = (await report(pm, pid, name=name)).json()
        assert (
            await crm.post(f"/api/projects/{pid}/milestones/{m['id']}/verify")
        ).status_code == 200
        ids[name] = m["id"]
        if certify:
            await upload_certificate(crm, pid, m["id"], name)
    return pid, other, crm, ids


async def statuses(db, case_id):
    return sorted(
        (d.stage_name, d.status.value)
        for d in await db.scalars(select(Demand).where(Demand.case_id == case_id))
    )


async def test_one_click_sends_every_completed_slab_to_every_customer_whatever_the_floor(
    login_as, db, case
):
    pid, other, crm, _ = await setup(db, login_as, case)
    for c in (case, other):
        await register_agreement(db, c)
    # created at verification, but nothing sent yet
    assert await statuses(db, case) == [("1st Slab", "draft"), ("Plinth", "draft")]
    p = (await crm.get(f"/api/projects/{pid}/demands/send-preview")).json()
    assert p["customers"] == 2 and p["demands"] == 2 and p["stages"] == 4 and p["held"] == []
    units = {r["unit"]: r["stages"] for r in p["to_send"]}
    assert all(s == ["Plinth", "1st Slab"] for s in units.values())  # floor 11 and floor 15 alike
    r = await crm.post(f"/api/projects/{pid}/demands/send", json={})
    assert r.status_code == 200, r.text
    assert r.json()["sent"] == 2 and r.json()["message"] == "Sent 2 demands to 2 customers"
    for c in (case, other):
        # one demand covering both slabs; the separate drafts are replaced
        assert await statuses(db, c) == [
            ("1st Slab", "cancelled"),
            ("Plinth", "cancelled"),
            ("Plinth + 1st Slab", "issued"),
        ]
        d = await db.scalar(
            select(Demand).where(Demand.case_id == c, Demand.status == DemandStatus.issued)
        )
        assert d.approved_by_id and d.issued_by_id and d.letter and len(d.covers) == 2
    # one email per customer, with the one demand's letter
    msgs = list(
        await db.scalars(
            select(CommMessage).where(
                CommMessage.event == "demand_issued", CommMessage.channel == "email"
            )
        )
    )
    assert len(msgs) == 2
    both = await db.scalar(
        select(Demand).where(Demand.case_id == case, Demand.status == DemandStatus.issued)
    )
    assert both.stage_amount > 0 and both.total_due == both.stage_amount + both.previous_dues
    # pressing again sends nothing more
    assert (await crm.post(f"/api/projects/{pid}/demands/send", json={})).json()["sent"] == 0


async def test_customers_without_a_registered_agreement_are_held_and_listed(login_as, db, case):
    pid, other, crm, _ = await setup(db, login_as, case)
    await register_agreement(db, case)  # only the first customer
    p = (await crm.get(f"/api/projects/{pid}/demands/send-preview")).json()
    assert [r["case_id"] for r in p["to_send"]] == [case]
    held = p["held"][0]
    assert (
        held["case_id"] == other
        and "agreement is registered" in held["reason"]
        and held["stages"] == ["Plinth", "1st Slab"]
    )
    r = (await crm.post(f"/api/projects/{pid}/demands/send", json={})).json()
    assert r["sent"] == 1
    assert await statuses(db, other) == [
        ("1st Slab", "draft"),
        ("Plinth", "draft"),
    ]  # kept, not sent


async def test_one_milestone_only(login_as, db, case):
    pid, other, crm, ids = await setup(db, login_as, case)
    for c in (case, other):
        await register_agreement(db, c)
    r = (
        await crm.post(f"/api/projects/{pid}/demands/send", json={"milestone_id": ids["Plinth"]})
    ).json()
    assert r["sent"] == 2
    assert await statuses(db, case) == [("1st Slab", "draft"), ("Plinth", "issued")]


async def test_a_customer_who_booked_after_the_slab_still_gets_it(login_as, db, case):
    """Stages verified before a booking's ledger existed have no draft demand: the button creates it."""
    pid, other, crm, _ = await setup(db, login_as, case, milestones=("Plinth",))
    late = await second_customer(
        db, login_as, case, floor=16, name="Late Buyer", mobile="9000000003"
    )
    for c in (case, other, late):
        await register_agreement(db, c)
    p = (await crm.get(f"/api/projects/{pid}/demands/send-preview")).json()
    assert {r["customer"]: r["stages"] for r in p["to_send"]}.get("Late Buyer") == ["Plinth"]
    await crm.post(f"/api/projects/{pid}/demands/send", json={})
    assert await statuses(db, late) == [("Plinth", "issued")]


async def test_who_can_press_it_and_project_details_needed(login_as, db, case):
    pid, other, crm, _ = await setup(db, login_as, case)
    for role in (Role.finance, Role.finance_approver, Role.postsales_exec, Role.executive):
        c, _ = await login_as(role)
        assert (await c.post(f"/api/projects/{pid}/demands/send", json={})).status_code == 403
    admin, _ = await login_as(Role.admin)
    assert (await admin.get(f"/api/projects/{pid}/demands/send-preview")).status_code == 200
    from app.models.project_legal import ProjectBank

    bank = await db.scalar(select(ProjectBank).where(ProjectBank.project_id == pid))
    await db.delete(bank)
    await db.commit()
    r = await crm.post(f"/api/projects/{pid}/demands/send", json={})
    assert r.status_code == 422
    assert (
        await db.scalar(
            select(func.count()).select_from(Demand).where(Demand.status == DemandStatus.issued)
        )
        == 0
    )


async def test_a_new_booking_gets_one_demand_for_every_completed_slab(login_as, db, case):
    """Booked after Plinth and 1st Slab were complete: the first demand covers both, as one demand."""
    pid, other, crm, _ = await setup(db, login_as, case)
    late = await second_customer(
        db, login_as, case, floor=16, name="Late Buyer", mobile="9000000003"
    )
    await register_agreement(db, late)
    assert [s for s, _ in await statuses(db, late)] == []  # no demands yet
    p = (await crm.get(f"/api/projects/{pid}/demands/send-preview")).json()
    row = next(r for r in p["to_send"] if r["case_id"] == late)
    assert row["stages"] == ["Plinth", "1st Slab"]
    await crm.post(f"/api/projects/{pid}/demands/send", json={})
    assert await statuses(db, late) == [("Plinth + 1st Slab", "issued")]
    d = await db.scalar(select(Demand).where(Demand.case_id == late))
    assert len(d.covers) == 2 and d.total_due == d.stage_amount + d.previous_dues

    # the next slab: one demand for it, with anything unpaid from before as earlier dues
    pm, _ = await login_as(Role.project_manager)
    m = (await report(pm, pid, name="2nd Slab")).json()
    await crm.post(f"/api/projects/{pid}/milestones/{m['id']}/verify")
    await upload_certificate(crm, pid, m["id"], "2nd Slab")
    await crm.post(f"/api/projects/{pid}/demands/send", json={})
    nxt = await db.scalar(
        select(Demand).where(Demand.case_id == late, Demand.stage_name == "2nd Slab")
    )
    assert nxt.status == DemandStatus.issued and nxt.covers is None
    assert (
        nxt.previous_dues == d.total_due
    )  # everything earlier is still unpaid (both slabs + the booking stage)
