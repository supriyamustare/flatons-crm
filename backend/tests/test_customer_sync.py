"""Editing a lead's name, mobile or email updates the booking and the post-sales customer profile, unless
post-sales had deliberately changed that detail."""

from sqlalchemy import select

from app.models import Booking, PostSalesCase, Role
from app.models.lead import LeadActivity
from app.models.postsales import CaseEvent, CustomerProfile
from tests import test_ledger

case = test_ledger.case


async def parts(db, case_id):
    db.expunge_all()
    c = await db.get(PostSalesCase, case_id)
    return await db.get(Booking, c.booking_id), await db.get(CustomerProfile, case_id)


async def test_lead_changes_reach_the_booking_and_post_sales(login_as, db, case):
    b, p = await parts(db, case)
    admin, _ = await login_as(Role.admin)
    r = await admin.patch(
        f"/api/leads/{b.lead_id}",
        json={"name": "Anita Rao", "mobile": "9876501234", "email": "anita.rao@example.com"},
    )
    assert r.status_code == 200, r.text
    b, p = await parts(db, case)
    assert (b.customer_name, b.customer_mobile, b.customer_email) == (
        "Anita Rao",
        "+919876501234",
        "anita.rao@example.com",
    )
    assert (p.legal_name, p.mobile, p.email) == (
        "Anita Rao",
        "+919876501234",
        "anita.rao@example.com",
    )
    ev = await db.scalar(
        select(CaseEvent).where(CaseEvent.case_id == case, CaseEvent.action == "updated_from_lead")
    )
    assert set(ev.details["fields"]) == {"legal_name", "mobile", "email"}
    act = await db.scalar(
        select(LeadActivity)
        .where(LeadActivity.lead_id == b.lead_id, LeadActivity.type == "updated")
        .order_by(LeadActivity.id.desc())
    )
    assert (
        any("name" in x for x in act.details["also_updated"]) and "not_updated" not in act.details
    )
    # the case page shows the new name
    crm, _ = await login_as(Role.crm_manager)
    assert (await crm.get(f"/api/post-sales/cases/{case}")).json()["customer"] == "Anita Rao"


async def test_a_detail_post_sales_changed_is_kept(login_as, db, case):
    b, p = await parts(db, case)
    p.legal_name = "Anita Ramesh Desai"  # corrected by post-sales, as on the PAN
    bk = await db.get(Booking, b.id)
    bk.customer_name = "Anita Ramesh Desai"
    await db.commit()
    admin, _ = await login_as(Role.admin)
    await admin.patch(
        f"/api/leads/{b.lead_id}", json={"name": "Anita D.", "email": "new@example.com"}
    )
    b, p = await parts(db, case)
    assert p.legal_name == "Anita Ramesh Desai" and b.customer_name == "Anita Ramesh Desai"
    assert p.email == "new@example.com" and b.customer_email == "new@example.com"
    act = await db.scalar(
        select(LeadActivity)
        .where(LeadActivity.lead_id == b.lead_id, LeadActivity.type == "updated")
        .order_by(LeadActivity.id.desc())
    )
    assert any("name" in x for x in act.details["not_updated"])


async def test_other_lead_edits_touch_nothing_else(login_as, db, case):
    b, p = await parts(db, case)
    admin, _ = await login_as(Role.admin)
    await admin.patch(f"/api/leads/{b.lead_id}", json={"city": "Nashik"})
    assert (
        await db.scalar(
            select(CaseEvent).where(
                CaseEvent.case_id == case, CaseEvent.action == "updated_from_lead"
            )
        )
        is None
    )
