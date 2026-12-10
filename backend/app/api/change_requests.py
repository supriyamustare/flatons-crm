"""Customer change requests on a post-sales case (spec 3A).

Raised by the CRM team (or by the customer from the portal) → supporting documents attached → verified by the team →
approved or rejected by a CRM manager or admin who neither raised nor verified it, with an effective date →
contact changes are written to the customer's record on that date; everything else is carried out through the
legal and contractual process and marked done with a note. Every step is in the request's history and the audit log."""

import re
import uuid
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select

from app.core.deps import DbSession, require_role
from app.models.change_request import AUTO, KINDS, LEGAL, OPEN, STATUSES, ChangeRequest
from app.models.postsales import PostSalesCase
from app.models.user import CASE_EDITORS, Role, User
from app.schemas.common import PlainText
from app.services import change_requests as svc
from app.services import mis
from app.services import receipts as files
from app.services.audit import log_audit
from app.services.notifications import notify

router = APIRouter(prefix="/post-sales/cases/{case_id}/change-requests", tags=["change-requests"])
VIEWERS = (*CASE_EDITORS, Role.legal, Role.management, Role.auditor)
DECIDERS = (Role.admin, Role.crm_manager)
DOERS = (*CASE_EDITORS, Role.legal)  # carry out legal-process changes
Viewer = Annotated[User, Depends(require_role(*VIEWERS))]
Editor = Annotated[User, Depends(require_role(*CASE_EDITORS))]
Decider = Annotated[User, Depends(require_role(*DECIDERS))]
Doer = Annotated[User, Depends(require_role(*DOERS))]
FOLDER = "change_requests"
MOBILE = re.compile(r"(?:\+?91[\s-]?|0)?([6-9]\d{9})")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")


def clean_value(kind: str, value: str) -> str:
    v = value.strip()
    if kind == "mobile":
        m = MOBILE.fullmatch(re.sub(r"[\s-]", "", v))
        if not m:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Enter a 10-digit Indian mobile number"
            )
        return m.group(1)
    if kind == "email":
        if not EMAIL.fullmatch(v):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Enter a valid email address"
            )
        return v.lower()
    return v


class RaiseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    new_value: Annotated[PlainText, StringConstraints(min_length=2, max_length=2000)]
    reason: Annotated[PlainText, StringConstraints(max_length=1000)] | None = None


class NoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[PlainText, StringConstraints(max_length=1000)] | None = None


class NeedNoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Annotated[PlainText, StringConstraints(min_length=3, max_length=1000)]


class ApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    effective_date: date
    note: Annotated[PlainText, StringConstraints(max_length=1000)] | None = None


async def _case(db, case_id: int) -> PostSalesCase:
    case = await db.get(PostSalesCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Case not found")
    return case


async def _get(db, case_id: int, cid: int) -> ChangeRequest:
    cr = await db.get(ChangeRequest, cid, with_for_update=True)
    if cr is None or cr.case_id != case_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Change request not found")
    return cr


def _need(cr: ChangeRequest, *statuses: str, what: str) -> None:
    if cr.status not in statuses:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{cr.number} is {STATUSES[cr.status].lower()}: it can't be {what} now",
        )


def _audit(db, user, request, action: str, cr: ChangeRequest, **extra) -> None:
    log_audit(
        db,
        action=f"change_request.{action}",
        entity_type="postsales_case",
        entity_id=cr.case_id,
        actor=user,
        details={"number": cr.number, "kind": cr.kind, **extra},
        request=request,
    )


def why_not_decide(cr: ChangeRequest, user: User) -> str | None:
    if user.role not in DECIDERS:
        return "A CRM manager or admin approves"
    if cr.raised_by_id == user.id:
        return "You raised it, so someone else approves"
    if cr.verified_by_id == user.id:
        return "You verified it, so someone else approves"
    return None


async def state(db, case: PostSalesCase, user: User) -> dict:
    items = list(
        await db.scalars(
            select(ChangeRequest)
            .where(ChangeRequest.case_id == case.id)
            .order_by(ChangeRequest.id.desc())
        )
    )
    ids = {
        i
        for cr in items
        for i in (cr.raised_by_id, cr.verified_by_id, cr.decided_by_id, cr.applied_by_id)
        if i
    }
    names = (
        {u.id: u.full_name for u in await db.scalars(select(User).where(User.id.in_(ids)))}
        if ids
        else {}
    )
    today = mis.today()
    editor, doer = user.role in CASE_EDITORS, user.role in DOERS

    def row(cr: ChangeRequest) -> dict:
        blocker = why_not_decide(cr, user)
        return {
            "id": cr.id,
            "number": cr.number,
            "kind": cr.kind,
            "kind_label": KINDS.get(cr.kind, cr.kind),
            "auto": cr.kind in AUTO,
            "legal": cr.kind in LEGAL or cr.kind == "ownership",
            "old_value": cr.old_value,
            "new_value": cr.new_value,
            "reason": cr.reason,
            "channel": cr.channel,
            "raised_by": names.get(cr.raised_by_id)
            if cr.raised_by_id
            else f"Customer ({cr.raised_by_customer})",
            "created_at": cr.created_at,
            "status": cr.status,
            "status_label": STATUSES[cr.status],
            "verified_by": names.get(cr.verified_by_id),
            "verified_at": cr.verified_at,
            "decided_by": names.get(cr.decided_by_id),
            "decided_at": cr.decided_at,
            "decision_note": cr.decision_note,
            "effective_date": cr.effective_date,
            "applied_by": names.get(cr.applied_by_id)
            if cr.applied_by_id
            else ("CRM" if cr.applied_at else None),
            "applied_at": cr.applied_at,
            "applied_note": cr.applied_note,
            "documents": [{k: d[k] for k in ("id", "name", "by", "at")} for d in cr.documents],
            "history": cr.history,
            "can_upload": editor and cr.status in OPEN,
            "can_remove_docs": editor and cr.status == "submitted",
            "can_verify": editor and cr.status == "submitted" and bool(cr.documents),
            "can_decide": cr.status == "verified" and blocker is None,
            "decide_blocker": blocker if cr.status == "verified" else None,
            "can_reject": cr.status in ("submitted", "verified") and user.role in DECIDERS,
            "can_apply": doer
            and cr.status == "approved"
            and (cr.effective_date is None or cr.effective_date <= today),
            "can_withdraw": editor and cr.status in ("submitted", "verified"),
        }

    return {
        "items": [row(cr) for cr in items],
        "kinds": [
            {"key": k, "label": v, "auto": k in AUTO, "legal": k in LEGAL} for k, v in KINDS.items()
        ],
        "can_raise": editor,
        "open": sum(1 for cr in items if cr.status in OPEN),
        "today": today,
    }


@router.get("")
async def list_requests(case_id: int, user: Viewer, db: DbSession) -> dict:
    return await state(db, await _case(db, case_id), user)


async def create(
    db,
    case: PostSalesCase,
    kind: str,
    new_value: str,
    reason: str | None,
    *,
    user: User | None,
    customer: str | None,
) -> ChangeRequest:
    if kind not in KINDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose what should change")
    value = clean_value(kind, new_value)
    if kind in AUTO:
        if await db.scalar(
            select(ChangeRequest.id).where(
                ChangeRequest.case_id == case.id,
                ChangeRequest.kind == kind,
                ChangeRequest.status.in_(OPEN),
            )
        ):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"There's already an open request to change the {KINDS[kind].lower()}; finish or withdraw it first",
            )
        current = await svc.current_value(db, case.id, kind)
        if current and current.strip().lower() == value.lower():
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"That's already the {KINDS[kind].lower()}"
            )
    cr = ChangeRequest(
        case_id=case.id,
        kind=kind,
        new_value=value,
        reason=reason,
        old_value=await svc.current_value(db, case.id, kind),
        channel="staff" if user else "portal",
        raised_by_id=user.id if user else None,
        raised_by_customer=customer,
        status="submitted",
        documents=[],
        history=[],
    )
    db.add(cr)
    await db.flush()
    svc.event(cr, "raised", user.full_name if user else f"Customer ({customer})", reason)
    return cr


@router.post("", status_code=status.HTTP_201_CREATED)
async def raise_request(
    case_id: int, body: RaiseIn, request: Request, user: Editor, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    cr = await create(db, case, body.kind, body.new_value, body.reason, user=user, customer=None)
    _audit(db, user, request, "raised", cr)
    await db.commit()
    return await state(db, case, user)


@router.post("/{cid}/documents")
async def upload(
    case_id: int,
    cid: int,
    request: Request,
    user: Editor,
    db: DbSession,
    file: Annotated[UploadFile, File()],
) -> dict:
    case = await _case(db, case_id)
    cr = await _get(db, case_id, cid)
    _need(cr, *OPEN, what="given more documents")
    if len(cr.documents) >= 10:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "At most 10 documents per request"
        )
    try:
        stored, original, mime = await files.save_receipt(
            file, folder=FOLDER, max_mb=10, what="Documents"
        )
    except files.ReceiptError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    doc = {
        "id": uuid.uuid4().hex[:12],
        "stored": stored,
        "name": original,
        "mime": mime,
        "by": user.full_name,
        "at": datetime.now(UTC).isoformat(),
    }
    cr.documents = [*cr.documents, doc]
    svc.event(cr, "document added", user.full_name, original)
    _audit(db, user, request, "document_added", cr, file=original)
    await db.commit()
    return await state(db, case, user)


def _doc(cr: ChangeRequest, doc_id: str) -> dict:
    d = next((d for d in cr.documents if d["id"] == doc_id), None)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return d


@router.get("/{cid}/documents/{doc_id}")
async def download(
    case_id: int, cid: int, doc_id: str, request: Request, user: Viewer, db: DbSession
) -> FileResponse:
    cr = await db.get(ChangeRequest, cid)
    if cr is None or cr.case_id != case_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Change request not found")
    d = _doc(cr, doc_id)
    _audit(db, user, request, "document_viewed", cr, file=d["name"])
    await db.commit()
    return FileResponse(
        files.receipt_file(d["stored"], FOLDER),
        media_type=d["mime"],
        filename=d["name"],
        content_disposition_type="inline",
        headers={"Cache-Control": "private, no-store"},
    )


@router.delete("/{cid}/documents/{doc_id}")
async def remove_document(
    case_id: int, cid: int, doc_id: str, request: Request, user: Editor, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    cr = await _get(db, case_id, cid)
    _need(cr, "submitted", what="changed (it's been verified)")
    d = _doc(cr, doc_id)
    cr.documents = [x for x in cr.documents if x["id"] != doc_id]
    svc.event(cr, "document removed", user.full_name, d["name"])
    _audit(db, user, request, "document_removed", cr, file=d["name"])
    await db.commit()
    files.delete_receipt(d["stored"], FOLDER)
    return await state(db, case, user)


@router.post("/{cid}/verify")
async def verify(
    case_id: int, cid: int, body: NoteIn, request: Request, user: Editor, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    cr = await _get(db, case_id, cid)
    _need(cr, "submitted", what="verified")
    if not cr.documents:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Attach the supporting documents before verifying",
        )
    cr.status, cr.verified_by_id, cr.verified_at = "verified", user.id, datetime.now(UTC)
    svc.event(cr, "verified", user.full_name, body.note)
    _audit(db, user, request, "verified", cr)
    approvers = await db.scalars(
        select(User.id).where(
            User.is_active.is_(True),
            User.role == Role.crm_manager,
            User.id != user.id,
            User.id != (cr.raised_by_id or 0),
        )
    )
    for uid in approvers:
        notify(
            db,
            user_id=uid,
            type="change_request",
            title=f"{cr.number} to approve: {KINDS[cr.kind]}",
            body=case.booking.customer_name or case.booking.lead.name,
            link=f"/post-sales/{case.id}?tab=changes",
        )
    await db.commit()
    return await state(db, case, user)


@router.post("/{cid}/approve")
async def approve(
    case_id: int, cid: int, body: ApproveIn, request: Request, user: Decider, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    cr = await _get(db, case_id, cid)
    _need(cr, "verified", what="approved")
    if (why := why_not_decide(cr, user)) is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, why)
    if body.effective_date < cr.created_at.date() and cr.kind in AUTO:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "A contact change can't take effect before it was requested",
        )
    cr.status, cr.decided_by_id, cr.decided_at = "approved", user.id, datetime.now(UTC)
    cr.decision_note, cr.effective_date = body.note, body.effective_date
    svc.event(
        cr,
        "approved",
        user.full_name,
        f"Effective {body.effective_date:%d %b %Y}" + (f". {body.note}" if body.note else ""),
    )
    _audit(db, user, request, "approved", cr, effective_date=body.effective_date.isoformat())
    if cr.kind in AUTO and body.effective_date <= mis.today():
        await svc.apply_auto(db, cr, user.full_name, user.id)
        _audit(db, user, request, "applied", cr)
    await db.commit()
    return await state(db, case, user)


@router.post("/{cid}/reject")
async def reject(
    case_id: int, cid: int, body: NeedNoteIn, request: Request, user: Decider, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    cr = await _get(db, case_id, cid)
    _need(cr, "submitted", "verified", what="rejected")
    cr.status, cr.decided_by_id, cr.decided_at, cr.decision_note = (
        "rejected",
        user.id,
        datetime.now(UTC),
        body.note,
    )
    svc.event(cr, "rejected", user.full_name, body.note)
    _audit(db, user, request, "rejected", cr)
    await db.commit()
    return await state(db, case, user)


@router.post("/{cid}/apply")
async def apply(
    case_id: int, cid: int, body: NoteIn, request: Request, user: Doer, db: DbSession
) -> dict:
    """Contact changes: write them now (from the effective date). Others: record what was done."""
    case = await _case(db, case_id)
    cr = await _get(db, case_id, cid)
    _need(cr, "approved", what="completed")
    if cr.effective_date and cr.effective_date > mis.today():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"This takes effect on {cr.effective_date:%d %b %Y}",
        )
    if cr.kind in AUTO:
        await svc.apply_auto(db, cr, user.full_name, user.id)
    else:
        if not body.note or len(body.note.strip()) < 3:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Say what was done (for example, the supplementary agreement or deed and its date)",
            )
        cr.status, cr.applied_by_id, cr.applied_at, cr.applied_note = (
            "applied",
            user.id,
            datetime.now(UTC),
            body.note,
        )
        svc.event(cr, "completed", user.full_name, body.note)
    _audit(db, user, request, "applied", cr)
    await db.commit()
    return await state(db, case, user)


@router.post("/{cid}/withdraw")
async def withdraw(
    case_id: int, cid: int, body: NeedNoteIn, request: Request, user: Editor, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    cr = await _get(db, case_id, cid)
    _need(cr, "submitted", "verified", what="withdrawn")
    cr.status = "withdrawn"
    svc.event(cr, "withdrawn", user.full_name, body.note)
    _audit(db, user, request, "withdrawn", cr)
    await db.commit()
    return await state(db, case, user)
