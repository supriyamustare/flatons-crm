"""Reports › Flat-wise: every flat of every project on one line (or one project), with who bought it, the price,
what's been demanded, received and is due, and where the agreement, KYC, loan and possession stand.

Money comes from the same calculation as Centralize and the ledgers (confirmed receipts only)."""

import csv
import io
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select

from app.api import collections as centralize
from app.core.deps import DbSession, require_role
from app.models.booking import Booking, BookingStatus
from app.models.inventory import Building, Floor, Unit, UnitStatus
from app.models.loan import Loan
from app.models.possession import PossessionFile
from app.models.postsales import PostSalesCase
from app.models.project import Project
from app.models.user import Role, User
from app.services import mis
from app.services.audit import log_audit

router = APIRouter(prefix="/flat-report", tags=["reports"])
ROLES = (
    Role.admin,
    Role.management,
    Role.manager,
    Role.crm_manager,
    Role.postsales_exec,
    Role.finance,
    Role.finance_approver,
    Role.auditor,
)
Viewer = Annotated[User, Depends(require_role(*ROLES))]

UNIT_STATUS = {
    UnitStatus.available: "Available",
    UnitStatus.on_hold: "On hold",
    UnitStatus.booked: "Booked",
    UnitStatus.sold: "Agreement done",
    UnitStatus.withdrawn: "Withdrawn",
}
KYC = {
    "not_started": "Not started",
    "otp_verification": "Link sent",
    "documents_pending": "Documents pending",
    "under_review": "Under review",
    "clarification_required": "Clarification needed",
    "approved": "Approved",
}
COLUMNS = [
    ("project", "Project"),
    ("tower", "Tower"),
    ("floor", "Floor"),
    ("unit", "Unit"),
    ("type", "Type"),
    ("carpet_sqft", "Carpet (sq ft)"),
    ("status", "Status"),
    ("customer", "Customer"),
    ("mobile", "Mobile"),
    ("booking_code", "Booking"),
    ("booking_date", "Booking date"),
    ("channel_partner", "Channel partner"),
    ("sales_exec", "Sales executive"),
    ("agreed_price", "Agreement value"),
    ("total_payable", "Total payable"),
    ("demanded", "Demanded"),
    ("received", "Received"),
    ("dues", "Dues"),
    ("overdue", "Overdue"),
    ("balance", "Balance to collect"),
    ("agreement_no", "Agreement no."),
    ("agreement_date", "Agreement date"),
    ("agreement_status", "Agreement"),
    ("kyc", "KYC"),
    ("crm", "CRM"),
    ("loan", "Home loan"),
    ("possession", "Possession"),
]
MONEY = ("agreed_price", "total_payable", "demanded", "received", "dues", "overdue", "balance")


def type_label(t) -> str:
    v = t.value
    return v.replace("bhk", " BHK").upper() if "bhk" in v else v.capitalize()


async def build(db, project_id: int | None) -> dict:
    projects = list(
        await db.scalars(
            select(Project)
            .where(*([Project.id == project_id] if project_id else []))
            .order_by(Project.name)
        )
    )
    pids = [p.id for p in projects]
    units = list(await db.scalars(select(Unit).where(Unit.project_id.in_(pids)))) if pids else []
    buildings = (
        {b.id: b for b in await db.scalars(select(Building).where(Building.project_id.in_(pids)))}
        if pids
        else {}
    )
    floors = (
        {
            f.id: f
            for f in await db.scalars(select(Floor).where(Floor.building_id.in_(list(buildings))))
        }
        if buildings
        else {}
    )
    bookings = (
        {
            b.unit_id: b
            for b in await db.scalars(
                select(Booking).where(
                    Booking.project_id.in_(pids), Booking.status == BookingStatus.booked
                )
            )
        }
        if pids
        else {}
    )
    cases = (
        {
            c.booking_id: c
            for c in await db.scalars(
                select(PostSalesCase).where(
                    PostSalesCase.booking_id.in_([b.id for b in bookings.values()])
                )
            )
        }
        if bookings
        else {}
    )
    case_ids = [c.id for c in cases.values()]
    loans = {}
    if case_ids:
        for ln in await db.scalars(
            select(Loan).where(Loan.case_id.in_(case_ids)).order_by(Loan.id)
        ):
            loans[ln.case_id] = ln
    pfiles = (
        {
            f.case_id: f
            for f in await db.scalars(
                select(PossessionFile).where(PossessionFile.case_id.in_(case_ids))
            )
        }
        if case_ids
        else {}
    )
    money = {}
    for pid in pids:
        _, data = await centralize.rows(db, pid, None)
        money.update({r["case_id"]: r for r in data})
    pname = {p.id: p.name for p in projects}

    def sort_key(u: Unit):
        b = buildings.get(u.building_id)
        f = floors.get(u.floor_id)
        return (pname[u.project_id], b.name if b else "", f.number if f else -1, u.unit_no)

    rows = []
    for u in sorted(units, key=sort_key):
        b = bookings.get(u.id)
        c = cases.get(b.id) if b else None
        m = money.get(c.id) if c else None
        ln = loans.get(c.id) if c else None
        pf = pfiles.get(c.id) if c else None
        f = floors.get(u.floor_id)
        demanded = m["demanded"] if m else 0
        received = m["paid"] if m else 0
        payable = m["total_payable"] if m and m["total_payable"] is not None else None
        rows.append(
            {
                "project_id": u.project_id,
                "project": pname[u.project_id],
                "tower": buildings[u.building_id].name if u.building_id in buildings else "",
                "floor": ("Ground" if f.number == 0 else f.number) if f else "",
                "unit": u.unit_no,
                "type": type_label(u.unit_type),
                "carpet_sqft": float(u.carpet_sqft) if u.carpet_sqft else None,
                "status": UNIT_STATUS.get(u.status, u.status.value),
                "unit_status": u.status.value,
                "customer": (b.customer_name or b.lead.name) if b else None,
                "mobile": (b.customer_mobile or b.lead.mobile) if b else None,
                "booking_code": f"BKG-{b.id:05d}" if b else None,
                "booking_date": b.booking_date if b else None,
                "channel_partner": b.channel_partner if b else None,
                "sales_exec": b.sales_exec.full_name if b and b.sales_exec else None,
                "agreed_price": b.agreed_price if b else None,
                "total_payable": payable,
                "demanded": demanded if b else None,
                "received": received if b else None,
                "dues": m["dues"] if m else (0 if b else None),
                "overdue": m["overdue"] if m else (0 if b else None),
                "balance": max(0, payable - received) if payable is not None else None,
                "agreement_no": m["agreement_no"] if m else None,
                "agreement_date": m["agreement_date"] if m else None,
                "agreement_status": (
                    m["agreement_status"].capitalize() if m else ("Not started" if b else None)
                ),
                "kyc": KYC.get(c.onboarding_status.value) if c else None,
                "crm": c.owner.full_name if c and c.owner else None,
                "loan": (ln.lender + (" (closed)" if ln.closed_at else ""))
                if ln
                else ("No" if b else None),
                "possession": (
                    "Handed over"
                    if pf and pf.handover_completed_at
                    else "In progress"
                    if pf
                    else "Not started"
                )
                if b
                else None,
                "case_id": c.id if c else None,
                "has_ledger": bool(m and m["has_ledger"]),
            }
        )
    summary = []
    for p in projects:
        mine = [r for r in rows if r["project_id"] == p.id]
        sold = [r for r in mine if r["customer"]]

        def tot(k, rs=sold):
            return sum(r[k] or 0 for r in rs)

        summary.append(
            {
                "project_id": p.id,
                "project": p.name,
                "flats": len(mine),
                "available": sum(1 for r in mine if r["unit_status"] == "available"),
                "on_hold": sum(1 for r in mine if r["unit_status"] == "on_hold"),
                "booked": len(sold),
                "agreement_done": sum(1 for r in mine if r["unit_status"] == "sold"),
                "sales_value": tot("agreed_price"),
                "total_payable": tot("total_payable"),
                "demanded": tot("demanded"),
                "received": tot("received"),
                "dues": tot("dues"),
                "overdue": tot("overdue"),
                "balance": tot("balance"),
            }
        )
    return {"as_of": mis.today(), "projects": summary, "rows": rows, "columns": COLUMNS}


@router.get("")
async def flat_report(_: Viewer, db: DbSession, project_id: int | None = None) -> dict:
    return await build(db, project_id)


def _val(v):
    return v.strftime("%d %b %Y") if isinstance(v, date) else ("" if v is None else v)


@router.get("/export")
async def export(
    request: Request,
    user: Viewer,
    db: DbSession,
    project_id: int | None = None,
    format: str = "xlsx",
) -> Response:
    data = await build(db, project_id)
    log_audit(
        db,
        action="report.flat_export",
        entity_type="report",
        entity_id=project_id,
        actor=user,
        details={"format": format, "rows": len(data["rows"])},
        request=request,
    )
    await db.commit()
    stamp = data["as_of"].strftime("%Y-%m-%d")
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([h for _, h in COLUMNS])
        for r in data["rows"]:
            w.writerow([_val(r[k]) for k, _ in COLUMNS])
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="Flat-wise report {stamp}.csv"'},
        )
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4D36")
    inr = "[$₹-4009] #,##,##0"

    def header(ws, names):
        ws.append(names)
        for cell in ws[1]:
            cell.font, cell.fill = head_font, head_fill
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.freeze_panes = "A2"

    s = wb.active
    s.title = "Summary"
    cols = [
        ("project", "Project"),
        ("flats", "Flats"),
        ("available", "Available"),
        ("on_hold", "On hold"),
        ("booked", "Booked"),
        ("agreement_done", "Agreement done"),
        ("sales_value", "Sales value"),
        ("total_payable", "Total payable"),
        ("demanded", "Demanded"),
        ("received", "Received"),
        ("dues", "Dues"),
        ("overdue", "Overdue"),
        ("balance", "Balance to collect"),
    ]
    header(s, [h for _, h in cols])
    for p in data["projects"]:
        s.append([p[k] for k, _ in cols])
    if len(data["projects"]) > 1:
        s.append(["Total", *[sum(p[k] for p in data["projects"]) for k, _ in cols[1:]]])
        for cell in s[s.max_row]:
            cell.font = Font(bold=True)
    for row in s.iter_rows(min_row=2, min_col=7, max_col=len(cols)):
        for cell in row:
            cell.number_format = inr
    for i, (_, h) in enumerate(cols, 1):
        s.column_dimensions[get_column_letter(i)].width = max(12, len(h) + 2)
    s.column_dimensions["A"].width = 28
    s.append([])
    s.append(
        [
            f"As of {data['as_of'].strftime('%d %b %Y')}. Money from confirmed receipts, as in Centralize."
        ]
    )

    used = {"Summary"}
    for p in data["projects"]:
        title = (
            "".join(ch for ch in p["project"] if ch not in "[]:*?/\\")[:31]
            or f"Project {p['project_id']}"
        )
        n = 2
        while title in used:
            title = f"{title[:28]} {n}"
            n += 1
        used.add(title)
        ws = wb.create_sheet(title)
        cols_p = [c for c in COLUMNS if c[0] != "project"]
        header(ws, [h for _, h in cols_p])
        for r in (x for x in data["rows"] if x["project_id"] == p["project_id"]):
            ws.append([r[k] if not isinstance(r[k], date) else r[k] for k, _ in cols_p])
        for i, (k, h) in enumerate(cols_p, 1):
            letter = get_column_letter(i)
            ws.column_dimensions[letter].width = 16 if k in MONEY else max(10, min(28, len(h) + 4))
            for cell in ws[letter][1:]:
                if k in MONEY:
                    cell.number_format = inr
                elif isinstance(cell.value, date):
                    cell.number_format = "dd mmm yyyy"
        ws.auto_filter.ref = ws.dimensions
    out = io.BytesIO()
    wb.save(out)
    return Response(
        out.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Flat-wise report {stamp}.xlsx"'},
    )
