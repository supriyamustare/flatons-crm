"""Explain a demand's interest on delayed payment, stage by stage. Read-only.

    poetry run python -m app.services.interest_check DMD-00058
    poetry run python -m app.services.interest_check --all      (every sent demand, checked)

--all works out each sent demand's interest a second way, straight from the formula: for everything
unpaid on its letter (its slabs and earlier dues), (agreement value unpaid x 10.85% + GST unpaid
x 18%) / 365 x days since the demand date (once the letter's due date has passed), plus 18% GST on
that. Where a customer paid part of a slab during the delay, the CRM counts each day on what was
unpaid that day, so the two differ and the reason is shown.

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
    b = await demand_interest.for_demand(db, case, ledger, d, as_of)  # this demand's slabs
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
        f"  total dues towards interest now (stages up to this demand): Rs {b['payable']:,.2f}",
        *(
            [
                f"  incl. Rs {b['carried']:,.2f} interest carried from earlier letters, and interest "
                "on it from this demand date"
            ]
            if b.get("carried")
            else []
        ),
        "  (* = stages this demand covers)",
    ]
    return out


async def audit(db, as_of: date) -> list[dict]:
    """Every sent demand: the CRM's interest and the straight formula's, side by side."""
    from app.models.demand import DemandStatus
    from app.models.payment import FundSource, Receipt, ReceiptStatus

    out = []
    demands = await db.scalars(
        select(Demand).where(Demand.status == DemandStatus.issued).order_by(Demand.id)
    )
    for d in demands:
        case = await db.get(PostSalesCase, d.case_id)
        ledger = await db.scalar(select(Ledger).where(Ledger.case_id == d.case_id))
        if case is None or ledger is None:
            continue
        b = await demand_interest.for_demand(db, case, ledger, d, as_of)
        crm = b["payable"]
        on_letter = demand_interest.letter_stages(ledger, d, as_of)  # its slabs + earlier dues
        since = (
            await demand_interest._counts_from(db, case, d, on_letter, as_of)
            if d.issued_at is not None and d.due_date
            else None
        )
        receipts = list(await db.scalars(select(Receipt).where(Receipt.case_id == case.id)))
        pays = demand_interest.stage_payments(receipts, as_of)
        agreed = date.fromisoformat(b["agreement_on"]) if b["agreement_on"] else None
        av_unpaid = gst_unpaid = 0
        formula = 0.0
        reasons = set()
        days_shown = set()
        for i in ledger.schedule:
            if i.seq not in on_letter or not (d.due_date or i.due_date) or agreed is None:
                continue
            paid_av, paid_gst = demand_interest.paid_split(i.amount, i.gst, pays.get(i.seq, []))
            av, gst = i.amount - paid_av, i.gst - paid_gst
            # once past the letter's due date: from the demand date, or -- after a part payment on
            # anything on the letter -- from the day after it, for the whole letter
            due = d.due_date or max(i.due_date, agreed)
            start = since or demand_interest.demand_date(d) or due
            if since and since != demand_interest.demand_date(d) and (av or gst):
                reasons.add("part paid: the rest counts from the day after the payment")
            days = max(0, (as_of - start).days) if as_of > due else 0
            if av or gst:
                days_shown.add(days)
            av_unpaid, gst_unpaid = av_unpaid + av, gst_unpaid + gst
            formula += demand_interest.simple(av, b["own_rate"], days) + demand_interest.simple(
                gst, b["gst_rate"], days
            )
        formula = round(round(formula, 2) * (1 + b["gst_on_interest_rate"] / 100), 2)
        # interest carried from earlier letters, plus interest on it once past the due date
        carried = await demand_interest.carried_before(db, case, ledger, d, on_letter)
        if carried["gross"] > 0:
            cdays = (as_of - demand_interest.demand_date(d)).days if as_of > d.due_date else 0
            on_it = demand_interest.simple(carried["gross"], b["own_rate"], max(cdays, 0))
            formula = round(
                formula + carried["gross"] + on_it * (1 + b["gst_on_interest_rate"] / 100), 2
            )
            reasons.add(f"incl. Rs {carried['gross']:,.2f} carried from earlier letters")
        interest_paid = sum(
            r.amount
            for r in receipts
            if r.source == FundSource.interest and r.status == ReceiptStatus.confirmed
        )
        if interest_paid:
            reasons.add(f"interest paid Rs {interest_paid:,}")
        if any(r.get("waived_pct") for r in b["rows"]):
            reasons.add("interest waived")
        diff = round(crm - formula, 2)
        result = "MATCH" if abs(diff) < 1 else ("EXPLAINED" if reasons else "CHECK")
        bk = case.booking
        out.append(
            {
                "demand": svc.code(d),
                "customer": bk.customer_name or bk.lead.name,
                "slabs": d.stage_name,
                "due": d.due_date,
                "days": ",".join(str(x) for x in sorted(days_shown)) or "0",
                "av_unpaid": av_unpaid,
                "gst_unpaid": gst_unpaid,
                "formula": formula,
                "crm": round(crm, 2),
                "on_letter": d.interest_due,
                "result": result,
                "why": "; ".join(sorted(reasons)),
            }
        )
    return out


def audit_lines(rows: list[dict], as_of: date) -> list[str]:
    head = (
        f"{'demand':14} {'customer':18} {'due':10} {'days':>5} {'AV unpaid':>11} {'GST unpaid':>10}"
        f" {'formula':>10} {'CRM':>10} {'on letter':>9}  result"
    )
    lines = [f"Interest on every sent demand as of {as_of} (incl. 18% GST on the interest)", head]
    for r in rows:
        lines.append(
            f"{r['demand'][:14]:14} {r['customer'][:18]:18} {str(r['due']):10} {r['days']:>5}"
            f" {r['av_unpaid']:>11,} {r['gst_unpaid']:>10,} {r['formula']:>10,.2f} {r['crm']:>10,.2f}"
            f" {r['on_letter']:>9,}  {r['result']}" + (f"  ({r['why']})" if r["why"] else "")
        )
    n = {k: sum(1 for r in rows if r["result"] == k) for k in ("MATCH", "EXPLAINED", "CHECK")}
    lines.append(
        f"{len(rows)} demand(s): {n['MATCH']} match the formula, {n['EXPLAINED']} differ for the "
        f"reason shown, {n['CHECK']} to check. 'on letter' = the interest printed when it was sent."
    )
    return lines


async def main(arg: str) -> None:
    from app.core.db import SessionLocal
    from app.services.demands import ist_today

    async with SessionLocal() as db:
        today = ist_today()
        if arg == "--all":
            lines = audit_lines(await audit(db, today), today)
        else:
            lines = await explain(db, demand_id(arg), today)
        for line in lines:
            print(line)


if __name__ == "__main__":  # pragma: no cover
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m app.services.interest_check DMD-00058  (or --all)")
    asyncio.run(main(sys.argv[1]))
