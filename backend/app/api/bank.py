"""Bank reconciliation (Stage 6): import a project's bank statements and match credits to receipts.

Import (finance): CSV or Excel; only credits are kept; a transaction already imported is skipped (fingerprint).
Matching:
- automatic: a live receipt of the project's customers with the same amount whose UTR / cheque number is the
  transaction's reference or appears in its narration;
- otherwise a suggestion: a receipt with the same amount within 7 days, or a customer whose booking code or name
  appears in the narration.
Finance then links a receipt, creates one from the transaction (it waits for a finance approver's confirmation, as
any receipt), or ignores the line with a reason. A finance approver can reopen a matched or ignored line. Linking
is bank proof only: it never confirms a receipt."""

import csv
import hashlib
import io
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, or_, select

from app.api import payments as papi
from app.core.deps import DbSession, require_role
from app.models.bank import BankStatement, BankTransaction, BankTxnStatus
from app.models.booking import Booking
from app.models.payment import LIVE, FundSource, Receipt, ReceiptMode
from app.models.postsales import PostSalesCase
from app.models.project import Project
from app.models.user import LEDGER_CHECKERS, LEDGER_MAKERS, Role, User
from app.schemas.common import PlainText
from app.services import bank_import as imp
from app.services.audit import log_audit
from app.services.bookings import code as booking_code

router = APIRouter(prefix="/bank", tags=["bank reconciliation"])
VIEWERS = (
    Role.admin,
    Role.finance,
    Role.finance_approver,
    Role.crm_manager,
    Role.management,
    Role.auditor,
)
Viewer = Annotated[User, Depends(require_role(*VIEWERS))]
Maker = Annotated[User, Depends(require_role(*LEDGER_MAKERS))]
Checker = Annotated[User, Depends(require_role(*LEDGER_CHECKERS))]
MAX_MB = 10


class MatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt_id: int


class CreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: int
    source: FundSource = FundSource.own
    matches: Annotated[list[papi.MatchIn], Field(max_length=60)] | None = None


class ReasonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[PlainText, StringConstraints(min_length=3, max_length=300)]


def rupees(paise: int | None) -> float | None:
    return None if paise is None else paise / 100


async def _project(db, project_id: int) -> Project:
    p = await db.get(Project, project_id)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    return p


async def _open_receipts(db, project_id: int) -> list[tuple[Receipt, PostSalesCase]]:
    """Live receipts of the project's customers not yet linked to a bank transaction."""
    linked = select(BankTransaction.receipt_id).where(BankTransaction.receipt_id.is_not(None))
    rows = await db.execute(
        select(Receipt, PostSalesCase)
        .join(PostSalesCase, PostSalesCase.id == Receipt.case_id)
        .join(Booking, Booking.id == PostSalesCase.booking_id)
        .where(
            Booking.project_id == project_id,
            Receipt.status.in_(LIVE),
            Receipt.id.not_in(linked),
            Receipt.source != FundSource.tds,  # paid to the government, never in our bank account
        )
    )
    return list(rows.all())


async def _cases(db, project_id: int) -> list[PostSalesCase]:
    return list(
        await db.scalars(
            select(PostSalesCase)
            .join(Booking, Booking.id == PostSalesCase.booking_id)
            .where(Booking.project_id == project_id)
        )
    )


def _names(case: PostSalesCase) -> list[str]:
    b = case.booking
    name = (b.customer_name or b.lead.name or "").upper()
    return [w for w in name.replace(".", " ").split() if len(w) >= 3]


async def auto_match(db, project_id: int, txns: list[BankTransaction]) -> int:
    """Link by reference + amount; otherwise record a suggestion. Returns how many were linked."""
    receipts = await _open_receipts(db, project_id)
    cases = await _cases(db, project_id)
    linked = 0
    for t in txns:
        if t.status != BankTxnStatus.unmatched:
            continue
        same = [(r, c) for r, c in receipts if r.amount * 100 == t.amount_paise]
        by_ref = [
            (r, c) for r, c in same if imp.same_reference(r.reference, t.reference, t.narration)
        ]
        if len(by_ref) == 1:
            r, _ = by_ref[0]
            t.status, t.receipt_id, t.match_method = BankTxnStatus.matched, r.id, "auto"
            t.matched_at, t.suggested_receipt_id, t.suggested_case_id, t.suggestion = (
                datetime.now(UTC),
                None,
                None,
                None,
            )
            receipts = [(x, c) for x, c in receipts if x.id != r.id]
            linked += 1
            continue
        t.suggested_receipt_id = t.suggested_case_id = t.suggestion = None
        near = sorted(
            (x for x in same if imp.near(x[0].received_on, t.txn_date)),
            key=lambda x: abs((x[0].received_on - t.txn_date).days),
        )
        if near:
            r, c = near[0]
            t.suggested_receipt_id, t.suggested_case_id = r.id, c.id
            t.suggestion = f"Same amount, {papi.rno(r)} received {r.received_on:%d %b %Y}"
            continue
        n = t.narration.upper()
        for c in cases:
            words = _names(c)
            if booking_code(c.booking) in n:
                t.suggested_case_id, t.suggestion = (
                    c.id,
                    f"Booking {booking_code(c.booking)} in the narration",
                )
                break
            if len(words) >= 2 and sum(w in n for w in words) >= 2:
                t.suggested_case_id, t.suggestion = c.id, "Customer's name in the narration"
                break
    return linked


async def _brief(db, t: BankTransaction) -> dict:
    receipt = await db.get(Receipt, t.receipt_id) if t.receipt_id else None
    sug_r = await db.get(Receipt, t.suggested_receipt_id) if t.suggested_receipt_id else None
    case_id = receipt.case_id if receipt else t.suggested_case_id
    case = await db.get(PostSalesCase, case_id) if case_id else None
    who = case.booking if case else None
    return {
        "id": t.id,
        "txn_date": t.txn_date,
        "value_date": t.value_date,
        "narration": t.narration,
        "reference": t.reference,
        "amount": rupees(t.amount_paise),
        "status": t.status.value,
        "match_method": t.match_method,
        "receipt": {
            "id": receipt.id,
            "receipt_no": papi.rno(receipt),
            "case_id": receipt.case_id,
            "status": receipt.status.value,
        }
        if receipt
        else None,
        "suggested_receipt": {
            "id": sug_r.id,
            "receipt_no": papi.rno(sug_r),
            "case_id": sug_r.case_id,
        }
        if sug_r
        else None,
        "case": {
            "id": case.id,
            "case_code": f"PSC-{case.id:05d}",
            "customer": who.customer_name or who.lead.name,
            "unit": who.unit.unit_no,
        }
        if case
        else None,
        "suggestion": t.suggestion,
        "ignored_reason": t.ignored_reason,
        "matched_at": t.matched_at,
    }


@router.post("/statements", status_code=status.HTTP_201_CREATED)
async def upload(
    request: Request,
    user: Maker,
    db: DbSession,
    project_id: Annotated[int, Form()],
    file: Annotated[UploadFile, File()],
) -> dict:
    """Import a statement of the project's collection account."""
    await _project(db, project_id)
    data = await file.read(MAX_MB * 1024 * 1024 + 1)
    if len(data) > MAX_MB * 1024 * 1024:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"The statement must be under {MAX_MB} MB"
        )
    from app.services import malware

    try:
        await malware.scan(
            data, file.filename or "statement", "xlsx" if data.startswith(b"PK") else None
        )
    except malware.MalwareFound as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    try:
        lines, read, debits = imp.parse(data, file.filename or "statement.csv")
    except imp.StatementError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    known = set(
        await db.scalars(
            select(BankTransaction.fingerprint).where(
                BankTransaction.project_id == project_id,
                BankTransaction.fingerprint.in_([x.fingerprint for x in lines]),
            )
        )
    )
    st = BankStatement(
        project_id=project_id,
        file_name=(file.filename or "statement")[:200],
        file_hash=hashlib.sha256(data).hexdigest(),
        period_from=min((x.txn_date for x in lines), default=None),
        period_to=max((x.txn_date for x in lines), default=None),
        rows=read,
        debits=debits,
        uploaded_by_id=user.id,
    )
    db.add(st)
    await db.flush()
    new = []
    for x in lines:
        if x.fingerprint in known:
            continue
        known.add(x.fingerprint)
        t = BankTransaction(
            project_id=project_id,
            statement_id=st.id,
            txn_date=x.txn_date,
            value_date=x.value_date,
            narration=x.narration,
            reference=x.reference,
            amount_paise=x.amount_paise,
            balance_paise=x.balance_paise,
            fingerprint=x.fingerprint,
        )
        db.add(t)
        new.append(t)
    await db.flush()
    st.imported, st.duplicates = len(new), len(lines) - len(new)
    st.auto_matched = await auto_match(db, project_id, new)
    log_audit(
        db,
        action="bank.statement_imported",
        entity_type="project",
        entity_id=project_id,
        actor=user,
        details={
            "file": st.file_name,
            "credits": len(lines),
            "new": st.imported,
            "duplicates": st.duplicates,
            "auto_matched": st.auto_matched,
        },
        request=request,
    )
    await db.commit()
    return {
        "statement_id": st.id,
        "rows": read,
        "credits": len(lines),
        "imported": st.imported,
        "duplicates": st.duplicates,
        "debits": debits,
        "auto_matched": st.auto_matched,
        "message": f"{st.imported} new credit{'s' if st.imported != 1 else ''} imported, {st.auto_matched} matched automatically"
        + (f"; {st.duplicates} already imported earlier were skipped" if st.duplicates else ""),
    }


@router.get("/statements")
async def statements(user: Viewer, db: DbSession, project_id: int | None = None) -> list[dict]:
    q = select(BankStatement).order_by(BankStatement.id.desc()).limit(100)
    if project_id:
        q = q.where(BankStatement.project_id == project_id)
    names = {u.id: u.full_name for u in await db.scalars(select(User))}
    return [
        {
            "id": s.id,
            "project_id": s.project_id,
            "file_name": s.file_name,
            "period_from": s.period_from,
            "period_to": s.period_to,
            "imported": s.imported,
            "duplicates": s.duplicates,
            "auto_matched": s.auto_matched,
            "uploaded_by": names.get(s.uploaded_by_id),
            "uploaded_at": s.uploaded_at,
        }
        for s in await db.scalars(q)
    ]


def _filtered(project_id, status_, q, date_from, date_to):
    s = select(BankTransaction)
    if project_id:
        s = s.where(BankTransaction.project_id == project_id)
    if status_:
        s = s.where(BankTransaction.status == status_)
    if date_from:
        s = s.where(BankTransaction.txn_date >= date_from)
    if date_to:
        s = s.where(BankTransaction.txn_date <= date_to)
    if q:
        like = f"%{q.strip().upper()}%"
        s = s.where(
            or_(
                func.upper(BankTransaction.narration).like(like),
                func.upper(BankTransaction.reference).like(like),
            )
        )
    return s


@router.get("/transactions")
async def transactions(
    user: Viewer,
    db: DbSession,
    project_id: int | None = None,
    status: BankTxnStatus | None = None,  # noqa: A002 - the API's name
    q: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict:
    rows = list(
        await db.scalars(
            _filtered(project_id, status, q, date_from, date_to)
            .order_by(BankTransaction.txn_date.desc(), BankTransaction.id.desc())
            .limit(500)
        )
    )
    base = select(
        BankTransaction.status,
        func.count(),
        func.coalesce(func.sum(BankTransaction.amount_paise), 0),
    )
    if project_id:
        base = base.where(BankTransaction.project_id == project_id)
    totals = {s.value: {"count": 0, "amount": 0.0} for s in BankTxnStatus}
    for st, n, amt in await db.execute(base.group_by(BankTransaction.status)):
        totals[st.value] = {"count": n, "amount": rupees(amt)}
    return {
        "items": [await _brief(db, t) for t in rows],
        "totals": totals,
        "can_act": user.role in LEDGER_MAKERS,
        "can_reopen": user.role in LEDGER_CHECKERS,
    }


async def _txn(db, tid: int) -> BankTransaction:
    t = await db.get(BankTransaction, tid)
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Transaction not found")
    return t


def _must_be_open(t: BankTransaction) -> None:
    if t.status != BankTxnStatus.unmatched:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"This transaction is already {t.status.value}"
        )


@router.get("/transactions/{tid}/candidates")
async def candidates(tid: int, user: Viewer, db: DbSession) -> dict:
    """Receipts it could be: the project's open receipts of the same amount, nearest date first."""
    t = await _txn(db, tid)
    out = []
    for r, c in await _open_receipts(db, t.project_id):
        if r.amount * 100 != t.amount_paise:
            continue
        b = c.booking
        out.append(
            {
                "id": r.id,
                "receipt_no": papi.rno(r),
                "case_id": c.id,
                "customer": b.customer_name or b.lead.name,
                "unit": b.unit.unit_no,
                "received_on": r.received_on,
                "reference": r.reference,
                "status": r.status.value,
                "days_apart": abs((r.received_on - t.txn_date).days),
            }
        )
    out.sort(key=lambda x: x["days_apart"])
    cases = [
        {
            "id": c.id,
            "case_code": f"PSC-{c.id:05d}",
            "customer": c.booking.customer_name or c.booking.lead.name,
            "unit": c.booking.unit.unit_no,
            "booking_code": booking_code(c.booking),
        }
        for c in await _cases(db, t.project_id)
    ]
    return {"receipts": out[:50], "cases": cases}


@router.post("/transactions/{tid}/match")
async def match(tid: int, body: MatchIn, request: Request, user: Maker, db: DbSession) -> dict:
    """Link the bank credit to a receipt (bank proof; the receipt's confirmation is separate)."""
    t = await _txn(db, tid)
    _must_be_open(t)
    r = await db.get(Receipt, body.receipt_id)
    case = await db.get(PostSalesCase, r.case_id) if r else None
    if r is None or case is None or case.booking.project_id != t.project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Receipt not found in this project")
    if r.status not in LIVE:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "That receipt was rejected, bounced or reversed"
        )
    if r.amount * 100 != t.amount_paise:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The amounts differ: bank Rs {t.amount_paise / 100:,.2f}, receipt Rs {r.amount:,}",
        )
    if await db.scalar(select(BankTransaction.id).where(BankTransaction.receipt_id == r.id)):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "That receipt is already linked to another bank transaction"
        )
    t.status, t.receipt_id, t.match_method = BankTxnStatus.matched, r.id, "manual"
    t.matched_by_id, t.matched_at = user.id, datetime.now(UTC)
    log_audit(
        db,
        action="bank.matched",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"bank_txn": t.id, "receipt": papi.rno(r), "amount": r.amount},
        request=request,
    )
    await db.commit()
    return await _brief(db, t)


@router.post("/transactions/{tid}/create-receipt")
async def create_receipt(
    tid: int, body: CreateIn, request: Request, user: Maker, db: DbSession
) -> dict:
    """Record a receipt for the customer from the bank line (amount, date, reference, mode) and link it. It waits
    for a finance approver's confirmation like any receipt."""
    t = await _txn(db, tid)
    _must_be_open(t)
    case = await db.get(PostSalesCase, body.case_id)
    if case is None or case.booking.project_id != t.project_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found in this project")
    if t.amount_paise % 100:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "This credit has paise; record the receipt by hand and link it",
        )
    mode = ReceiptMode(imp.mode_from(t.narration))
    ref = t.reference or next(iter(imp.references_in(t.narration)), None) or f"BANK{t.id}"
    rin = papi.ReceiptIn(
        amount=t.amount_paise // 100,
        received_on=t.txn_date,
        mode=mode,
        source=body.source,
        reference=ref[:60],
        notes=f"From the bank statement: {t.narration}"[:500],
        matches=body.matches,
    )
    await papi.record(case.id, rin, request, user, db)
    r = await db.scalar(
        select(Receipt)
        .where(
            Receipt.case_id == case.id,
            func.upper(Receipt.reference) == rin.reference,
            Receipt.amount == rin.amount,
        )
        .order_by(Receipt.id.desc())
    )
    t.status, t.receipt_id, t.match_method = BankTxnStatus.matched, r.id, "created"
    t.matched_by_id, t.matched_at = user.id, datetime.now(UTC)
    log_audit(
        db,
        action="bank.receipt_created",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"bank_txn": t.id, "receipt": papi.rno(r), "amount": r.amount},
        request=request,
    )
    await db.commit()
    return await _brief(db, t)


@router.post("/transactions/{tid}/ignore")
async def ignore(tid: int, body: ReasonIn, request: Request, user: Maker, db: DbSession) -> dict:
    """Not a customer payment (interest credit, refund of a charge, inter-account transfer...)."""
    t = await _txn(db, tid)
    _must_be_open(t)
    t.status, t.ignored_reason, t.ignored_by_id, t.ignored_at = (
        BankTxnStatus.ignored,
        body.reason,
        user.id,
        datetime.now(UTC),
    )
    log_audit(
        db,
        action="bank.ignored",
        entity_type="project",
        entity_id=t.project_id,
        actor=user,
        details={"bank_txn": t.id, "amount": t.amount_paise / 100, "reason": body.reason},
        request=request,
    )
    await db.commit()
    return await _brief(db, t)


@router.post("/transactions/{tid}/reopen")
async def reopen(tid: int, body: ReasonIn, request: Request, user: Checker, db: DbSession) -> dict:
    """Undo a match or an ignore (finance approver), with a reason."""
    t = await _txn(db, tid)
    if t.status == BankTxnStatus.unmatched:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "This transaction is already open"
        )
    before = {
        "status": t.status.value,
        "receipt_id": t.receipt_id,
        "ignored_reason": t.ignored_reason,
    }
    t.status, t.receipt_id, t.match_method, t.matched_by_id, t.matched_at = (
        BankTxnStatus.unmatched,
        None,
        None,
        None,
        None,
    )
    t.ignored_reason = t.ignored_by_id = t.ignored_at = None
    await db.flush()
    log_audit(
        db,
        action="bank.reopened",
        entity_type="project",
        entity_id=t.project_id,
        actor=user,
        details={"bank_txn": t.id, "before": before, "reason": body.reason},
        request=request,
    )
    await db.commit()
    return await _brief(db, t)


@router.post("/rematch")
async def rematch(
    request: Request, user: Maker, db: DbSession, project_id: Annotated[int, Form()]
) -> dict:
    """Run the automatic matching again (after new receipts were recorded)."""
    await _project(db, project_id)
    open_ = list(
        await db.scalars(
            select(BankTransaction).where(
                BankTransaction.project_id == project_id,
                BankTransaction.status == BankTxnStatus.unmatched,
            )
        )
    )
    n = await auto_match(db, project_id, open_)
    await db.commit()
    return {"auto_matched": n, "message": f"{n} more matched automatically"}


@router.get("/transactions/export")
async def export(
    request: Request,
    user: Viewer,
    db: DbSession,
    project_id: int | None = None,
    status: BankTxnStatus | None = None,  # noqa: A002
    q: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> StreamingResponse:
    rows = list(
        await db.scalars(
            _filtered(project_id, status, q, date_from, date_to).order_by(
                BankTransaction.txn_date, BankTransaction.id
            )
        )
    )
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "Date",
            "Narration",
            "Reference",
            "Amount",
            "Status",
            "Receipt",
            "Customer",
            "Unit",
            "Suggestion / reason",
        ]
    )
    for t in rows:
        b = await _brief(db, t)
        w.writerow(
            [
                t.txn_date.isoformat(),
                t.narration,
                t.reference or "",
                f"{t.amount_paise / 100:.2f}",
                t.status.value,
                (b["receipt"] or {}).get("receipt_no", ""),
                (b["case"] or {}).get("customer", ""),
                (b["case"] or {}).get("unit", ""),
                t.ignored_reason or t.suggestion or "",
            ]
        )
    log_audit(
        db,
        action="bank.exported",
        entity_type="project",
        entity_id=project_id or 0,
        actor=user,
        details={"rows": len(rows), "status": status.value if status else None},
        request=request,
    )
    await db.commit()
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="bank-reconciliation-{date.today()}.csv"'
        },
    )
