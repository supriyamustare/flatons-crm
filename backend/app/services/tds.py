"""TDS under section 194-IA: what the buyer should have deducted on what's been paid, and what's been credited.

Rate 1% of the consideration (the agreement value; GST shown separately is left out), when the agreement value is
Rs 50 lakh or more. Expected TDS = 1% of the stage principal paid so far (payments of all kinds, TDS credits
included, since the 1% is part of the gross amount). Compared with the TDS credits recorded (waiting for
confirmation) and confirmed (Form 16B checked)."""

from collections import defaultdict
from datetime import date

from app.models.ledger import Ledger
from app.models.payment import LIVE, FundSource, Receipt, ReceiptStatus
from app.services import ledger as ledger_svc
from app.services import payments

RATE = 1.0  # percent
THRESHOLD = 5_000_000  # Rs 50 lakh
TOLERANCE = 100  # rupees of rounding before a shortfall is flagged


def financial_year(d: date) -> str:
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y}-{str(y + 1)[2:]}"


def principal_paid(ledger: Ledger, receipts: list[Receipt]) -> int:
    """Stage principal covered by live receipts (GST payments clear GST first, everything else principal first)."""
    paid: dict[int, int] = defaultdict(int)
    gst_paid: dict[int, int] = defaultdict(int)
    for r in receipts:
        if r.status not in LIVE:
            continue
        for a in r.allocations:
            if a.stage_seq is not None:
                paid[a.stage_seq] += a.amount
                if r.source == FundSource.gst:
                    gst_paid[a.stage_seq] += a.amount
    return sum(
        payments.split(i.amount, i.gst, paid[i.seq], gst_paid[i.seq])[0] for i in ledger.schedule
    )


def position(ledger: Ledger, receipts: list[Receipt], certified: set[int] | None = None) -> dict:
    agreement = ledger_svc.totals(ledger).agreement_value
    applicable = agreement >= THRESHOLD
    base = principal_paid(ledger, receipts)
    expected = ledger_svc.rupees(base * RATE / 100) if applicable else 0
    tds = [r for r in receipts if r.source == FundSource.tds and r.status in LIVE]
    verified = sum(r.amount for r in tds if r.status == ReceiptStatus.confirmed)
    awaiting = sum(r.amount for r in tds if r.status == ReceiptStatus.recorded)
    short = max(0, expected - verified - awaiting)
    return {
        "applicable": applicable,
        "rate": RATE,
        "threshold": THRESHOLD,
        "agreement_value": agreement,
        "principal_paid": base,
        "expected": expected,
        "verified": verified,
        "awaiting": awaiting,
        "shortfall": short if short > TOLERANCE else 0,
        "certificates_missing": sum(
            1 for r in tds if certified is not None and r.id not in certified
        ),
    }
