from datetime import timedelta

from sqlalchemy import select

from app.models import Role
from app.models.agreement import Agreement
from tests import test_ledger
from tests.test_ledger import PAID, TODAY
from tests.test_mis import setup_money

case = test_ledger.case


async def test_every_customer_with_slab_wise_demands_and_payments(login_as, db, case):
    plinth, slab = await setup_money(login_as, db, case)
    fin, _ = await login_as(Role.finance)
    r = (await fin.get("/api/collections")).json()
    sl = r["slabs"]
    assert sl.index("Booking") < sl.index("Plinth") < sl.index("1st Slab")  # schedule order
    row = r["rows"][0]
    assert (
        row["case_id"] == case
        and row["booking_date"]
        and row["agreement_date"] is None
        and row["agreement_status"] == "not started"
    )
    b, p, s1 = row["stages"]["Booking"], row["stages"]["Plinth"], row["stages"]["1st Slab"]
    assert b["paid"] == PAID and b["demanded"] == b["amount"]
    assert (p["demanded"], p["paid"], p["due"]) == (plinth, 0, plinth)
    assert (s1["demanded"], s1["paid"]) == (slab, 0)  # demanded, due in 5 days
    later = [row["stages"][k] for k in sl[sl.index("1st Slab") + 1 :]]
    assert later and all(
        v["demanded"] == 0 and v["due"] == 0 for v in later
    )  # not demanded yet: nothing due
    st = row["stages"].values()
    assert (
        row["paid"] == PAID
        and row["demanded"] == sum(v["demanded"] for v in st) >= b["amount"] + plinth + slab
    )
    assert (
        row["dues"] == sum(v["due"] for v in st)
        and row["dues"] >= plinth + slab
        and row["overdue"] == plinth
    )
    assert r["totals"]["dues"] == row["dues"]


async def test_agreement_date_search_filter_export_and_roles(login_as, db, case):
    await setup_money(login_as, db, case)
    db.add(
        Agreement(
            case_id=case,
            executed_on=TODAY - timedelta(days=2),
            registered_on=TODAY - timedelta(days=1),
            registration_no="HVL-12345-2026",
        )
    )
    await db.commit()
    crm, _ = await login_as(Role.crm_manager)
    row = (await crm.get("/api/collections")).json()["rows"][0]
    assert (
        row["agreement_date"] == (TODAY - timedelta(days=1)).isoformat()
        and row["agreement_status"] == "registered"
        and row["agreement_no"] == "HVL-12345-2026"
    )
    assert len((await crm.get("/api/collections?q=hvl-12345")).json()["rows"]) == 1
    assert len((await crm.get("/api/collections?q=nobody-by-this-name")).json()["rows"]) == 0
    assert len((await crm.get(f"/api/collections?q={row['case_code']}")).json()["rows"]) == 1
    assert len((await crm.get("/api/collections?project_id=99999")).json()["rows"]) == 0
    csv = await crm.get("/api/collections/export")
    lines = csv.text.strip().splitlines()
    assert (
        csv.status_code == 200
        and lines[0].startswith(
            "Case,Customer,Project,Unit,Booking date,Agreement no.,Agreement date"
        )
        and "Plinth demanded,Plinth paid" in lines[0]
    )
    assert len(lines) == 2
    year = str((TODAY - timedelta(days=1)).year)
    assert (
        "Agreement year" in lines[0] and f",{year}," in lines[1] and ",HVL-12345-2026," in lines[1]
    )
    by_year = lambda y: crm.get(f"/api/collections/export?year={y}")  # noqa: E731
    assert len((await by_year(year)).text.strip().splitlines()) == 2
    assert len((await by_year(int(year) - 1)).text.strip().splitlines()) == 1  # header only
    assert len((await by_year("none")).text.strip().splitlines()) == 1
    ex, _ = await login_as(Role.executive)
    assert (await ex.get("/api/collections")).status_code == 403
    _ = select


async def test_one_column_per_slab_however_the_name_was_typed(login_as, db, case):
    """A slab typed differently ("1st slab ", "1ST  Slab") still lands in the one "1st Slab" column, and a slab
    listed twice in a ledger is added up rather than overwritten."""
    from app.models.ledger import Ledger

    plinth, slab = await setup_money(login_as, db, case)
    db.expunge_all()
    led = await db.scalar(select(Ledger).where(Ledger.case_id == case))
    second = next(i for i in led.schedule if i.name == "2nd Slab")
    extra = second.amount + second.gst
    second.name = "1ST  slab "
    await db.commit()
    fin, _ = await login_as(Role.finance)
    r = (await fin.get("/api/collections")).json()
    assert [x for x in r["slabs"] if x.casefold().startswith("1st")] == [
        "1st Slab"
    ] and "2nd Slab" not in r["slabs"]
    v = r["rows"][0]["stages"]["1st Slab"]
    assert (
        v["demanded"] == slab and v["amount"] == slab + extra
    )  # the renamed one isn't demanded yet
