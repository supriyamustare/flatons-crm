from datetime import timedelta

from sqlalchemy import select

from app.models import AuditLog, Role
from app.models.booking import Booking
from app.models.change_request import ChangeRequest
from app.models.postsales import CustomerProfile
from app.services import change_requests as svc
from tests import test_ledger
from tests.conftest import blank_pdf
from tests.test_ledger import TODAY

case = test_ledger.case
PDF = {"file": ("proof.pdf", blank_pdf(), "application/pdf")}


def url(case_id: int, tail: str = "") -> str:
    return f"/api/post-sales/cases/{case_id}/change-requests{tail}"


async def profile(db, case_id: int) -> CustomerProfile:
    db.expire_all()
    return await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == case_id))


async def test_mobile_change_raised_verified_approved_and_applied(login_as, db, case):
    p = await profile(db, case)
    before = p.mobile
    exe, _ = await login_as(Role.postsales_exec)
    assert (
        await exe.post(url(case), json={"kind": "mobile", "new_value": "12345"})
    ).status_code == 422
    r = await exe.post(
        url(case), json={"kind": "mobile", "new_value": "+91 98200 12345", "reason": "Lost old SIM"}
    )
    assert r.status_code == 201
    cr = r.json()["items"][0]
    assert (
        cr["number"] == f"CR-{cr['id']:05d}"
        and cr["new_value"] == "9820012345"
        and cr["status"] == "submitted"
        and cr["old_value"] == before
    )
    assert (
        await exe.post(url(case), json={"kind": "mobile", "new_value": "9820099999"})
    ).status_code == 409  # one open per contact field
    cid = cr["id"]
    v = await exe.post(url(case, f"/{cid}/verify"), json={})
    assert v.status_code == 422 and "supporting documents" in v.json()["detail"]
    st = (await exe.post(url(case, f"/{cid}/documents"), files=PDF)).json()
    doc = st["items"][0]["documents"][0]
    assert doc["name"] == "proof.pdf" and st["items"][0]["can_verify"]
    got = await exe.get(url(case, f"/{cid}/documents/{doc['id']}"))
    assert got.status_code == 200 and got.content.startswith(b"%PDF")
    assert (
        await exe.post(
            url(case, f"/{cid}/verify"), json={"note": "Checked with the customer on call"}
        )
    ).status_code == 200
    assert (
        await exe.post(url(case, f"/{cid}/approve"), json={"effective_date": TODAY.isoformat()})
    ).status_code == 403  # executives don't approve
    assert (
        await exe.delete(url(case, f"/{cid}/documents/{doc['id']}"))
    ).status_code == 409  # verified: documents locked
    assert (await profile(db, case)).mobile == before  # nothing applied yet
    mgr, _ = await login_as(Role.crm_manager)
    st = (
        await mgr.post(url(case, f"/{cid}/approve"), json={"effective_date": TODAY.isoformat()})
    ).json()
    row = st["items"][0]
    assert (
        row["status"] == "applied"
        and row["status_label"] == "Completed"
        and row["old_value"] == before
    )
    assert [h["action"] for h in row["history"]] == [
        "raised",
        "document added",
        "verified",
        "approved",
        "applied",
    ]
    assert (await profile(db, case)).mobile == "9820012345"
    booking = await db.scalar(select(Booking))
    assert booking.customer_mobile == "9820012345"
    actions = set(
        await db.scalars(select(AuditLog.action).where(AuditLog.action.like("change_request.%")))
    )
    assert {
        "change_request.raised",
        "change_request.verified",
        "change_request.approved",
        "change_request.applied",
    } <= actions
    again = await exe.post(url(case), json={"kind": "mobile", "new_value": "9820012345"})
    assert again.status_code == 422  # already the mobile number


async def test_someone_else_approves_and_future_dates_wait(login_as, db, case):
    mgr, _ = await login_as(Role.crm_manager)
    cid = (
        await mgr.post(url(case), json={"kind": "email", "new_value": "Anita.New@Example.com"})
    ).json()["items"][0]["id"]
    await mgr.post(url(case, f"/{cid}/documents"), files=PDF)
    row = (await mgr.post(url(case, f"/{cid}/verify"), json={})).json()["items"][0]
    assert (
        not row["can_decide"] and row["decide_blocker"] == "You raised it, so someone else approves"
    )
    later = TODAY + timedelta(days=3)
    assert (
        await mgr.post(url(case, f"/{cid}/approve"), json={"effective_date": later.isoformat()})
    ).status_code == 403
    admin, _ = await login_as(Role.admin)
    row = (
        await admin.post(
            url(case, f"/{cid}/approve"),
            json={"effective_date": later.isoformat(), "note": "From next week"},
        )
    ).json()["items"][0]
    assert (
        row["status"] == "approved"
        and not row["can_apply"]
        and row["new_value"] == "anita.new@example.com"
    )
    assert (
        await admin.post(url(case, f"/{cid}/apply"), json={})
    ).status_code == 422  # not before the effective date
    assert await svc.apply_due(db, TODAY) == 0
    assert await svc.apply_due(db, later) == 1
    await db.commit()
    assert (await profile(db, case)).email == "anita.new@example.com"
    cr = await db.get(ChangeRequest, cid)
    assert (
        cr.status == "applied"
        and cr.applied_by_id is None
        and cr.history[-1]["by"].startswith("CRM")
    )


async def test_ownership_change_follows_the_legal_process(login_as, db, case):
    legal_name = (await profile(db, case)).legal_name
    exe, _ = await login_as(Role.postsales_exec)
    cid = (
        await exe.post(
            url(case),
            json={"kind": "ownership", "new_value": "Add spouse Rahul Desai as joint owner"},
        )
    ).json()["items"][0]["id"]
    await exe.post(url(case, f"/{cid}/documents"), files=PDF)
    await exe.post(url(case, f"/{cid}/verify"), json={})
    mgr, _ = await login_as(Role.crm_manager)
    row = (
        await mgr.post(url(case, f"/{cid}/approve"), json={"effective_date": TODAY.isoformat()})
    ).json()["items"][0]
    assert (
        row["status"] == "approved" and row["legal"] and row["can_apply"]
    )  # never applied by the CRM itself
    lg, _ = await login_as(Role.legal)
    assert (
        await lg.post(url(case, f"/{cid}/apply"), json={})
    ).status_code == 422  # must say what was done
    row = (
        await lg.post(
            url(case, f"/{cid}/apply"),
            json={"note": "Deed of confirmation registered, doc no. 4567/2026"},
        )
    ).json()["items"][0]
    assert row["status"] == "applied" and row["applied_note"].startswith("Deed of confirmation")
    assert (
        await profile(db, case)
    ).legal_name == legal_name  # the CRM didn't touch the customer's name


async def test_reject_withdraw_and_who_can_see(login_as, db, case):
    exe, _ = await login_as(Role.postsales_exec)
    a = (
        await exe.post(
            url(case), json={"kind": "nominee", "new_value": "Nominee: Meera Desai (daughter)"}
        )
    ).json()["items"][0]["id"]
    b = (
        await exe.post(
            url(case),
            json={"kind": "correspondence_address", "new_value": "12 Park Street, Pune 411001"},
        )
    ).json()["items"][0]["id"]
    assert (await exe.post(url(case, f"/{a}/reject"), json={"note": "No"})).status_code == 403
    mgr, _ = await login_as(Role.crm_manager)
    assert (
        await mgr.post(url(case, f"/{a}/reject"), json={"note": ""})
    ).status_code == 422  # reason needed
    row = next(
        i
        for i in (
            await mgr.post(url(case, f"/{a}/reject"), json={"note": "Nominee form not signed"})
        ).json()["items"]
        if i["id"] == a
    )
    assert row["status"] == "rejected" and row["decision_note"] == "Nominee form not signed"
    assert (await exe.post(url(case, f"/{a}/documents"), files=PDF)).status_code == 409
    row = next(
        i
        for i in (
            await exe.post(
                url(case, f"/{b}/withdraw"), json={"note": "Customer changed their mind"}
            )
        ).json()["items"]
        if i["id"] == b
    )
    assert row["status"] == "withdrawn"
    aud, _ = await login_as(Role.auditor)
    assert len((await aud.get(url(case))).json()["items"]) == 2
    assert (
        await aud.post(url(case), json={"kind": "other", "new_value": "x y"})
    ).status_code == 403
    fin, _ = await login_as(Role.finance)
    assert (await fin.get(url(case))).status_code == 403
