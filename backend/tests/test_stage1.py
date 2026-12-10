"""Stage 1 handover details: captured by sales on the booking, copied to the post-sales case until it's accepted."""

from sqlalchemy import select

from app.models import Role
from app.models.postsales import CoApplicant, CustomerProfile
from tests.test_case_documents import up
from tests.test_postsales import accepted, booked  # noqa: F401  (fixture)

DETAILS = {
    "ownership_type": "joint",
    "customer_dob": "1985-04-12",
    "primary_share_pct": "60",
    "co_applicants": [
        {
            "name": "Rahul Desai",
            "relation": "Spouse",
            "mobile": "9876500000",
            "email": "rahul@example.com",
            "ownership_pct": "40",
        }
    ],
    "payment_plan_type": "construction_linked",
    "parking_type": "stilt",
    "parking_status": "allotted",
    "discount_amount": 50_000,
    "discount_note": "Festive offer approved by Priya (sales head)",
    "erp_id": "SAP-11223",
    "accounting_code": "CUST-0042",
}


def url(b) -> str:
    return f"/api/bookings/{b['booking']['id']}/handover-details"


async def checklist(c, case_id) -> dict:
    return {
        h["item"]: h for h in (await c.get(f"/api/post-sales/cases/{case_id}")).json()["handover"]
    }


async def test_sales_records_stage_1_and_the_case_is_filled_from_it(login_as, db, booked):  # noqa: F811
    ravi = booked["ravi"]
    mgr, mgr_user = await login_as(Role.manager)
    r = await ravi.patch(url(booked), json={**DETAILS, "sales_manager_id": mgr_user.id})
    assert r.status_code == 200, r.text
    h = r.json()["handover"]
    assert (
        h["ownership_type"] == "joint"
        and h["payment_plan_label"] == "Construction-linked"
        and h["parking_type_label"] == "Stilt"
    )
    assert (
        h["co_applicants"][0]["name"] == "Rahul Desai"
        and h["lead_code"]
        and r.json()["sales_manager"]["id"] == mgr_user.id
    )
    db.expire_all()
    p = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == booked["case_id"]))
    assert (
        p.ownership_type.value == "joint"
        and str(p.ownership_pct) == "60.00"
        and p.date_of_birth.isoformat() == "1985-04-12"
    )
    co = list(await db.scalars(select(CoApplicant).where(CoApplicant.case_id == booked["case_id"])))
    assert [(c.name, c.relation, str(c.ownership_pct), c.mobile) for c in co] == [
        ("Rahul Desai", "Spouse", "40.00", "9876500000")
    ]
    pse, _ = await login_as(Role.postsales_exec)
    items = await checklist(pse, booked["case_id"])
    for k in (
        "Co-applicant(s) for joint ownership",
        "Ownership shares add up to 100%",
        "Sales manager",
        "Payment plan type",
        "Parking (type and allocation)",
        "Date of birth",
        "Source system IDs (ERP or accounting code)",
    ):
        assert items[k]["ok"], k
    assert (
        not items["Booking document: Booking form"]["ok"]
        and not items["Booking document: Booking form"]["required"]
    )
    r = await up(
        pse,
        booked["case_id"],
        category="booking",
        doc_type="Booking form",
        title="Signed booking form",
    )
    assert r.status_code == 201, r.text
    r = await up(pse, booked["case_id"], n=2)  # other folders wait for acceptance
    assert r.status_code == 422 and "Only booking documents" in r.text
    items = await checklist(pse, booked["case_id"])
    assert (
        items["Booking document: Booking form"]["ok"]
        and not items["Booking document: Payment proof"]["ok"]
    )
    # replaced as a whole while the handover is pending
    r = await ravi.patch(
        url(booked),
        json={
            **DETAILS,
            "primary_share_pct": "50",
            "co_applicants": [{"name": "Meera Desai", "ownership_pct": "50"}],
        },
    )
    assert r.status_code == 200
    db.expire_all()
    co = list(await db.scalars(select(CoApplicant).where(CoApplicant.case_id == booked["case_id"])))
    assert [c.name for c in co] == ["Meera Desai"]
    # once post-sales accepts, booking edits no longer reach the case (that's a change request)
    await accepted(login_as, booked)
    r = await ravi.patch(
        url(booked),
        json={
            **DETAILS,
            "ownership_type": "individual",
            "primary_share_pct": None,
            "co_applicants": [],
        },
    )
    assert r.status_code == 200, r.text
    db.expire_all()
    p = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == booked["case_id"]))
    assert p.ownership_type.value == "joint", (
        p.ownership_type,
        r.json()["handover"]["ownership_type"],
    )


async def test_joint_ownership_must_be_complete_before_accepting(login_as, db, booked):  # noqa: F811
    ravi = booked["ravi"]
    assert (await ravi.patch(url(booked), json={"ownership_type": "joint"})).status_code == 200
    pse, _ = await login_as(Role.postsales_exec)
    items = await checklist(pse, booked["case_id"])
    assert items["Co-applicant(s) for joint ownership"] == {
        "item": "Co-applicant(s) for joint ownership",
        "ok": False,
        "required": True,
    }
    r = await pse.post(f"/api/post-sales/cases/{booked['case_id']}/accept")
    assert r.status_code == 422 and "Co-applicant(s) for joint ownership" in r.text


async def test_rules_and_who_may_edit(login_as, booked):  # noqa: F811
    ravi = booked["ravi"]
    bad = [
        (
            {
                "ownership_type": "joint",
                "primary_share_pct": "60",
                "co_applicants": [{"name": "Rahul", "ownership_pct": "30"}],
            },
            "100%",
        ),
        ({"discount_amount": 10_000}, "approved"),
        ({"ownership_type": "company"}, "company"),
        ({"ownership_type": "individual", "primary_share_pct": "50"}, "joint"),
        ({"customer_dob": "2099-01-01"}, "date of birth"),
    ]
    for body, words in bad:
        r = await ravi.patch(url(booked), json=body)
        assert r.status_code == 422 and words in r.text, (body, r.text)
    managers = (await ravi.get("/api/bookings/sales-managers")).json()
    assert managers and all(m["id"] != booked["ravi_user"].id for m in managers)
    exe, exe_user = await login_as(Role.executive)
    assert (
        await ravi.patch(url(booked), json={"sales_manager_id": exe_user.id})
    ).status_code == 422  # not a manager
    assert (await exe.patch(url(booked), json={"erp_id": "X1"})).status_code in (
        403,
        404,
    )  # not their booking
    r = await ravi.patch(
        url(booked),
        json={
            "ownership_type": "company",
            "entity_name": "Desai Holdings Pvt Ltd",
            "co_applicants": [{"name": "Someone"}],
        },
    )
    assert r.status_code == 422 and "signatory" in r.text


async def test_project_code(login_as, db):
    admin, _ = await login_as(Role.admin)
    r = await admin.post(
        "/api/projects",
        json={"name": "Optima Heights", "code": "opt-1", "developer_name": "Flatons Developers"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["code"] == "OPT-1"
    r2 = await admin.post(
        "/api/projects",
        json={"name": "Optima Two", "code": "OPT-1", "developer_name": "Flatons Developers"},
    )
    assert r2.status_code == 409 and "OPT-1" in r2.text
    assert (
        await admin.post(
            "/api/projects",
            json={"name": "Bad", "code": "a b", "developer_name": "Flatons Developers"},
        )
    ).status_code == 422
    pid = r.json()["id"]
    assert (await admin.patch(f"/api/projects/{pid}", json={"code": "OPT"})).json()["code"] == "OPT"
