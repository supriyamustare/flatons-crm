from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import Notification, Role
from app.models.comms import CommMessage, CommTemplate
from app.models.feedback import CustomerFeedback
from app.models.postsales import CustomerProfile, PostSalesCase
from app.models.task import FollowUpTask, TaskStatus
from app.services import feedback as svc
from app.services import mis
from tests import test_ledger
from tests.test_agreements import full_review
from tests.test_ledger import TODAY
from tests.test_portal import customer, portal_on, sign_in  # noqa: F401
from tests.test_tickets import raise_

case = test_ledger.case


def url(case_id: int, tail: str = "") -> str:
    return f"/api/post-sales/cases/{case_id}/feedback{tail}"


async def close_ticket(c, case_id: int, csat: int | None, category: str = "defect") -> int:
    tid = (await raise_(c, case_id, category=category)).json()["id"]
    await c.post(f"/api/tickets/{tid}/acknowledge", json={"text": "Noted."})
    await c.post(f"/api/tickets/{tid}/propose", json={"text": "Fixed"})
    await c.post(
        f"/api/tickets/{tid}/confirmation", json={"confirmed": True, "csat": csat, "comment": "ok"}
    )
    r = await c.post(f"/api/tickets/{tid}/close", json={"closure_reason": "resolved"})
    assert r.status_code == 200, r.text
    return tid


async def test_closing_a_complaint_records_the_rating_and_a_low_one_opens_a_review(
    login_as, db, case
):
    pse, _ = await login_as(Role.postsales_exec)
    mgr, mgr_user = await login_as(Role.crm_manager)
    mgr_id = (
        await db.get(PostSalesCase, case)
    ).owner_id or mgr_user.id  # the case's CRM owns the review
    tid = await close_ticket(pse, case, csat=2)
    db.expire_all()
    fb = await db.scalar(select(CustomerFeedback).where(CustomerFeedback.ref == f"TKT-{tid:05d}"))
    assert (
        fb.event == "complaint_closed"
        and fb.rating == 2
        and fb.response_channel == "ticket"
        and fb.negative
    )
    assert (
        fb.review_status == "open"
        and fb.review_owner_id == mgr_id
        and fb.review_due == mis.today() + timedelta(days=2)
    )
    task = await db.get(FollowUpTask, fb.review_task_id)
    assert (
        task.assigned_to_id == mgr_id
        and task.status == TaskStatus.pending
        and fb.number in task.notes
    )
    assert await db.scalar(
        select(Notification).where(
            Notification.type == "negative_feedback", Notification.user_id == mgr_id
        )
    )
    good = await close_ticket(pse, case, csat=5)
    fb2 = await db.scalar(select(CustomerFeedback).where(CustomerFeedback.ref == f"TKT-{good:05d}"))
    assert (
        fb2.rating == 5 and fb2.review_status is None and fb2.repeat_complaints == 1
    )  # the earlier complaint
    # closed as a duplicate: nothing to ask about
    dup = (await raise_(pse, case, category="document", title="Dup", priority="low")).json()["id"]
    await pse.post(
        f"/api/tickets/{dup}/close", json={"closure_reason": "duplicate", "note": "Same as before"}
    )
    assert (
        await db.scalar(select(CustomerFeedback).where(CustomerFeedback.ref == f"TKT-{dup:05d}"))
        is None
    )


async def test_agreement_registration_asks_once_and_sends_when_the_template_is_approved(
    login_as, db, case
):
    pse, legal, _ = await full_review(login_as, db, case)
    p = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == case))
    p.consent_electronic_at, p.email = datetime.now(UTC), "anita@example.com"
    db.add(
        CommTemplate(
            event="feedback_request",
            channel="email",
            version=1,
            language="English",
            subject="How did we do?",
            body="Dear {customer}, thank you for your {about}. Please rate us under My Feedback. Ref {case_code}.",
            mandatory=False,
            delay_minutes=0,
            status="approved",
        )
    )
    await db.commit()

    await pse.put(
        f"/api/post-sales/cases/{case}/agreement/execution",
        json={
            "stamp_duty_paid_on": TODAY.isoformat(),
            "registration_fee_paid_on": TODAY.isoformat(),
            "appointment_at": datetime.now(UTC).isoformat(),
            "id_docs_ready": True,
        },
    )
    r = await legal.post(
        f"/api/post-sales/cases/{case}/agreement/register",
        json={
            "executed_on": TODAY.isoformat(),
            "registration_no": "HVL-1-777-2026",
            "registered_on": TODAY.isoformat(),
        },
    )
    assert r.status_code == 200, r.text
    fbs = list(await db.scalars(select(CustomerFeedback).where(CustomerFeedback.case_id == case)))
    assert [(f.event, f.department, f.responded_at) for f in fbs] == [
        ("agreement_registered", "legal", None)
    ]
    msg = await db.scalar(select(CommMessage).where(CommMessage.event == "feedback_request"))
    assert msg is not None and msg.status == "queued", msg.reason
    assert "agreement registration" in msg.body and "My Feedback" in msg.body
    c = await db.get(PostSalesCase, case)
    assert (
        await svc.request(db, c, "agreement_registered", fbs[0].ref, "legal", "again") is None
    )  # once per event


async def test_customer_answers_on_the_portal_and_the_review_is_closed_with_an_action(
    login_as,
    db,
    case,
    portal_on,  # noqa: F811
):  # noqa: F811
    c = await db.get(PostSalesCase, case)
    fb = await svc.request(db, c, "possession", "POS-1", "crm", "possession handover")
    await db.commit()
    await customer(db, case)
    cust = await sign_in(portal_on)
    mine = (await cust.get(f"/api/portal/cases/{case}/feedback")).json()
    assert mine[0]["number"] == fb.number and not mine[0]["answered"]
    base = f"/api/portal/cases/{case}/feedback/{fb.id}"
    assert (
        await cust.post(base, json={"rating": 4, "unresolved": True})
    ).status_code == 422  # say what
    r = (
        await cust.post(
            base,
            json={
                "rating": 4,
                "comments": "Smooth",
                "unresolved": True,
                "unresolved_detail": "Second car-park key not given",
            },
        )
    ).json()
    assert r["being_reviewed"] and "look into" in r["message"]
    assert (await cust.post(base, json={"rating": 5})).status_code == 409
    exe, _ = await login_as(Role.postsales_exec)
    row = (await exe.get(url(case))).json()["items"][0]
    assert (
        row["negative"]
        and row["review_status"] == "open"
        and not row["can_act"]
        and row["unresolved_detail"].startswith("Second")
    )
    assert (
        await exe.post(url(case, f"/{fb.id}/close"), json={"note": "Done already"})
    ).status_code == 403
    mgr, mgr_user = await login_as(Role.crm_manager)
    site, site_user = await login_as(Role.after_sales)
    site_id, site_name = site_user.id, site_user.full_name
    assert (
        await mgr.post(url(case, f"/{fb.id}/close"), json={"note": "Nothing to do"})
    ).status_code == 422  # action first
    bad = {
        "corrective_action": "Hand over the key",
        "action_owner_id": site_id,
        "action_due": (TODAY - timedelta(days=1)).isoformat(),
    }
    assert (await mgr.post(url(case, f"/{fb.id}/action"), json=bad)).status_code == 422
    row = (
        await mgr.post(
            url(case, f"/{fb.id}/action"),
            json={**bad, "action_due": (TODAY + timedelta(days=3)).isoformat()},
        )
    ).json()["items"][0]
    assert (
        row["review_status"] == "action" and row["action_owner"] == site_name and row["can_close"]
    )
    # the action's owner can close it
    row = (
        await site.post(
            url(case, f"/{fb.id}/close"), json={"note": "Key handed over on site, customer signed"}
        )
    ).json()["items"][0]
    assert row["review_status"] == "closed" and row["closed_by"] == site_name
    fid = fb.id
    db.expire_all()
    task = await db.get(FollowUpTask, (await db.get(CustomerFeedback, fid)).review_task_id)
    assert task.status == TaskStatus.completed and task.completed_by_id == site_id
    assert [h["action"] for h in row["history"]] == [
        "requested",
        "answered",
        "review opened",
        "corrective action",
        "review closed",
    ]


async def test_staff_ask_and_record_a_phone_answer_and_the_report(login_as, db, case):
    exe, _ = await login_as(Role.postsales_exec)
    st = (
        await exe.post(
            url(case),
            json={"event": "inspection", "department": "projects", "about": "unit inspection"},
        )
    ).json()
    fid = st["items"][0]["id"]
    assert st["items"][0]["requested_by"] != "Automatic" and st["items"][0]["can_record"]
    assert (
        await exe.post(url(case, f"/{fid}/response"), json={"rating": 6, "channel": "phone"})
    ).status_code == 422
    row = (
        await exe.post(
            url(case, f"/{fid}/response"),
            json={"rating": 1, "comments": "Site was dirty", "channel": "phone"},
        )
    ).json()["items"][0]
    assert (
        row["rating"] == 1 and row["review_status"] == "open" and row["response_channel"] == "phone"
    )
    st = (
        await exe.post(
            url(case), json={"event": "other", "department": "finance", "about": "refund"}
        )
    ).json()
    await exe.post(
        url(case, f"/{st['items'][0]['id']}/response"), json={"rating": 5, "channel": "visit"}
    )
    db.add(
        CustomerFeedback(
            case_id=case,
            event="other",
            ref="MAN-X",
            about="old",
            department="crm",
            history=[],
            review_status="open",
            review_due=TODAY - timedelta(days=1),
        )
    )
    await db.commit()
    mg, _ = await login_as(Role.management)
    r = (await mg.get("/api/feedback-report")).json()
    assert (
        r["overall"]["requests"] == 3
        and r["overall"]["responses"] == 2
        and r["overall"]["response_rate"] == 67
        and r["overall"]["avg_rating"] == 3.0
    )
    dept = {d["key"]: d for d in r["by_department"]}
    assert (
        dept["projects"]["avg_rating"] == 1.0
        and dept["projects"]["negative"] == 1
        and dept["finance"]["avg_rating"] == 5.0
    )
    assert (
        r["by_project"][0]["requests"] == 3
        and r["overall"]["reviews_open"] == 2
        and r["overall"]["reviews_overdue"] == 1
    )
    assert [x["overdue"] for x in r["open_reviews"]] == [True, False]
    fin, _ = await login_as(Role.finance)
    assert (await fin.get(url(case))).status_code == 403
    ex, _ = await login_as(Role.executive)
    assert (await ex.get("/api/feedback-report")).status_code == 403
