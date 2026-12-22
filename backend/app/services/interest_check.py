"""Explain a demand's interest on delayed payment, stage by stage. Read-only.

    poetry run python -m app.services.interest_check DMD-00058

Prints the agreement registration date, each stage's due date, payments, days late, the three parts of
the formulae sheet (interest on agreement value, on GST, GST on interest) and, where a stage has none, why."""

import asyncio
import sys
from datetime import date

from sqlalchemy import select

from app.models.demand import Demand
from app.models.ledger import Ledger
from app.models.postsales import PostSalesCase
from app.services import demand_interest
from app.services import demands as svc


def demand_id(text: str) -> int:
    digits = "".join(c for c in text if c.isdigit())
    if not digits:
        raise SystemExit(f"Not a demand number: {text!r} (expected e.g. DMD-00058)")
    return int(digits)


async def explain(db, did: int, as_of: date) -> list[str]:
    d = await db.get(Demand, did)
    if d is None:
        return [f"DMD-{did:05d} not found"]
    case = await db.get(PostSalesCase, d.case_id)
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case.id))
    stages = svc.stages_of(d)
    top = max(stages)
    b = await demand_interest.block(
        db, case, ledger, top, as_of, set(stages)
    )  # this demand's slabs
    out = [
        f"{svc.code(d)}  {d.stage_name}  status {d.status.value}  case {case.id}  "
        f"customer {case.booking.customer_name or case.booking.lead.name}",
        f"  demanded {d.demanded_on}  letter due {d.due_date}  issued {d.issued_at:%d %b %Y}"
        if d.issued_at
        else "  not issued yet",
        f"  interest on the letter when issued: Rs {d.interest_due:,}",
        f"  agreement registered on: {b['agreement_on'] or 'NOT REGISTERED (no interest until it is)'}",
        f"  rates: agreement value {b['own_rate']}% a year, GST {b['gst_rate']}%, "
        f"GST on interest {b['gst_on_interest_rate']}%  (as of {as_of})",
        "",
        "  stage                      due date     unpaid (AV + GST)      days   int. on AV  int. on GST"
        "  GST on int.   note",
    ]
    rows = {r["seq"]: r for r in b["rows"]}
    why = b.get("no_interest_why", {})
    for i in sorted(ledger.schedule, key=lambda x: x.seq):
        if i.seq > top:
            break
        mark = "*" if i.seq in stages else " "
        r = rows.get(i.seq)
        if r:
            out.append(
                f" {mark}{i.name[:26]:26} {str(i.due_date):12} {r['own_unpaid']:>12,} + {r['gst_unpaid']:>8,}"
                f" {r['days']:>6} {r['own_interest']:>12,.2f} {r['gst_interest']:>12,.2f}"
                f" {r['gst_on_interest']:>12,.2f}   from {r['interest_from']}"
                + ("  (paid late)" if r["paid_late"] else "")
            )
        else:
            out.append(
                f" {mark}{i.name[:26]:26} {str(i.due_date):12} {'':>23} {'':>6} {'':>12} {'':>12}"
                f" {'':>12}   no interest: {why.get(i.seq, '-')}"
            )
    out += [
        "",
        f"  interest accrued (AV + GST): Rs {b['accrued']:,.2f}   GST on it: Rs {b['gst_on_accrued']:,.2f}"
        f"   interest received: Rs {b['received_gross']:,.2f}",
        f"  total dues towards interest now (stages up to this demand): "
        f"Rs {demand_interest.for_stages(b, top, set(stages)):,.2f}",
        "  (* = stages this demand covers)",
    ]
    return out


async def main(arg: str) -> None:
    from app.core.db import SessionLocal
    from app.services.demands import ist_today

    async with SessionLocal() as db:
        for line in await explain(db, demand_id(arg), ist_today()):
            print(line)


if __name__ == "__main__":  # pragma: no cover
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m app.services.interest_check DMD-00058")
    asyncio.run(main(sys.argv[1]))
