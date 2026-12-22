"""Milestone verification -> stages demanded -> draft demands; demand amounts; the demand letter."""

from datetime import UTC, date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt
from app.models.agreement import Agreement, AgreementStatus
from app.models.booking import Booking, BookingStatus
from app.models.demand import Demand, DemandStatus
from app.models.ledger import Ledger, LedgerStatus, TriggerType
from app.models.milestone import ProjectMilestone
from app.models.payment import Receipt
from app.models.postsales import CaseStatus, CustomerProfile, PostSalesCase
from app.models.project import Project
from app.models.project_legal import ProjectBank, ProjectLegal
from app.models.user import User
from app.services import demand_interest, payments
from app.services import ledger as ledger_svc
from app.services import postsales as cases
from app.services.cost_sheet import merged


def due_days(project: Project) -> int:
    return int(merged(project.cost_sheet, None).get("demand_due_days", 15))


async def send_gate(
    db: AsyncSession, case_id: int, today: date
) -> tuple[bool, str | None, date | None]:
    """Demand letters go to the customer only once the agreement is registered and its date has come.

    Demands are still drafted and approved at every stage before that; they wait, approved, until then.
    Returns (can send, why not, the agreement's registration date).
    """
    a = await db.scalar(
        select(Agreement)
        .where(Agreement.case_id == case_id, Agreement.status != AgreementStatus.cancelled)
        .order_by(Agreement.id.desc())
    )
    if a is None or a.registered_on is None:
        return False, "Demand letters can be sent once the agreement is registered.", None
    if a.registered_on > today:
        return (
            False,
            f"Demand letters can be sent from the agreement date, {a.registered_on:%d %b %Y}.",
            a.registered_on,
        )
    return True, None, a.registered_on


def milestone_names(project: Project) -> list[str]:
    """The project's construction milestones: its payment stages after the first (booking) one."""
    stages = merged(project.cost_sheet, None)["stages"] if project.cost_sheet else []
    return [s["name"] for s in stages[1:]]


async def receipts_for(db: AsyncSession, case_id: int) -> list[Receipt]:
    return list(await db.scalars(select(Receipt).where(Receipt.case_id == case_id)))


def stages_of(d: Demand) -> list[int]:
    """The stages a demand covers."""
    return sorted(d.covers) if d.covers else [d.stage_seq]


def unpaid_by_stage(ledger: Ledger, receipts: list[Receipt]) -> dict[int, int]:
    paid = payments.position(ledger, receipts)["paid_by_stage"]
    return {i.seq: max(0, i.amount + i.gst - paid.get(i.seq, 0)) for i in ledger.schedule}


def outstanding(ledger: Ledger, receipts: list[Receipt], d: Demand) -> int:
    """What's still unpaid on the stages this demand covers."""
    unpaid = unpaid_by_stage(ledger, receipts)
    return sum(unpaid.get(s, 0) for s in stages_of(d))


def amounts(
    ledger: Ledger, receipts: list[Receipt], stages: int | list[int], today: date
) -> tuple[int, int]:
    """(the demand's own stages still unpaid incl. GST, earlier demanded stages still unpaid)."""
    seqs = [stages] if isinstance(stages, int) else list(stages)
    unpaid = unpaid_by_stage(ledger, receipts)
    top = max(seqs)
    earlier = sum(
        unpaid[i.seq]
        for i in ledger.schedule
        if i.seq not in seqs and i.seq < top and ledger_svc.is_due(i, today)
    )
    return sum(unpaid.get(s, 0) for s in seqs), earlier


async def live_demands(db: AsyncSession, case_id: int) -> list[Demand]:
    return list(
        await db.scalars(
            select(Demand).where(Demand.case_id == case_id, Demand.status != DemandStatus.cancelled)
        )
    )


def pending_stages(
    ledger: Ledger, receipts: list[Receipt], live: list[Demand], today: date, upto: int
) -> list[int]:
    """`upto` plus the earlier construction slabs that are due, still unpaid and not yet in any demand: they go into
    one demand together (e.g. a new booking after several slabs are complete gets one demand for all of them).
    Unpaid stages already demanded (and the booking/date stages) show as earlier dues instead."""
    covered = {s for d in live for s in stages_of(d)}
    unpaid = unpaid_by_stage(ledger, receipts)
    return [
        i.seq
        for i in sorted(ledger.schedule, key=lambda x: x.seq)
        if i.seq == upto
        or (
            i.seq < upto
            and i.trigger_type
            == TriggerType.on_milestone  # construction slabs; booking/date stages stay separate
            and i.seq not in covered
            and unpaid.get(i.seq, 0) > 0
            and ledger_svc.is_due(i, today)
        )
    ]


def stage_label(items: list) -> str:
    names = [i.name for i in items]
    label = " + ".join(names)
    if len(label) > 120:
        label = f"{names[0]} to {names[-1]} ({len(names)} stages)"[:120]
    return label


async def new_demand(
    db: AsyncSession,
    case: PostSalesCase,
    ledger: Ledger,
    seq: int,
    actor: User | None,
    today: date,
    milestone_id: int | None = None,
    version: int = 1,
    supersedes: int | None = None,
    covers: list[int] | None = None,
    revised_for: str | None = None,
) -> Demand | None:
    seqs = sorted(set(covers or [seq]))
    seq = seqs[-1]
    by_seq = {i.seq: i for i in ledger.schedule}
    item = by_seq.get(seq)
    if item is None or item.demanded_on is None or any(s not in by_seq for s in seqs):
        return None
    for s in seqs:  # every stage in it counts as demanded from now
        by_seq[s].demanded_on = by_seq[s].demanded_on or today
    stage, earlier = amounts(ledger, await receipts_for(db, case.id), seqs, today)
    interest = await demand_interest.block(db, case, ledger, seq, today, set(seqs))
    d = Demand(
        case_id=case.id,
        stage_seq=seq,
        covers=seqs if len(seqs) > 1 else None,
        stage_name=stage_label([by_seq[s] for s in seqs]),
        stage_amount=stage,
        previous_dues=earlier,
        total_due=stage + earlier,
        demanded_on=max(by_seq[s].demanded_on for s in seqs),
        due_date=item.due_date or item.demanded_on,
        prepared_by_id=actor.id if actor else None,
        milestone_id=milestone_id,
        version=version,
        supersedes_id=supersedes,
        interest_due=demand_interest.rupees(interest["payable"]),
        revised_for=revised_for,
    )
    db.add(d)
    await db.flush()
    cases.event(
        db,
        case,
        "demand_created",
        actor,
        {"demand": code(d), "stage": d.stage_name, "total_due": d.total_due},
    )
    return d


def code(d: Demand) -> str:
    return f"DMD-{d.id:05d}" + (f" v{d.version}" if d.version > 1 else "")


async def refresh_figures(
    db: AsyncSession, case: PostSalesCase, ledger: Ledger, d: Demand, today: date
) -> None:
    """Recompute what a not-yet-issued demand asks for: its stages still unpaid, earlier dues, and interest."""
    stage, earlier = amounts(ledger, await receipts_for(db, case.id), stages_of(d), today)
    interest = await demand_interest.block(db, case, ledger, d.stage_seq, today, set(stages_of(d)))
    d.stage_amount, d.previous_dues, d.total_due = stage, earlier, stage + earlier
    d.interest_due = demand_interest.rupees(interest["payable"])


async def send_cancellation(
    db: AsyncSession, case: PostSalesCase, d: Demand, reason: str, replacement: str | None
) -> None:
    """Tells the customer, by email and automatically, that an issued demand letter is cancelled."""
    from app.services import comms

    await comms.emit(
        db,
        "demand_cancelled",
        case,
        {
            "demand_no": code(d),
            "demand_date": (
                d.issued_at.astimezone(timezone(timedelta(hours=5, minutes=30))).date()
                if d.issued_at
                else d.demanded_on
            ).strftime("%d %b %Y"),
            "stage": d.stage_name,
            "reason": reason,
            "replacement_note": f"A revised demand, {replacement}, replaces it and will reach you separately."
            if replacement
            else "",
        },
        f"{d.id}:cancelled",
    )


async def revise_after_payment(
    db: AsyncSession, case: PostSalesCase, receipt: Receipt, actor: User | None, today: date
) -> list[Demand]:
    """After a part payment is confirmed: for each issued demand it paid towards but didn't clear, a revised
    version (what's still unpaid plus interest) is prepared and sent for approval. An existing revision waiting
    for approval is updated instead. A demand now fully paid has its waiting revision withdrawn."""
    from app.models.user import LEDGER_CHECKERS
    from app.services.notifications import notify

    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case.id))
    if ledger is None:
        return []
    paid_stages = {a.stage_seq for a in receipt.allocations if a.stage_seq is not None}
    receipts = await receipts_for(db, case.id)
    issued = list(
        await db.scalars(
            select(Demand)
            .where(Demand.case_id == case.id, Demand.status == DemandStatus.issued)
            .order_by(Demand.id)
        )
    )
    made = []
    for d in issued:
        if not paid_stages & set(stages_of(d)):
            continue
        waiting = await db.scalar(
            select(Demand).where(
                Demand.supersedes_id == d.id,
                Demand.status.in_(
                    [DemandStatus.draft, DemandStatus.pending_approval, DemandStatus.approved]
                ),
            )
        )
        rno = f"RCT-{receipt.id:05d}"
        if outstanding(ledger, receipts, d) == 0:
            if waiting is not None and waiting.revised_for == "part_payment":
                waiting.status, waiting.cancelled_at, waiting.cancel_reason = (
                    DemandStatus.cancelled,
                    datetime.now(UTC),
                    f"Not needed: {code(d)} is now paid in full ({rno})",
                )
            continue
        if waiting is not None:
            await refresh_figures(db, case, ledger, waiting, today)
            waiting.letter = None  # figures changed: the letter is made again when approved
            if waiting.status == DemandStatus.approved:
                waiting.status = (
                    DemandStatus.pending_approval
                )  # changed figures need approving again
            waiting.note = f"Revised after part payment {rno}"
            made.append(waiting)
            continue
        new = await new_demand(
            db,
            case,
            ledger,
            d.stage_seq,
            actor,
            today,
            milestone_id=d.milestone_id,
            version=d.version + 1,
            supersedes=d.id,
            covers=stages_of(d),
            revised_for="part_payment",
        )
        if new is None:
            continue
        new.status, new.submitted_at = DemandStatus.pending_approval, datetime.now(UTC)
        new.note = f"Revised after part payment {rno}"
        cases.event(
            db,
            case,
            "demand_revised",
            actor,
            {"demand": code(new), "replaces": code(d), "receipt": rno},
        )
        made.append(new)
    if made:
        approvers = await db.scalars(
            select(User.id).where(User.is_active.is_(True), User.role.in_(LEDGER_CHECKERS))
        )
        for uid in set(approvers):
            for n in made:
                notify(
                    db,
                    user_id=uid,
                    type="demand_revised",
                    title=f"Revised demand to approve: {case.booking.customer_name or case.booking.lead.name}",
                    body=f"{code(n)} after a part payment: Rs {n.total_due:,} still due plus Rs {n.interest_due:,} interest",
                    link=f"/post-sales/{case.id}?tab=demands",
                )
    return made


async def apply_milestone(
    db: AsyncSession, milestone: ProjectMilestone, project: Project, actor: User, today: date
) -> dict:
    """Every live booking in the project: stages for this milestone become demanded today, due after the project's
    payment period (only once the agreement is registered; before that, due when the letter is sent).
    A draft demand is created where the ledger is approved."""
    from app.services import business_calendar as bcal

    due = await bcal.due_from(db, project, today, due_days(project))
    summary = {"cases": 0, "demands": 0, "ledgers_not_approved": 0}
    rows = await db.execute(
        select(PostSalesCase, Ledger)
        .join(Booking, Booking.id == PostSalesCase.booking_id)
        .join(Ledger, Ledger.case_id == PostSalesCase.id)
        .where(
            Booking.project_id == project.id,
            Booking.status == BookingStatus.booked,
            PostSalesCase.status == CaseStatus.accepted,
        )
    )
    name = milestone.name.strip().lower()
    for case, ledger in rows.all():
        hit = [
            i
            for i in ledger.schedule
            if i.trigger_type == TriggerType.on_milestone
            and (i.milestone or "").strip().lower() == name
            and i.demanded_on is None
        ]
        if not hit:
            continue
        summary["cases"] += 1
        # Before the agreement is registered the letter can't be sent, so the stage gets no due date
        # yet (it can't fall overdue); it gets one when the demand letter is sent.
        can_send, _, _ = await send_gate(db, case.id, today)
        for i in hit:
            i.demanded_on, i.due_date = today, (due if can_send else None)
        cases.event(
            db,
            case,
            "milestone_reached",
            actor,
            {"milestone": milestone.name, "due_date": due.isoformat()},
        )
        if ledger.status == LedgerStatus.approved:
            top = max(i.seq for i in hit)
            covers = pending_stages(
                ledger, await receipts_for(db, case.id), await live_demands(db, case.id), today, top
            )
            if covers and await new_demand(
                db, case, ledger, top, actor, today, milestone_id=milestone.id, covers=covers
            ):
                summary["demands"] += 1
        else:
            summary["ledgers_not_approved"] += 1
    return summary


async def letter(db: AsyncSession, demand: Demand, case: PostSalesCase, ledger: Ledger) -> dict:
    """Everything the demand letter shows. The bank account number is stored encrypted."""
    b = case.booking
    project = await db.get(Project, b.project_id)
    legal = await db.get(ProjectLegal, project.id)
    bank = await db.get(ProjectBank, project.id)
    profile = await db.get(CustomerProfile, case.id)
    covered = [i for i in ledger.schedule if i.seq in stages_of(demand)]
    notes = [
        n
        for n in merged(project.cost_sheet, None).get("notes", [])
        if "interest" in n.lower() or "delay" in n.lower()
    ]
    return {
        "demand_no": code(demand),
        "case_code": cases.code(case),
        "booking_code": f"BKG-{b.id:05d}",
        "customer": (profile.legal_name if profile and profile.legal_name else None)
        or b.customer_name
        or b.lead.name,
        "co_applicants": b.applicant_name,
        "address": (profile.correspondence_address if profile else None) or b.customer_address,
        "project": project.name,
        "unit_no": b.unit.unit_no,
        "agreed_price": b.agreed_price,
        "stage": demand.stage_name,
        "stage_base": sum(i.amount for i in covered) if covered else None,
        "stage_gst": sum(i.gst for i in covered) if covered else None,
        "stages": [{"name": i.name, "amount": i.amount, "gst": i.gst} for i in covered],
        "stage_amount": demand.stage_amount,
        "previous_dues": demand.previous_dues,
        "total_due": demand.total_due,
        "demanded_on": demand.demanded_on.isoformat(),
        "due_date": demand.due_date.isoformat(),
        "developer": {
            "name": legal.developer_legal_name if legal else None,
            "rera": legal.rera_number if legal else None,
            "address": legal.registered_address if legal else None,
            "gstin": legal.gstin if legal else None,
            "signatory": legal.signatory_name if legal else None,
            "designation": legal.signatory_designation if legal else None,
        },
        "bank": {
            "name": bank.bank_name if bank else None,
            "holder": bank.account_holder_name if bank else None,
            "account_enc": bank.account_number_enc if bank else None,
            "ifsc": bank.ifsc if bank else None,
            "branch": bank.branch if bank else None,
        },
        "notes": notes,
        "interest": await demand_interest.block(
            db, case, ledger, demand.stage_seq, ist_today(), set(stages_of(demand))
        ),
    }


def ist_today() -> date:
    return datetime.now(UTC).astimezone(timezone(timedelta(hours=5, minutes=30))).date()


def readable(snapshot: dict) -> dict:
    """The letter for display: decrypt the account number."""
    out = {**snapshot, "bank": {**snapshot.get("bank", {})}}
    enc = out["bank"].pop("account_enc", None)
    out["bank"]["account"] = decrypt(enc) if enc else None
    return out


# ------------------------------------------------------------------ architect's certificates
CERT_FOLDER = "milestones"
BUNDLE_FOLDER = "demand_attachments"


async def certificates(
    db: AsyncSession, project_id: int, ledger: Ledger, seqs: list[int]
) -> tuple[list[ProjectMilestone], list[str]]:
    """For these stages: the milestones with an architect's certificate, and the names of milestone stages that
    still need one. Stages not tied to a construction milestone (booking, dates) need none."""
    from sqlalchemy import func

    found, missing = [], []
    for seq in seqs:
        item = next((i for i in ledger.schedule if i.seq == seq), None)
        if item is None or item.trigger_type != TriggerType.on_milestone or not item.milestone:
            continue
        m = await db.scalar(
            select(ProjectMilestone).where(
                ProjectMilestone.project_id == project_id,
                func.lower(ProjectMilestone.name) == item.milestone.strip().lower(),
            )
        )
        if m is not None and m.architect_cert_path:
            if m not in found:
                found.append(m)
        elif item.milestone not in missing:
            missing.append(item.milestone)
    return found, missing


def missing_message(missing: list[str]) -> str:
    names = ", ".join(missing)
    return (
        f"Upload the architect's certificate for {names} first "
        "(Projects, the project, Construction milestones)"
    )


def certificate_attachment(found: list[ProjectMilestone]) -> tuple[str, str] | None:
    """One certificate as it is; several (stages sent together) merged into one PDF."""
    if not found:
        return None
    if len(found) == 1:
        m = found[0]
        return f"{CERT_FOLDER}/{m.architect_cert_path}", f"Architect certificate - {m.name}.pdf"
    import io
    import uuid
    from pathlib import Path

    from pypdf import PdfWriter

    from app.core.config import get_settings
    from app.services import receipts as files

    w = PdfWriter()
    for m in found:
        w.append(str(files.receipt_file(m.architect_cert_path, CERT_FOLDER)))
    out = io.BytesIO()
    w.write(out)
    folder = Path(get_settings().file_storage_path) / BUNDLE_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.pdf"
    (folder / name).write_bytes(out.getvalue())
    return f"{BUNDLE_FOLDER}/{name}", "Architect certificates.pdf"


def demand_attachment(
    code: str, letter_pdf, found: list[ProjectMilestone]
) -> tuple[str, str] | None:
    """The one PDF the demand email carries: the letter, then the architect's certificate(s)."""
    if letter_pdf is None:
        return certificate_attachment(found)
    import io
    import uuid
    from pathlib import Path

    from pypdf import PdfWriter

    from app.core.config import get_settings
    from app.services import receipts as files

    w = PdfWriter()
    w.append(str(letter_pdf))
    for m in found:
        w.append(str(files.receipt_file(m.architect_cert_path, CERT_FOLDER)))
    out = io.BytesIO()
    w.write(out)
    folder = Path(get_settings().file_storage_path) / BUNDLE_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.pdf"
    (folder / name).write_bytes(out.getvalue())
    return f"{BUNDLE_FOLDER}/{name}", f"Demand {code}.pdf"
