"""TDS on the flat (s.194-IA): record the buyer's Form 26QB payment as a credit, attach the Form 16B, reconcile.

The credit is a receipt with "Paid from: TDS" (mode Other, reference = the 26QB acknowledgement), so it clears the
stage like any payment once confirmed. Finance records it; a finance approver confirms it, and only after the Form
16B (the TDS certificate from TRACES) is uploaded."""

import re
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from app.api import payments as papi
from app.core.deps import DbSession, require_role
from app.models.ledger import Ledger
from app.models.payment import LIVE, FundSource, Receipt, ReceiptMode, ReceiptStatus
from app.models.postsales import CoApplicant, CustomerProfile, PostSalesCase
from app.models.tds import TdsCredit
from app.models.user import LEDGER_CHECKERS, LEDGER_MAKERS, LEDGER_VIEWERS, User
from app.services import ledger as ledger_svc
from app.services import receipts as files
from app.services import tds as svc
from app.services.audit import log_audit

router = APIRouter(prefix="/post-sales/cases/{case_id}/tds", tags=["tds"])
Viewer = Annotated[User, Depends(require_role(*LEDGER_VIEWERS))]
Maker = Annotated[User, Depends(require_role(*LEDGER_MAKERS))]
Uploader = Annotated[
    User, Depends(require_role(*dict.fromkeys((*LEDGER_MAKERS, *LEDGER_CHECKERS))))
]
FOLDER = "tds"
PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
ACK = re.compile(r"^[A-Z0-9]{6,20}$")


class TdsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: Annotated[int, Field(gt=0, le=100_000_000)]
    deposited_on: date
    ack_no: Annotated[str, Field(max_length=30)]
    buyer_pan: Annotated[str, Field(max_length=10)]
    form16b_no: Annotated[str, Field(max_length=30)] | None = None
    matches: Annotated[list[papi.MatchIn], Field(max_length=60)] | None = None

    @model_validator(mode="after")
    def _rules(self) -> "TdsIn":
        self.ack_no = re.sub(r"\s", "", self.ack_no).upper()
        self.buyer_pan = self.buyer_pan.strip().upper()
        if not ACK.match(self.ack_no):
            raise ValueError("Enter the Form 26QB acknowledgement number (letters and digits)")
        if not PAN.match(self.buyer_pan):
            raise ValueError("Enter the buyer's PAN, e.g. ABCDE1234F")
        if self.form16b_no:
            self.form16b_no = re.sub(r"\s", "", self.form16b_no).upper() or None
        if self.deposited_on > papi.today():
            raise ValueError("The deposit date can't be in the future")
        return self


async def _case(db, case_id: int) -> PostSalesCase:
    case = await db.get(PostSalesCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Case not found")
    return case


async def state(db, case: PostSalesCase, user: User) -> dict:
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case.id))
    receipts = list(
        await db.scalars(
            select(Receipt)
            .where(Receipt.case_id == case.id)
            .order_by(Receipt.received_on, Receipt.id)
        )
    )
    credits = {
        t.receipt_id: t
        for t in await db.scalars(select(TdsCredit).where(TdsCredit.case_id == case.id))
    }
    certified = {rid for rid, t in credits.items() if t.cert_path}
    profile = await db.get(CustomerProfile, case.id)
    co = list(await db.scalars(select(CoApplicant).where(CoApplicant.case_id == case.id)))
    name = case.booking.customer_name or case.booking.lead.name
    pans = [
        {
            "name": (profile.legal_name if profile and profile.legal_name else name),
            "pan": profile.pan,
        }
        for _ in [0]
        if profile and profile.pan
    ] + [{"name": c.name, "pan": c.pan} for c in co if c.pan]
    entries = []
    for r in reversed(receipts):
        if r.source != FundSource.tds:
            continue
        t = credits.get(r.id)
        entries.append(
            {
                "receipt_id": r.id,
                "receipt_no": papi.rno(r),
                "amount": r.amount,
                "deposited_on": r.received_on.isoformat(),
                "status": r.status.value,
                "ack_no": t.ack_no if t else r.reference,
                "buyer_pan": t.buyer_pan if t else None,
                "financial_year": t.financial_year if t else svc.financial_year(r.received_on),
                "form16b_no": t.form16b_no if t else None,
                "certificate": bool(t and t.cert_path),
                "certificate_url": f"/api/post-sales/cases/{case.id}/tds/{r.id}/certificate"
                if t and t.cert_path
                else None,
                "can_upload": user.role in (*LEDGER_MAKERS, *LEDGER_CHECKERS)
                and r.status == ReceiptStatus.recorded,
            }
        )
    return {
        "ledger_exists": ledger is not None,
        **(svc.position(ledger, receipts, certified) if ledger else {}),
        "entries": entries,
        "buyer_pans": pans,
        "can_record": user.role in LEDGER_MAKERS and ledger is not None,
    }


@router.get("")
async def get_tds(case_id: int, user: Viewer, db: DbSession) -> dict:
    return await state(db, await _case(db, case_id), user)


@router.post("", status_code=status.HTTP_201_CREATED)
async def record_tds(
    case_id: int, body: TdsIn, request: Request, user: Maker, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case.id))
    if ledger is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Generate the ledger first")
    dup = await db.scalar(
        select(Receipt)
        .join(TdsCredit, TdsCredit.receipt_id == Receipt.id)
        .where(TdsCredit.ack_no == body.ack_no, Receipt.status.in_(LIVE))
    )
    if dup is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Form 26QB acknowledgement {body.ack_no} is already recorded ({papi.rno(dup)})",
        )
    live = list(
        await db.scalars(
            select(Receipt).where(
                Receipt.case_id == case.id,
                Receipt.source == FundSource.tds,
                Receipt.status.in_(LIVE),
            )
        )
    )
    cap = ledger_svc.rupees(ledger_svc.totals(ledger).total_payable * svc.RATE / 100)
    if sum(r.amount for r in live) + body.amount > cap + svc.TOLERANCE:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"TDS would come to more than {svc.RATE:g}% of everything payable (Rs {cap:,}); check the amount",
        )
    fy = svc.financial_year(body.deposited_on)
    r = await papi.add_receipt(
        db,
        case,
        papi.ReceiptIn(
            amount=body.amount,
            received_on=body.deposited_on,
            mode=ReceiptMode.other,
            source=FundSource.tds,
            reference=body.ack_no,
            notes=f"TDS u/s 194-IA, Form 26QB {body.ack_no}, FY {fy}, PAN {body.buyer_pan}",
            matches=body.matches,
        ),
        user,
        request,
    )
    db.add(
        TdsCredit(
            receipt_id=r.id,
            case_id=case.id,
            ack_no=body.ack_no,
            buyer_pan=body.buyer_pan,
            financial_year=fy,
            form16b_no=body.form16b_no,
        )
    )
    await db.commit()
    return await state(db, case, user)


async def _credit(db, case_id: int, rid: int) -> tuple[Receipt, TdsCredit]:
    r = await db.get(Receipt, rid)
    t = await db.get(TdsCredit, rid)
    if r is None or t is None or r.case_id != case_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "TDS credit not found")
    return r, t


@router.post("/{rid}/certificate")
async def upload_certificate(
    case_id: int,
    rid: int,
    request: Request,
    user: Uploader,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    form16b_no: Annotated[str | None, Form(max_length=30)] = None,
) -> dict:
    """The buyer's Form 16B (PDF from TRACES). A new upload replaces it until the credit is confirmed."""
    case = await _case(db, case_id)
    r, t = await _credit(db, case_id, rid)
    if r.status != ReceiptStatus.recorded:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The certificate can only be changed while the TDS credit waits for confirmation",
        )
    no = re.sub(r"\s", "", form16b_no or "").upper() or None
    if no and not re.fullmatch(r"[A-Z0-9/-]{4,30}", no):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Enter the certificate number as on Form 16B"
        )
    try:
        stored, original, mime = await files.save_receipt(
            file, folder=FOLDER, max_mb=10, what="Form 16B"
        )
    except files.ReceiptError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    if mime != "application/pdf":
        files.delete_receipt(stored, FOLDER)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Form 16B must be a PDF")
    old = t.cert_path
    t.cert_path, t.cert_name, t.cert_by_id, t.cert_at = (
        stored,
        original,
        user.id,
        datetime.now(UTC),
    )
    if no:
        t.form16b_no = no
    log_audit(
        db,
        action="tds.certificate",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"receipt": papi.rno(r), "file": original, "replaced": bool(old)},
        request=request,
    )
    await db.commit()
    if old:
        files.delete_receipt(old, FOLDER)
    return await state(db, case, user)


@router.get("/{rid}/certificate")
async def certificate(case_id: int, rid: int, _: Viewer, db: DbSession) -> FileResponse:
    _, t = await _credit(db, case_id, rid)
    if not t.cert_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No Form 16B uploaded")
    path = files.receipt_file(t.cert_path, FOLDER)
    if not path.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The file is missing")
    return FileResponse(
        path,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{t.cert_name or "Form16B.pdf"}"'},
    )
