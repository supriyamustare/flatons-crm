"""Collections: every customer across the projects, with booking and agreement dates and slab-wise demands and payments.
Figures come from the same calculations as the Ledger tab and MIS (confirmed receipts only)."""

import csv
import io
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.core.deps import DbSession, require_role
from app.models.agreement import Agreement, AgreementStatus
from app.models.ledger import Ledger
from app.models.postsales import PostSalesCase
from app.models.user import Role, User
from app.services import demand_interest, mis
from app.services.audit import log_audit

router = APIRouter(prefix="/collections", tags=["collections"])
ROLES = (
    Role.admin,
    Role.management,
    Role.crm_manager,
    Role.postsales_exec,
    Role.finance,
    Role.finance_approver,
    Role.auditor,
)
Viewer = Annotated[User, Depends(require_role(*ROLES))]


def slab_key(name: str) -> str:
    return " ".join(name.split()).casefold()


async def rows(db, project_id: int | None, q: str | None) -> tuple[list[str], list[dict]]:
    data = await mis.money(db, mis.Filters(project_id=project_id))
    ids = [r["case_id"] for r in data]
    agreements = {}
    if ids:
        for a in await db.scalars(
            select(Agreement)
            .where(Agreement.case_id.in_(ids), Agreement.status != AgreementStatus.cancelled)
            .order_by(Agreement.id)
        ):
            agreements[a.case_id] = a
    slabs: list[str] = []  # every slab name, in schedule order, across the projects shown
    labels: dict[str, str] = {}  # matching key -> the name shown
    out = []
    needle = (q or "").strip().lower()
    for r in data:
        if (
            needle
            and needle
            not in f"{r['customer']} {r['case_code']} {r['unit']} {r['project']} {getattr(agreements.get(r['case_id']), 'registration_no', '') or ''}".lower()
        ):
            continue
        case = await db.get(PostSalesCase, r["case_id"])
        a = agreements.get(r["case_id"])
        stages = {}
        for s in r.get("stages", []):
            # one column per slab, however its name was typed ("1st Slab", "1st slab ", "1st  Slab")
            k = slab_key(s["name"])
            label = labels.setdefault(k, " ".join(s["name"].split()))
            if label not in slabs:
                slabs.append(label)
            v = stages.setdefault(
                label, {"amount": 0, "demanded": 0, "paid": 0, "due": 0, "due_date": None}
            )
            v["amount"] += s[
                "amount"
            ]  # a slab listed twice in one ledger is added up, not overwritten
            v["demanded"] += s["amount"] if s["due"] else 0
            v["paid"] += s["paid"]
            v["due"] += s["outstanding"] if s["due"] else 0
            if s["due_date"] and (v["due_date"] is None or s["due_date"] < v["due_date"]):
                v["due_date"] = s["due_date"]
        # interest on delayed payment till today (interest on AV + on GST + GST on interest, less paid)
        interest = 0
        if r["has_ledger"]:
            ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case.id))
            if ledger is not None:
                b = await demand_interest.block(db, case, ledger, None, mis.today())
                interest = demand_interest.rupees(b["payable"])
        demanded = sum(v["demanded"] for v in stages.values())
        paid = r.get("received", 0) if r["has_ledger"] else 0
        out.append(
            {
                "case_id": r["case_id"],
                "case_code": r["case_code"],
                "customer": r["customer"],
                "project": r["project"],
                "unit": r["unit"],
                "booking_date": case.booking.booking_date,
                "agreement_no": a.registration_no if a else None,
                "agreement_date": (a.registered_on or a.executed_on) if a else None,
                "agreement_status": (
                    "registered"
                    if a.registered_on
                    else "signed"
                    if a.executed_on
                    else "in progress"
                )
                if a
                else "not started",
                "total_payable": r.get("payable"),
                "has_ledger": r["has_ledger"],
                "stages": stages,
                "demanded": demanded,
                "paid": paid,
                "dues": sum(v["due"] for v in stages.values()),
                "overdue": r.get("overdue", 0),
                "interest": interest,
            }
        )
    return slabs, out


@router.get("")
async def collections(
    _: Viewer, db: DbSession, project_id: int | None = None, q: str | None = None
) -> dict:
    slabs, data = await rows(db, project_id, q)
    totals = {
        k: sum(r[k] for r in data) for k in ("demanded", "paid", "dues", "overdue", "interest")
    }
    return {"as_of": mis.today(), "slabs": slabs, "rows": data, "totals": totals}


@router.get("/export")
async def export(
    request: Request,
    user: Viewer,
    db: DbSession,
    project_id: int | None = None,
    q: str | None = None,
    year: str | None = None,  # agreement year (e.g. 2026), or "none" for no agreement date yet
) -> StreamingResponse:
    slabs, data = await rows(db, project_id, q)
    if year == "none":
        data = [r for r in data if not r["agreement_date"]]
    elif year and year.isdigit():
        data = [r for r in data if r["agreement_date"] and str(r["agreement_date"])[:4] == year]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "Case",
            "Customer",
            "Project",
            "Unit",
            "Booking date",
            "Agreement no.",
            "Agreement date",
            "Agreement year",
            "Agreement status",
            *[f"{s} {k}" for s in slabs for k in ("demanded", "paid")],
            "Total demanded",
            "Total paid",
            "Dues",
            "Overdue",
            "Interest",
        ]
    )
    for r in data:
        cells = []
        for s in slabs:
            v = r["stages"].get(s)
            cells += [v["demanded"] if v else "", v["paid"] if v else ""]
        w.writerow(
            [
                r["case_code"],
                r["customer"],
                r["project"],
                r["unit"],
                r["booking_date"] or "",
                r["agreement_no"] or "",
                r["agreement_date"] or "",
                str(r["agreement_date"])[:4] if r["agreement_date"] else "",
                r["agreement_status"],
                *cells,
                r["demanded"],
                r["paid"],
                r["dues"],
                r["overdue"],
                r["interest"],
            ]
        )
    log_audit(
        db,
        action="collections.export",
        entity_type="report",
        entity_id=None,
        actor=user,
        details={"rows": len(data), "project_id": project_id},
        request=request,
    )
    await db.commit()
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="collections-{mis.today().isoformat()}.csv"'
        },
    )


LETTER_ROLES = (
    Role.admin,
    Role.crm_manager,
    Role.postsales_exec,
    Role.finance,
    Role.finance_approver,
)
LetterStaff = Annotated[User, Depends(require_role(*LETTER_ROLES))]


class InterestLettersIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    demand_ids: list[int] | None = None  # None: every customer listed
    email: bool = False


@router.get("/interest-letters")
async def interest_letters_preview(_: LetterStaff, db: DbSession) -> dict:
    """Customers with interest on delayed payment due today, each with their latest sent demand (the
    letter that would be updated)."""
    from app.services import interest_letters

    today = mis.today()
    rows = await interest_letters.candidates(db, today)
    return {"as_of": today, "rows": rows, "total": sum(r["interest"] for r in rows)}


@router.post("/interest-letters")
async def interest_letters_run(
    body: InterestLettersIn, request: Request, user: LetterStaff, db: DbSession
) -> dict:
    """Update those letters with today's interest (and email them if asked), in the background."""
    from app.services import interest_letters
    from app.tasks import postsales as tasks

    rows = await interest_letters.candidates(db, mis.today())
    ids = [r["demand_id"] for r in rows]
    if body.demand_ids is not None:
        ids = [i for i in ids if i in set(body.demand_ids)]
    if not ids:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "No customer has interest due today"
        )
    log_audit(
        db,
        action="demand_doc.interest_letters",
        entity_type="collections",
        entity_id=0,
        actor=user,
        details={"demands": len(ids), "email": body.email},
        request=request,
    )
    await db.commit()
    tasks.interest_letters.delay(user.id, ids, body.email)
    what = "updated and emailed" if body.email else "updated"
    return {
        "queued": len(ids),
        "message": f"{len(ids)} letter(s) being {what} in the background. "
        "You'll get a notification when it's done.",
    }
