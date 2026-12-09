import io

from openpyxl import load_workbook
from sqlalchemy import select

from app.models import Role
from app.models.booking import Booking
from app.models.inventory import Unit, UnitStatus, UnitType
from app.models.loan import Loan
from tests import test_ledger
from tests.test_ledger import PAID
from tests.test_mis import setup_money

case = test_ledger.case


async def test_every_flat_of_the_project_with_its_buyer_and_money(login_as, db, case):
    await setup_money(login_as, db, case)
    booking = await db.scalar(select(Booking))
    db.add(Loan(case_id=case, lender="HDFC Bank"))
    sold_unit = await db.get(Unit, booking.unit_id)
    for no, st in (("Z-901", UnitStatus.available), ("Z-902", UnitStatus.withdrawn)):
        db.add(
            Unit(
                project_id=sold_unit.project_id,
                building_id=sold_unit.building_id,
                floor_id=sold_unit.floor_id,
                unit_no=no,
                unit_type=UnitType.office,
                status=st,
            )
        )
    await db.commit()
    units = list(await db.scalars(select(Unit).where(Unit.project_id == booking.project_id)))
    fin, _ = await login_as(Role.finance)
    r = (await fin.get("/api/flat-report")).json()
    rows = [x for x in r["rows"] if x["project_id"] == booking.project_id]
    assert len(rows) == len(units)  # every flat, sold or not
    sold = next(x for x in rows if x["case_id"] == case)
    assert sold["booking_code"] == f"BKG-{booking.id:05d}" and sold["customer"]
    assert sold["agreed_price"] == booking.agreed_price and sold["received"] == PAID
    assert sold["demanded"] > 0 and sold["dues"] > 0 and sold["overdue"] > 0
    assert sold["balance"] == sold["total_payable"] - PAID
    assert sold["loan"] == "HDFC Bank" and sold["possession"] == "Not started"
    assert sold["kyc"] and sold["agreement_status"] == "Not started"
    unsold = [x for x in rows if x["customer"] is None]
    assert {x["unit"]: x["status"] for x in unsold} == {"Z-901": "Available", "Z-902": "Withdrawn"}
    assert all(x["received"] is None and x["loan"] is None for x in unsold)
    s = next(p for p in r["projects"] if p["project_id"] == booking.project_id)
    assert (
        s["flats"] == len(units)
        and s["booked"] == 1
        and s["available"] == 1
        and s["received"] == PAID
    )
    assert s["sales_value"] == booking.agreed_price and s["dues"] == sold["dues"]
    keys = [(x["tower"], x["floor"] if isinstance(x["floor"], int) else 0, x["unit"]) for x in rows]
    assert keys == sorted(keys)  # tower, floor, flat order
    one = (await fin.get(f"/api/flat-report?project_id={booking.project_id}")).json()
    assert len(one["projects"]) == 1 and len(one["rows"]) == len(units)
    assert (await fin.get("/api/flat-report?project_id=99999")).json()["rows"] == []


async def test_excel_and_csv_downloads_and_who_can_see_it(login_as, db, case):
    await setup_money(login_as, db, case)
    crm, _ = await login_as(Role.crm_manager)
    x = await crm.get("/api/flat-report/export")
    assert x.status_code == 200 and "Flat-wise report" in x.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames[0] == "Summary" and len(wb.sheetnames) >= 2
    assert wb["Summary"]["A1"].value == "Project" and wb["Summary"]["G1"].value == "Sales value"
    sheet = wb[wb.sheetnames[1]]
    head = [c.value for c in sheet[1]]
    assert head[:3] == ["Tower", "Floor", "Unit"] and "Received" in head and "Agreement no." in head
    c = await crm.get("/api/flat-report/export?format=csv")
    lines = c.text.strip().splitlines()
    assert lines[0].startswith("Project,Tower,Floor,Unit,Type") and len(lines) == 1 + len(
        (await crm.get("/api/flat-report")).json()["rows"]
    )
    for role in (Role.management, Role.manager, Role.auditor, Role.postsales_exec):
        cl, _ = await login_as(role)
        assert (await cl.get("/api/flat-report")).status_code == 200
    ex, _ = await login_as(Role.executive)
    assert (await ex.get("/api/flat-report")).status_code == 403
