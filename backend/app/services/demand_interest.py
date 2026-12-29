"""Interest on delayed payments (the company's formula sheet):

    consideration unpaid x (base rate + margin, 8.85% + 2% = 10.85% a year) / 365 x days late
    GST unpaid           x 18% a year                                         / 365 x days late

How it is worked out, stage by stage, for every stage past its due date:

* On the stage's full amount (its share of the agreement value) and its GST, whoever pays it: the customer's own
  funds, GST payments, TDS and bank-loan disbursements all count, on the date they were received.
* A payment covers consideration and GST in the stage's own ratio (proportionally), except a payment made as
  GST, which clears GST first.
* Interest runs day by day on what was unpaid: a part payment stops interest on the part paid from its date, and
  the rest keeps running (so interest already earned on the paid part stays).
* Interest stays payable after the stage itself is paid late, and shows on later demands, until it is paid with
  an Interest receipt or waived (an approved waiver takes its share off the stage's interest).
* GST on interest = 18% of (interest on agreement value + interest on GST), a flat 18% as in the manual working
  (e.g. 1 day: 736 + 12 = 748; GST on it 134.64; total 882.64). Total dues towards interest = interest on AV + interest on GST + GST on interest. An Interest receipt
  settles these totals, oldest stage first.

The rates are set in the project's cost sheet settings."""

from datetime import date
from types import SimpleNamespace

from sqlalchemy import select

from app.models.ledger import Ledger
from app.models.payment import FundSource, Receipt, ReceiptStatus
from app.models.postsales import PostSalesCase
from app.services import ledger as ledger_svc
from app.services.cost_sheet import merged


def rates(project) -> tuple[float, float, float]:
    """(base %, margin %, GST interest %) a year."""
    t = merged(project.cost_sheet, None)
    return (
        float(t.get("interest_base_pct", 8.85)),
        float(t.get("interest_margin_pct", 2.0)),
        float(t.get("gst_interest_pct", 18.0)),
    )


def tax_rate(project) -> float:
    """GST charged on the interest itself (%)."""
    return float(merged(project.cost_sheet, None).get("interest_gst_pct", 18.0))


def simple(amount: float, pct: float, days: int) -> float:
    """amount x rate / 365 x days (unrounded; rounded to the paisa per stage)."""
    return amount * pct / 100 / 365 * days if amount > 0 and days > 0 else 0.0


def apply(
    amount: int, gst: int, cons_unpaid: int, gst_unpaid: int, paid: int, is_gst: bool
) -> tuple[int, int]:
    """How one payment towards a stage splits: (consideration, GST). Proportional to the stage's own
    consideration : GST ratio; a GST payment clears GST first. Never more than what's unpaid of either part."""
    if is_gst:
        g = min(gst_unpaid, paid)
        c = min(cons_unpaid, paid - g)
        return c, g
    whole = amount + gst
    c = round(paid * amount / whole) if whole else paid
    g = paid - c
    if c > cons_unpaid:  # one part is already settled: the rest goes to the other
        g += c - cons_unpaid
        c = cons_unpaid
    if g > gst_unpaid:
        c = min(cons_unpaid, c + g - gst_unpaid)
        g = gst_unpaid
    return c, g


def stage_payments(
    receipts: list[Receipt], as_of: date | None = None
) -> dict[int, list[tuple[date, int, int, bool]]]:
    """Confirmed payments matched to each stage, in date order: [(date, receipt id, amount, is GST payment)]."""
    out: dict[int, list] = {}
    for r in receipts:
        if r.status != ReceiptStatus.confirmed or r.source == FundSource.interest:
            continue
        if as_of is not None and r.received_on > as_of:
            continue
        for a in r.allocations:
            if a.stage_seq is not None:
                out.setdefault(a.stage_seq, []).append(
                    (r.received_on, r.id, a.amount, r.source == FundSource.gst)
                )
    for v in out.values():
        v.sort()
    return out


def paid_split(amount: int, gst: int, pays: list[tuple[date, int, int, bool]]) -> tuple[int, int]:
    """(consideration paid, GST paid) on a stage after these payments, the proportional way."""
    cu, gu = amount, gst
    for _, _, amt, is_gst in pays:
        c, g = apply(amount, gst, cu, gu, amt, is_gst)
        cu, gu = cu - c, gu - g
    return amount - cu, gst - gu


def _from_demand_date(item, pays, as_of: date, cons_pct: float, gst_pct: float, demand_on: date):
    """A sent demand's slab (manager's working, 24 Dec 2026): what is still unpaid today, counted from
    the demand date -- or, if it was part paid on or after the demand date, from the day after the
    last such payment -- to today. Shown only once the due date has passed (the caller checks that).
    DMD-00047: dated 15-12, unpaid, 22-12 -> 7 days. DMD-00057: part paid 16-12 -> from 17-12,
    22-12 -> 5 days."""
    from datetime import timedelta

    cu, gu = item.amount, item.gst
    last_paid = None
    for when, _, amt, is_gst in pays:
        if when > as_of:
            break
        c, g = apply(item.amount, item.gst, cu, gu, amt, is_gst)
        cu, gu = cu - c, gu - g
        if when >= demand_on:
            last_paid = when
    if cu <= 0 and gu <= 0:
        return None  # paid in full
    since = max(demand_on, last_paid + timedelta(days=1)) if last_paid else demand_on
    days = (as_of - since).days
    if days <= 0:
        return None
    ci, gi = simple(cu, cons_pct, days), simple(gu, gst_pct, days)
    return {
        "stage": item.name,
        "seq": item.seq,
        "due_date": item.due_date.isoformat(),
        "interest_from": since.isoformat(),
        "days": days,
        "own_unpaid": cu,
        "gst_unpaid": gu,
        "own_interest": round(ci, 2),
        "gst_interest": round(gi, 2),
        "paid_late": False,
        "segments": [
            {
                "from": since.isoformat(),
                "to": as_of.isoformat(),
                "days": days,
                "cons_unpaid": cu,
                "gst_unpaid": gu,
                "cons_interest": round(ci, 2),
                "gst_interest": round(gi, 2),
            }
        ],
    }


def stage_interest(
    item,
    pays,
    as_of: date,
    cons_pct: float,
    gst_pct: float,
    start: date | None = None,
    count_from: date | None = None,
) -> dict | None:
    """Day-by-day interest on one stage from its due date (or `start`, the agreement date, if later) to
    `as_of` (or until it was fully paid). Payments before the start just reduce what is unpaid.
    With `count_from` (a sent demand's date): see _from_demand_date."""
    due = item.due_date
    if count_from is not None:
        return _from_demand_date(item, pays, as_of, cons_pct, gst_pct, count_from)
    cu, gu = item.amount, item.gst
    cons_i = gst_i = 0.0
    segments = []
    last = max(due, start) if start else due
    for when, _, amt, is_gst in pays:
        if when > as_of:
            break
        if when > last and (cu > 0 or gu > 0):  # interest on what was unpaid until now
            days = (when - last).days
            ci, gi = simple(cu, cons_pct, days), simple(gu, gst_pct, days)
            cons_i, gst_i = cons_i + ci, gst_i + gi
            segments.append(
                {
                    "from": last.isoformat(),
                    "to": when.isoformat(),
                    "days": days,
                    "cons_unpaid": cu,
                    "gst_unpaid": gu,
                    "cons_interest": round(ci, 2),
                    "gst_interest": round(gi, 2),
                }
            )
            last = when
        c, g = apply(item.amount, item.gst, cu, gu, amt, is_gst)
        cu, gu = cu - c, gu - g
    if as_of > last and (cu > 0 or gu > 0):
        days = (as_of - last).days
        ci, gi = simple(cu, cons_pct, days), simple(gu, gst_pct, days)
        cons_i, gst_i = cons_i + ci, gst_i + gi
        segments.append(
            {
                "from": last.isoformat(),
                "to": as_of.isoformat(),
                "days": days,
                "cons_unpaid": cu,
                "gst_unpaid": gu,
                "cons_interest": round(ci, 2),
                "gst_interest": round(gi, 2),
            }
        )
    if not segments:
        return None
    return {
        "stage": item.name,
        "seq": item.seq,
        "due_date": due.isoformat(),
        "interest_from": (max(due, start) if start else due).isoformat(),
        "days": sum(s["days"] for s in segments),
        "own_unpaid": cu,  # consideration still unpaid today ("own" kept for the letter's columns)
        "gst_unpaid": gu,
        "own_interest": round(cons_i, 2),
        "gst_interest": round(gst_i, 2),
        "paid_late": cu == 0 and gu == 0,
        "segments": segments,
    }


async def agreement_date(db, case: PostSalesCase) -> date | None:
    """The date interest can start from: the agreement's registration date (Post-sales > Agreement), the
    same date demand letters can first be sent. None until the agreement is registered."""
    from app.models.agreement import Agreement, AgreementStatus

    a = await db.scalar(
        select(Agreement)
        .where(Agreement.case_id == case.id, Agreement.status != AgreementStatus.cancelled)
        .order_by(Agreement.id.desc())
    )
    return a.registered_on if a is not None else None


async def block(
    db,
    case: PostSalesCase,
    ledger: Ledger,
    before_seq: int | None,
    as_of: date,
    only: set[int] | None = None,
    due_on: date | None = None,
    due_map: dict[int, date] | None = None,
    from_on: date | None = None,
    from_map: dict[int, date] | None = None,
) -> dict:
    """See _block. With `only`, the customer's interest receipts are applied oldest stage first across all
    their stages, and this block gets only what is left on its own stages. With `due_on` (the due date
    printed on the demand letter), the demand's own slabs count their days from that date: "within 1 days,
    i.e. by 15-12-2026", so 7 days late on 22-12-2026 (manager's working, 23 Dec 2026)."""
    if only is None:
        return await _block(db, case, ledger, before_seq, as_of, None)
    override = due_map or (dict.fromkeys(only, due_on) if due_on else None)
    counts = from_map or (dict.fromkeys(only, from_on) if from_on else None)
    full = await _block(db, case, ledger, None, as_of, None, None, override, counts)
    return await _block(
        db,
        case,
        ledger,
        before_seq,
        as_of,
        only,
        for_stages(full, max(only), only),
        override,
        counts,
    )


def letter_stages(ledger: Ledger, d, as_of: date) -> set[int]:
    """The stages on a demand's letter: its own slabs and every earlier stage that is due (the
    letter's (A) and (B) carry what is still unpaid on them)."""
    from app.services.demands import stages_of

    own = set(stages_of(d))
    top = max(own)
    return {
        i.seq
        for i in ledger.schedule
        if i.seq in own or (i.seq <= top and i.due_date and ledger_svc.is_due(i, as_of))
    }


async def for_demand(db, case: PostSalesCase, ledger: Ledger, d, as_of: date) -> dict:
    """Interest on a demand. Once sent: on everything still unpaid on its letter (its own slabs and
    earlier dues), counted from the date printed on it ("by 15-12-2026") to today -- the manager's
    working (DMD-00047: DMD-00046's Rs 2,65,346 + its own Rs 4,00,000, 7 days -> Rs 1,384). Payments
    before that date just reduce what is unpaid. Not yet sent: its own slabs, from their due dates."""
    from app.services.demands import stages_of

    own = set(stages_of(d))
    if d.issued_at is not None and d.due_date:
        on_letter = letter_stages(ledger, d, as_of)
        since = await _counts_from(db, case, d, on_letter, as_of)
        b = await block(db, case, ledger, max(own), as_of, on_letter, d.due_date, None, since)
        return await _add_carried(db, case, ledger, d, on_letter, as_of, b, since)
    return await block(db, case, ledger, max(own), as_of, own)


async def carried_before(db, case: PostSalesCase, ledger: Ledger, d, on_letter: set[int]) -> dict:
    """Interest built up under the previous sent letter (e.g. the one this replaced after a part
    payment) on the amounts this letter carries, up to the day before this letter's demand date --
    what that letter showed then (manager's working, DMD-00063 / Harsh: DMD-00058's Rs 24,75,000 from
    16-12 to 22-12 = 6 days = Rs 4,414.30). Counted like a letter's own interest: days = to - from;
    a part payment's day is not charged and what is left counts again from the day after it. The
    previous letter's own carried interest comes along. Gross, before Interest receipts."""
    from datetime import timedelta

    from app.models.demand import Demand
    from app.models.project import Project

    on = demand_date(d)
    none = {"own": 0.0, "gst": 0.0, "gst_on": 0.0, "gross": 0.0, "since": None}
    if on is None:
        return none
    earlier = [
        x
        for x in await db.scalars(
            select(Demand).where(
                Demand.case_id == case.id,
                Demand.id != getattr(d, "id", None),
                Demand.issued_at.is_not(None),
            )
        )
        if x.due_date and demand_date(x) is not None and demand_date(x) < on
    ]
    if not earlier:
        return none
    x = max(earlier, key=lambda x: (demand_date(x), x.id))  # the letter before this one
    x_on, end = demand_date(x), on - timedelta(days=1)
    if x.due_date > end:  # its due date hadn't passed: nothing built up on it
        return none
    project = await db.get(Project, case.booking.project_id)
    base, margin, gst_pct = rates(project)
    own_pct, tax = base + margin, tax_rate(project)
    receipts = list(
        await db.scalars(
            select(Receipt).where(
                Receipt.case_id == case.id,
                Receipt.source != FundSource.interest,
                Receipt.status == ReceiptStatus.confirmed,
            )
        )
    )
    pays = stage_payments(receipts, end)
    own_i = gst_i = 0.0
    for i in ledger.schedule:
        if i.seq not in on_letter or i.seq not in letter_stages(ledger, x, x_on):
            continue
        cu, gu = i.amount, i.gst
        frm = x_on
        for when, _, amt, is_gst in pays.get(i.seq, []):
            if when < x_on:  # paid before that letter: only reduces what is unpaid
                c, g = apply(i.amount, i.gst, cu, gu, amt, is_gst)
                cu, gu = cu - c, gu - g
                continue
            to = when - timedelta(days=1)  # the payment's day is not charged
            if to > frm:
                own_i += simple(cu, own_pct, (to - frm).days)
                gst_i += simple(gu, gst_pct, (to - frm).days)
            c, g = apply(i.amount, i.gst, cu, gu, amt, is_gst)
            cu, gu = cu - c, gu - g
            frm = max(frm, when + timedelta(days=1))  # what is left counts from the next day
        if end > frm:
            own_i += simple(cu, own_pct, (end - frm).days)
            gst_i += simple(gu, gst_pct, (end - frm).days)
    own_i, gst_i = round(own_i, 2), round(gst_i, 2)
    # the previous letter's own carried interest, and interest on it, come along
    prev = await carried_before(db, case, ledger, x, letter_stages(ledger, x, x_on))
    if prev["gross"] > 0:
        days = (end - x_on).days if end > x.due_date else 0
        extra = simple(prev["gross"], own_pct, days)
        own_i = round(own_i + prev["own"] + extra, 2)
        gst_i = round(gst_i + prev["gst"], 2)
    gst_on = round((own_i + gst_i) * tax / 100, 2)  # 18% of all the interest
    return {
        "own": own_i,
        "gst": gst_i,
        "gst_on": gst_on,
        "gross": round(own_i + gst_i + gst_on, 2),
        "since": prev["since"] or x_on,
    }


async def _add_carried(
    db, case, ledger, d, on_letter, as_of: date, b: dict, since: date | None = None
) -> dict:
    """Add to a sent letter's interest what was carried from earlier letters, and -- once its due
    date has passed -- interest on that carried amount at the agreement-value rate (interest on
    interest), from its demand date. Interest receipts are taken off once, from the total."""
    c = await carried_before(db, case, ledger, d, on_letter)
    if c["gross"] <= 0:
        return b
    on = since or demand_date(d)  # the letter's own count: demand date, or after a part payment
    days = (as_of - on).days if as_of > d.due_date else 0
    compound = round(simple(c["gross"], b["own_rate"], days), 2) if days > 0 else 0.0
    tax = b["gst_on_interest_rate"]
    row = {
        "stage": "Interest carried from earlier letters",
        "seq": 0,
        "carried": True,
        "carried_amount": c["gross"],
        "due_date": d.due_date.isoformat(),
        "interest_from": (c["since"] or on).isoformat(),
        "days": days,
        "own_unpaid": 0,
        "gst_unpaid": 0,
        "own_interest": round(c["own"] + compound, 2),  # incl. interest on the carried interest
        "gst_interest": c["gst"],
        "gst_on_interest": round(c["gst_on"] + compound * tax / 100, 2),
        "paid_late": False,
        "segments": [],
        "compound_interest": compound,
    }
    rows = [row, *b["rows"]]
    accrued = round(sum(r["own_interest"] + r["gst_interest"] for r in rows), 2)
    gst_on_accrued = round(sum(r["gst_on_interest"] for r in rows), 2)
    gross = round(accrued + gst_on_accrued, 2)
    payable = round(max(0.0, gross - b["received_gross"]), 2)
    if payable < 1:
        payable = 0.0
    share = payable / gross if gross else 0.0
    total = round(accrued * share, 2)
    return {
        **b,
        "rows": rows,
        "carried": c["gross"],
        "accrued": accrued,
        "gst_on_accrued": gst_on_accrued,
        "received": round(accrued - total, 2),
        "total": total,
        "gst_on_interest": round(payable - total, 2),
        "payable": payable,
    }


async def _counts_from(db, case: PostSalesCase, d, on_letter: set[int], as_of: date) -> date:
    """When a sent letter's own interest starts: its demand date, or -- if anything on it was part
    paid on or after that date -- the day after the last such payment, for the whole letter
    (manager's working: DMD-00063 part paid 23-12, so 1 day late on 25-12)."""
    from datetime import timedelta

    on = demand_date(d)
    receipts = await db.scalars(
        select(Receipt).where(
            Receipt.case_id == case.id,
            Receipt.source != FundSource.interest,
            Receipt.status == ReceiptStatus.confirmed,
        )
    )
    paid = [
        when
        for seq, ps in stage_payments(list(receipts), as_of).items()
        if seq in on_letter
        for when, *_ in ps
        if on <= when <= as_of
    ]
    return max(paid) + timedelta(days=1) if paid else on


def demand_date(d) -> date | None:
    """The demand date shown on a sent demand ("Demand date"): the day it was sent (IST)."""
    from datetime import timedelta, timezone

    if d.issued_at is None:
        return None
    return d.issued_at.astimezone(timezone(timedelta(hours=5, minutes=30))).date()


def payable(b: dict) -> float:
    """Total dues towards interest (incl. GST on it) in a demand's block, after interest paid."""
    return b["payable"]


async def for_case(db, case: PostSalesCase, ledger: Ledger, as_of: date) -> dict:
    """A customer's interest: that of their latest sent letter, which carries everything unpaid and
    the interest built up on earlier letters (adding the letters up would count it twice)."""
    from app.models.demand import Demand, DemandStatus

    sent = [
        d
        for d in await db.scalars(
            select(Demand).where(Demand.case_id == case.id, Demand.status == DemandStatus.issued)
        )
        if d.issued_at is not None and d.due_date
    ]
    latest = max(sent, key=lambda d: (demand_date(d), d.stage_seq, d.id)) if sent else None
    parts = [await for_demand(db, case, ledger, latest, as_of)] if latest is not None else []
    receipts = await db.scalars(
        select(Receipt).where(
            Receipt.case_id == case.id,
            Receipt.source == FundSource.interest,
            Receipt.status == ReceiptStatus.confirmed,
            Receipt.received_on <= as_of,
        )
    )
    accrued = round(sum(b["accrued"] for b in parts), 2)
    total = round(sum(b["total"] for b in parts), 2)
    return {
        "accrued": accrued,
        "received": round(accrued - total, 2),
        "received_gross": sum(r.amount for r in receipts),
        "total": total,
        "gst_on_interest": round(sum(b["gst_on_interest"] for b in parts), 2),
        "payable": round(sum(b["payable"] for b in parts), 2),
    }


async def _block(
    db,
    case: PostSalesCase,
    ledger: Ledger,
    before_seq: int | None,
    as_of: date,
    only: set[int] | None = None,
    payable_own: float | None = None,
    due_override: dict[int, date] | None = None,
    count_from: dict[int, date] | None = None,
) -> dict:
    """Interest on every stage that is past its due date on `as_of` (including ones since paid late), less
    waivers and Interest receipts. With `before_seq` (a demand's last stage), only stages up to it count:
    the same stages as the letter's (A) and (B); a later stage's interest belongs to its own demand.
    With `only` (a demand's own stages), interest is charged on those stages alone: a demand charges
    interest only on the slabs it demands, not on other instalments (manager's working, 22 Dec 2026)."""
    project = case.booking.project
    agreed_on = await agreement_date(db, case)
    base, margin, gst_pct = rates(project)
    cons_pct = round(base + margin, 4)
    tax = tax_rate(project)
    receipts = list(await db.scalars(select(Receipt).where(Receipt.case_id == case.id)))
    pays = stage_payments(receipts, as_of)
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
    # No interest before the agreement is registered; after that, every unpaid stage past its due date
    # carries interest from its due date or the registration date, whichever is later
    schedule = ledger.schedule if ledger and agreed_on and agreed_on < as_of else []
    why: dict[int, str] = {}  # stage seq -> why it carries no interest (shown on the demand)
    if ledger and not agreed_on:
        why = {
            i.seq: "Agreement not registered yet: interest starts from the registration date"
            for i in ledger.schedule
        }
    elif ledger and agreed_on >= as_of:
        why = {
            i.seq: f"Agreement registered on {agreed_on:%d %b %Y}: interest starts after that"
            for i in ledger.schedule
        }
    for i in sorted(schedule, key=lambda x: x.seq):
        fixed = (due_override or {}).get(i.seq)
        if fixed is not None:  # a demanded slab: due on its letter's printed due date
            i = SimpleNamespace(seq=i.seq, name=i.name, amount=i.amount, gst=i.gst, due_date=fixed)
        if only is not None and i.seq not in only:
            continue  # not a slab this demand asks for
        if before_seq is not None and i.seq > before_seq:
            continue  # after this demand's stages: not in its letter
        if not i.due_date or (fixed is None and not ledger_svc.is_due(i, as_of)):
            why[i.seq] = "Not demanded yet"
            continue
        if i.due_date >= as_of:
            why[i.seq] = f"Not past its due date yet (due {i.due_date:%d %b %Y})"
            continue
        # from the letter's due date as printed; otherwise not before the agreement registration
        start = None if fixed is not None else agreed_on
        since = (count_from or {}).get(i.seq) if fixed is not None else None
        row = stage_interest(i, pays.get(i.seq, []), as_of, cons_pct, gst_pct, start, since)
        if row is None:
            why[i.seq] = "Paid on time"
            continue
        keep = 1 - waived.get(i.seq, 0.0) / 100
        if keep <= 0:
            why[i.seq] = "Interest waived"
            continue
        row["own_interest"] = round(row["own_interest"] * keep, 2)
        row["gst_interest"] = round(row["gst_interest"] * keep, 2)
        row["waived_pct"] = round((1 - keep) * 100, 2)
        # GST on interest = 18% of (interest on AV + interest on GST)
        row["gst_on_interest"] = round((row["own_interest"] + row["gst_interest"]) * tax / 100, 2)
        if row["own_interest"] + row["gst_interest"] > 0:
            rows.append(row)
    accrued = round(sum(r["own_interest"] + r["gst_interest"] for r in rows), 2)
    gst_on_accrued = round(accrued * tax / 100, 2)  # 18% of the total interest
    gross = round(
        accrued + gst_on_accrued, 2
    )  # total dues towards interest, before any Interest receipt
    received_gross = sum(
        r.amount
        for r in receipts
        if r.source == FundSource.interest
        and r.status == ReceiptStatus.confirmed
        and r.received_on <= as_of
    )
    payable = round(max(0.0, gross - received_gross), 2)
    if payable_own is not None:  # receipts already applied across all the customer's stages
        # what was applied to these stages, counted the way for_stages counts (stage by stage)
        stages_gross = sum(
            r["own_interest"] + r["gst_interest"] + r["gst_on_interest"] for r in rows
        )
        received_gross = round(max(0.0, stages_gross - payable_own), 2)
        if received_gross < 1:  # paise from rounding GST on interest per stage: nothing was paid
            received_gross = 0.0
        payable = round(max(0.0, gross - received_gross), 2)
    if payable < 1:  # less than a rupee left by rounding: settled
        payable = 0.0
    share = payable / gross if gross else 0.0  # what's left, split back into interest and GST on it
    total = round(accrued * share, 2)
    gst_on = round(payable - total, 2)
    received = round(accrued - total, 2)
    return {
        "as_of": as_of.isoformat(),
        "own_rate": cons_pct,
        "base_rate": base,
        "margin": margin,
        "gst_rate": gst_pct,
        "rows": rows,
        "agreement_on": agreed_on.isoformat() if agreed_on else None,
        "no_interest_why": why,  # interest starts no earlier
        "accrued": accrued,
        "received": received,
        "received_gross": received_gross,
        "gst_on_accrued": gst_on_accrued,
        "total": total,  # interest on AV + interest on GST still to be paid
        "gst_on_interest_rate": tax,  # % of the interest
        "gst_on_interest": gst_on,
        "payable": payable,  # total dues towards interest
    }


def for_stages(b: dict, upto_seq: int, only: set[int] | None = None) -> float:
    """Interest still to pay (incl. GST on it) on stages up to and including `upto_seq` (or, with `only`,
    on those stages alone), from a block. Interest receipts settle the oldest stages' interest first."""
    left = b["received_gross"]
    total = 0.0
    for r in sorted(b["rows"], key=lambda r: r["seq"]):
        x = r["own_interest"] + r["gst_interest"] + r.get("gst_on_interest", 0.0)
        take = min(left, x)
        left, x = left - take, x - take
        if (r["seq"] in only) if only is not None else (r["seq"] <= upto_seq):
            total += x
    return round(total, 2) if total >= 1 else 0.0


def rupees(x: float) -> int:
    """Interest due in whole rupees (rounded)."""
    return int(round(x))


def note(b: dict) -> str:
    """The sentence for the demand email ("" when there's no interest)."""
    if not b or not b.get("total"):
        return ""
    from app.services.comms import money

    amt = b.get("payable", b["total"])
    whole = f"{money(int(amt))}.{int(round(amt * 100)) % 100:02d}"
    return (
        f" Interest on delayed payment of Rs {whole} (interest on the agreement value at {b['own_rate']:g}% a year "
        f"and on GST at {b['gst_rate']:g}% a year, per day of delay, plus GST of {b['gst_on_interest_rate']:g}% on "
        "the interest) is also payable."
    )
