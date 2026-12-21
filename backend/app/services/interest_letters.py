"""Update the demand letters of every customer with the interest on delayed payment till today.

One letter per customer: their latest sent demand. Its letter already carries every unpaid
earlier stage in (A) and all the interest in (C), so updating each of a customer's demands
would show the same interest several times. Each update is a new version of that letter
(source "interest"); the version the customer first received stays. Optionally each updated
letter is emailed (event demand_interest_update).

On the server, to update them all (add --email to also email each customer):

    poetry run python -m app.services.interest_letters
"""

import asyncio
import sys
from datetime import date

from sqlalchemy import select

from app.models.demand import Demand, DemandStatus
from app.models.ledger import Ledger
from app.models.postsales import PostSalesCase
from app.services import demand_interest
from app.services import demands as dsvc


async def candidates(db, as_of: date) -> list[dict]:
    """Customers with interest due today, each with their latest sent demand."""
    latest: dict[int, Demand] = {}
    for d in await db.scalars(select(Demand).where(Demand.status == DemandStatus.issued)):
        cur = latest.get(d.case_id)
        if cur is None or (d.stage_seq, d.id) > (cur.stage_seq, cur.id):
            latest[d.case_id] = d
    out = []
    for case_id, d in latest.items():
        case = await db.get(PostSalesCase, case_id)
        ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case_id))
        if case is None or ledger is None:
            continue
        b = await demand_interest.block(db, case, ledger, d.stage_seq, as_of)
        interest = demand_interest.rupees(demand_interest.for_stages(b, max(dsvc.stages_of(d))))
        if interest <= 0:
            continue
        bk = case.booking
        out.append(
            {
                "case_id": case_id,
                "customer": bk.customer_name or bk.lead.name,
                "project": bk.project.name,
                "unit": bk.unit.unit_no if bk.unit else None,
                "demand_id": d.id,
                "demand_no": dsvc.code(d),
                "stage": d.stage_name,
                "interest": interest,
            }
        )
    out.sort(key=lambda r: (r["project"], r["unit"] or "", r["customer"]))
    return out


async def update(
    db, as_of: date, by: int | None, demand_ids: list[int] | None = None, email: bool = False
) -> dict:
    """Make the updated letters (and email them if asked). Commits as it goes; one failure
    doesn't stop the rest."""
    from app.api import demand_doc

    done = {"updated": 0, "emailed": 0, "not_emailed": [], "failed": []}
    for r in await candidates(db, as_of):
        if demand_ids is not None and r["demand_id"] not in demand_ids:
            continue
        label = f"{r['demand_no']} {r['customer']}"
        try:
            case = await db.get(PostSalesCase, r["case_id"])
            d = await db.get(Demand, r["demand_id"])
            doc = await demand_doc.generate(db, case, d, by, as_of, d.due_date, "interest")
            if doc is None:
                done["failed"].append(f"{label}: no letter format for {r['project']}")
                continue
            done["updated"] += 1
            if email:
                if not doc.pdf_path:
                    done["not_emailed"].append(
                        f"{label}: PDF not made ({doc.pdf_error or 'editor'})"
                    )
                elif await demand_doc.email_interest_letter(db, case, d, doc, by) is None:
                    done["not_emailed"].append(f"{label}: no email address or already sent")
                else:
                    done["emailed"] += 1
            await db.commit()
        except Exception as e:  # noqa: BLE001 - report it and carry on with the next customer
            await db.rollback()
            done["failed"].append(f"{label}: {e}")
    return done


def summary(done: dict, email: bool) -> str:
    s = f"{done['updated']} letter(s) updated with today's interest"
    if email:
        s += f", {done['emailed']} emailed"
    if done["not_emailed"]:
        s += f"; not emailed: {'; '.join(done['not_emailed'][:5])}"
    if done["failed"]:
        s += f"; failed: {'; '.join(done['failed'][:5])}"
    return s


async def main(email: bool) -> None:
    from app.core.db import SessionLocal
    from app.services.demands import ist_today

    async with SessionLocal() as db:
        today = ist_today()
        rows = await candidates(db, today)
        print(f"{len(rows)} customer(s) with interest due on {today}:")
        for r in rows:
            where = f"{r['project']} {r['unit'] or ''}"
            print(f"  {r['demand_no']}  {r['customer']}  {where}  Rs {r['interest']:,}")
        print(summary(await update(db, today, None, None, email), email))


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(main("--email" in sys.argv[1:]))
