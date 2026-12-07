"""What an adjustment does to the ledger. `plan` checks it and works out the GST; `apply` makes the change."""

from dataclasses import dataclass
from decimal import Decimal

from app.models.adjustment import Adjustment, AdjustmentKind, AdjustmentTarget
from app.models.ledger import AGREEMENT_HEADS, ChargeHead, Ledger, LedgerCharge
from app.models.payment import Receipt
from app.services import ledger as ledger_svc
from app.services import payments

# A debit note on a stage adds to one of these agreement-value heads
DEBIT_STAGE_HEADS = tuple(h for h in AGREEMENT_HEADS if h != ChargeHead.discount)


class AdjustmentError(ValueError):
    pass


@dataclass
class Plan:
    gst: int = 0  # GST moving with a stage adjustment
    stage_name: str | None = None


def _sign(a: Adjustment) -> int:
    return 1 if a.kind == AdjustmentKind.debit_note else -1


def _gst_total(ledger: Ledger) -> int:
    return sum(c.amount for c in ledger.charges if c.head == ChargeHead.gst)


def plan(ledger: Ledger, a: Adjustment, receipts: list[Receipt]) -> Plan:
    """Raises AdjustmentError when the adjustment can't be made on this ledger as it stands."""
    by_seq = {i.seq: i for i in ledger.schedule}
    if a.target == AdjustmentTarget.interest:
        if a.kind != AdjustmentKind.waiver:
            raise AdjustmentError("Only a waiver can be on interest")
        item = by_seq.get(a.stage_seq or -1)
        if item is None:
            raise AdjustmentError("Choose the stage whose interest is waived")
        if not a.waive_pct or not 0 < float(a.waive_pct) <= 100:
            raise AdjustmentError("The waiver must be between 1% and 100% of the interest")
        return Plan(stage_name=item.name)
    if a.amount <= 0:
        raise AdjustmentError("Enter the amount")
    if a.target == AdjustmentTarget.stage:
        if a.kind == AdjustmentKind.waiver:
            raise AdjustmentError(
                "To reduce a stage use a credit note; a waiver is for interest or a charge"
            )
        item = by_seq.get(a.stage_seq or -1)
        if item is None:
            raise AdjustmentError("Choose the payment stage")
        if a.kind == AdjustmentKind.debit_note and a.head not in DEBIT_STAGE_HEADS:
            raise AdjustmentError(
                "Say what the debit note is for (base price, floor rise, PLC, parking or amenities)"
            )
        t = ledger_svc.totals(ledger)
        new_agreement = t.agreement_value + _sign(a) * a.amount
        if new_agreement <= 0:
            raise AdjustmentError("The agreement value can't go to zero or below")
        new_gst = ledger_svc.rupees(Decimal(new_agreement) * Decimal(str(ledger.gst_pct)) / 100)
        gst = abs(new_gst - _gst_total(ledger))
        if a.kind != AdjustmentKind.debit_note:
            if a.amount > item.amount or gst > item.gst:
                raise AdjustmentError(
                    f"{item.name} is only Rs {item.amount:,} (+ GST Rs {item.gst:,}); a credit can't be more than that"
                )
            taken, _ = payments.reserved(receipts)
            left = item.amount + item.gst - a.amount - gst
            if taken.get(item.seq, 0) > left:
                raise AdjustmentError(
                    f"Receipts of Rs {taken[item.seq]:,} are matched to {item.name}; after this credit it would be "
                    f"Rs {left:,}. Move or refund the excess first"
                )
        return Plan(gst=gst, stage_name=item.name)
    # a statutory or other charge
    if a.head not in payments.PAYABLE_HEADS:
        raise AdjustmentError("Choose a statutory or other charge")
    if a.kind != AdjustmentKind.debit_note:
        have = sum(c.amount for c in ledger.charges if c.head == a.head)
        if a.amount > have:
            raise AdjustmentError(
                f"{label(a.head)} is only Rs {have:,}; a {kind_label(a.kind).lower()} can't be more than that"
            )
        _, taken = payments.reserved(receipts)
        if taken.get(a.head, 0) > have - a.amount:
            raise AdjustmentError(
                f"Receipts of Rs {taken[a.head]:,} are matched to {label(a.head).lower()}; it can't go below that"
            )
    return Plan()


def apply(ledger: Ledger, a: Adjustment, receipts: list[Receipt]) -> None:
    p = plan(ledger, a, receipts)
    a.gst, a.stage_name = p.gst, p.stage_name or a.stage_name
    if a.target == AdjustmentTarget.interest:
        return
    note = f"{a.number}: {a.reason}"[:120]
    order = max((c.sort_order for c in ledger.charges), default=0) + 1
    if a.target == AdjustmentTarget.stage:
        item = next(i for i in ledger.schedule if i.seq == a.stage_seq)
        s = _sign(a)
        item.amount += s * a.amount
        item.gst += s * p.gst
        head = ChargeHead.discount if s < 0 else a.head
        ledger.charges.append(
            LedgerCharge(head=head, label=note, amount=s * a.amount, sort_order=order)
        )
        if p.gst:
            gst_lines = sorted(
                (c for c in ledger.charges if c.head == ChargeHead.gst), key=lambda c: -c.amount
            )
            if gst_lines:
                gst_lines[0].amount += s * p.gst
                if gst_lines[0].amount == 0:
                    ledger.charges.remove(gst_lines[0])
            else:
                ledger.charges.append(
                    LedgerCharge(
                        head=ChargeHead.gst, label="GST", amount=p.gst, sort_order=order + 1
                    )
                )
        return
    if a.kind == AdjustmentKind.debit_note:
        ledger.charges.append(
            LedgerCharge(head=a.head, label=note, amount=a.amount, sort_order=order)
        )
        return
    left = a.amount  # lower that head's lines, newest first
    for c in sorted((c for c in ledger.charges if c.head == a.head), key=lambda c: -c.sort_order):
        take = min(left, c.amount)
        c.amount -= take
        left -= take
        if c.amount == 0:
            ledger.charges.remove(c)
        if left == 0:
            break


HEAD_LABELS = {
    ChargeHead.base_price: "Base price",
    ChargeHead.floor_rise: "Floor rise",
    ChargeHead.plc: "PLC",
    ChargeHead.parking: "Parking",
    ChargeHead.amenities: "Amenities",
    ChargeHead.stamp_duty: "Stamp duty",
    ChargeHead.registration: "Registration",
    ChargeHead.legal: "Legal charges",
    ChargeHead.furnishing: "Furnishing",
    ChargeHead.maintenance_deposit: "Maintenance deposit",
    ChargeHead.society_formation: "Society formation",
    ChargeHead.other: "Other charges",
}


def label(h: ChargeHead | None) -> str:
    return HEAD_LABELS.get(h, h.value.replace("_", " ").capitalize()) if h else ""


def kind_label(k: AdjustmentKind) -> str:
    return {"credit_note": "Credit note", "debit_note": "Debit note", "waiver": "Waiver"}[k.value]


def describe(a: Adjustment) -> str:
    if a.target == AdjustmentTarget.interest:
        return f"{float(a.waive_pct or 0):g}% of the interest on {a.stage_name}"
    if a.target == AdjustmentTarget.stage:
        what = f" ({label(a.head)})" if a.kind == AdjustmentKind.debit_note else ""
        return f"{a.stage_name}{what}"
    return label(a.head)


def interest_waivers(adjustments: list[Adjustment]) -> dict[int, float]:
    """Approved interest waivers by stage number: the percentage waived (the largest, if more than one)."""
    out: dict[int, float] = {}
    for a in adjustments:
        if a.target == AdjustmentTarget.interest and a.stage_seq is not None:
            out[a.stage_seq] = min(100.0, max(out.get(a.stage_seq, 0.0), float(a.waive_pct or 0)))
    return out
