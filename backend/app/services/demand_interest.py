"""Interest on delayed payments, shown on the demand letter (the company's formula sheet):

    own contribution unpaid x (base rate + margin, 8.95% + 2% = 10.95% a year) / 365 x days late
    GST unpaid             x 18% a year                                         / 365 x days late

For each earlier stage that is past its due date and not fully paid. Only the customer's own share of a stage
attracts interest (the bank loan's share doesn't); GST is always the customer's own. The rates are set in the
project's cost sheet settings."""

from datetime import date
from types import SimpleNamespace

from sqlalchemy import select

from app.models.ledger import Ledger
from app.models.payment import FundSource, Receipt, ReceiptStatus
from app.models.postsales import PostSalesCase
from app.services import ledger as ledger_svc
from app.services import payments
from app.services.cost_sheet import merged


def rates(project) -> tuple[float, float, float]:
    """(base %, margin %, GST interest %) a year."""
    t = merged(project.cost_sheet, None)
    return (
        float(t.get("interest_base_pct", 8.95)),
        float(t.get("interest_margin_pct", 2.0)),
        float(t.get("gst_interest_pct", 18.0)),
    )


def simple(amount: int, pct: float, days: int) -> float:
    """amount x rate / 365 x days, to the paisa."""
    return round(amount * pct / 100 / 365 * days, 2) if amount > 0 and days > 0 else 0.0


async def own_shares(db, case: PostSalesCase) -> dict[int, int]:
    """Each stage's own-contribution share of the agreement cost (the OCR split: the own share is paid first,
    from the earliest stages)."""
    from app.api import ocr  # the OCR tab's own figures

    s = await ocr.state(db, case, SimpleNamespace(id=0, role=None))
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case.id))
    out, left = {}, int(s.get("own_required") or 0) if s.get("own_required") is not None else None
    for i in sorted(ledger.schedule, key=lambda x: x.seq) if ledger else []:
        if left is None:
            out[i.seq] = i.amount
        else:
            out[i.seq] = min(i.amount, left)
            left -= out[i.seq]
    return out


async def block(db, case: PostSalesCase, ledger: Ledger, before_seq: int, as_of: date) -> dict:
    """Interest on the earlier stages (before `before_seq`) that are overdue on `as_of`."""
    project = case.booking.project
    base, margin, gst_pct = rates(project)
    own_pct = round(base + margin, 4)
    own = await own_shares(db, case)
    receipts = list(
        await db.scalars(
            select(Receipt).where(
                Receipt.case_id == case.id,
                Receipt.status == ReceiptStatus.confirmed,
                Receipt.source.in_(payments.OWN),
            )
        )
    )
    own_paid: dict[int, int] = {}
    gst_paid: dict[int, int] = {}  # by GST payments, which clear GST first
    for r in receipts:
        for a in r.allocations:
            if a.stage_seq is not None:
                own_paid[a.stage_seq] = own_paid.get(a.stage_seq, 0) + a.amount
                if r.source == FundSource.gst:
                    gst_paid[a.stage_seq] = gst_paid.get(a.stage_seq, 0) + a.amount
    from app.models.adjustment import Adjustment, AdjustmentStatus, AdjustmentTarget
    from app.services.adjustments import interest_waivers

    waived = interest_waivers(
        list(
            await db.scalars(
                select(Adjustment).where(
                    Adjustment.case_id == case.id,
                    Adjustment.target == AdjustmentTarget.interest,
                    Adjustment.status == AdjustmentStatus.approved,
                )
            )
        )
    )
    rows = []
    for i in sorted(ledger.schedule, key=lambda x: x.seq):
        if (
            i.seq >= before_seq
            or not ledger_svc.is_due(i, as_of)
            or not i.due_date
            or i.due_date >= as_of
        ):
            continue
        days = (as_of - i.due_date).days
        share = own.get(i.seq, i.amount)
        p, g = payments.split(share, i.gst, own_paid.get(i.seq, 0), gst_paid.get(i.seq, 0))
        own_unpaid = share - p  # own payments clear the consideration first, then GST
        gst_unpaid = i.gst - g  # (GST payments: GST first)
        if own_unpaid <= 0 and gst_unpaid <= 0:
            continue
        keep = 1 - waived.get(i.seq, 0.0) / 100  # an approved waiver takes a share off this stage
        if keep <= 0:
            continue
        rows.append(
            {
                "stage": i.name,
                "due_date": i.due_date.isoformat(),
                "days": days,
                "own_unpaid": own_unpaid,
                "own_interest": round(simple(own_unpaid, own_pct, days) * keep, 2),
                "gst_unpaid": gst_unpaid,
                "gst_interest": round(simple(gst_unpaid, gst_pct, days) * keep, 2),
                "waived_pct": round((1 - keep) * 100, 2),
            }
        )
    total = round(sum(r["own_interest"] + r["gst_interest"] for r in rows), 2)
    return {
        "as_of": as_of.isoformat(),
        "own_rate": own_pct,
        "base_rate": base,
        "margin": margin,
        "gst_rate": gst_pct,
        "rows": rows,
        "total": total,
    }


def note(b: dict) -> str:
    """The sentence for the demand email ("" when there's no interest)."""
    if not b or not b.get("total"):
        return ""
    from app.services.comms import money

    rupees = f"{money(int(b['total']))}.{int(round(b['total'] * 100)) % 100:02d}"
    return (
        f" Interest of Rs {rupees} is also payable on earlier dues paid late "
        f"(own contribution at {b['own_rate']:g}% a year, GST at {b['gst_rate']:g}% a year, per day of delay)."
    )
