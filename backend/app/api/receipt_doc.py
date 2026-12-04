"""A payment receipt as a Word document (Receipts tab): fill the receipt format for a confirmed receipt, review and
edit it in the ONLYOFFICE Word editor (every save is a new version, with its PDF), then email the PDF to the customer.

Like the agreement, the editor fetches and saves the file server to server through signed, time-limited links
(/api/receipt-doc-files), never with anyone's login."""

import asyncio
import hashlib
import time
import uuid
from datetime import UTC, datetime
from typing import Annotated

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.api import agreement_doc as agr
from app.api.payments import rno
from app.core.config import get_settings
from app.core.deps import DbSession, require_role
from app.models.comms import CommTemplate
from app.models.payment import Receipt, ReceiptStatus
from app.models.postsales import PostSalesCase
from app.models.receipt_doc import ReceiptDoc
from app.models.user import LEDGER_VIEWERS, Role, User
from app.services import comms
from app.services import postsales as cases
from app.services import receipt_doc as svc
from app.services.audit import log_audit

router = APIRouter(
    prefix="/post-sales/cases/{case_id}/receipts/{rid}/doc", tags=["receipt document"]
)
files_router = APIRouter(prefix="/receipt-doc-files", tags=["receipt document"])
Viewer = Annotated[User, Depends(require_role(*LEDGER_VIEWERS))]
EDITORS = (Role.admin, Role.crm_manager, Role.postsales_exec, Role.finance, Role.finance_approver)
DOCX = agr.DOCX
EVENT = "receipt_sent"


class CreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    replace: bool = False  # fill the format again (a new version; earlier ones are kept)


async def _load(db, case_id: int, rid: int) -> tuple[PostSalesCase, Receipt]:
    case = await db.get(PostSalesCase, case_id)
    r = await db.get(Receipt, rid)
    if case is None or r is None or r.case_id != case.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Receipt not found")
    return case, r


async def _versions(db, rid: int) -> list[ReceiptDoc]:
    return list(
        await db.scalars(
            select(ReceiptDoc)
            .where(ReceiptDoc.receipt_id == rid)
            .order_by(ReceiptDoc.version.desc())
        )
    )


def _editor(user: User) -> None:
    if user.role not in EDITORS:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Finance, post-sales or CRM managers prepare receipts"
        )


def file_name(r: Receipt, d: ReceiptDoc) -> str:
    return f"Receipt {rno(r)} v{d.version}.docx"


async def state(db, case: PostSalesCase, r: Receipt, user: User) -> dict:
    versions = await _versions(db, r.id)
    ids = [x for d in versions for x in (d.created_by_id, d.sent_by_id) if x]
    names = (
        {u.id: u.full_name for u in await db.scalars(select(User).where(User.id.in_(ids)))}
        if ids
        else {}
    )
    base = f"/api/post-sales/cases/{case.id}/receipts/{r.id}/doc"
    confirmed = r.status == ReceiptStatus.confirmed
    return {
        "receipt_no": rno(r),
        "confirmed": confirmed,
        "template_available": svc.template_for(case.booking.project.name) is not None,
        "editor_problem": agr.editor_problem(),
        "can_edit": user.role in EDITORS and confirmed,
        "can_send": user.role in EDITORS
        and confirmed
        and bool(versions)
        and bool(versions[0].pdf_path),
        "versions": [
            {
                "id": d.id,
                "version": d.version,
                "source": d.source,
                "created_at": d.created_at,
                "by": names.get(d.created_by_id),
                "sent_at": d.sent_at,
                "sent_to": d.sent_to,
                "sent_by": names.get(d.sent_by_id),
                "url": f"{base}/{d.id}/download",
                "pdf_url": f"{base}/{d.id}/pdf" if d.pdf_path else None,
                "pdf_error": d.pdf_error,
            }
            for d in versions
        ],
    }


async def _new_version(db, r: Receipt, data: bytes, source: str, by: int | None) -> ReceiptDoc:
    n = (
        await db.scalar(select(func.max(ReceiptDoc.version)).where(ReceiptDoc.receipt_id == r.id))
    ) or 0
    d = ReceiptDoc(
        receipt_id=r.id,
        case_id=r.case_id,
        version=n + 1,
        source=source,
        file_path=svc.store(data),
        doc_key=uuid.uuid4().hex,
        created_by_id=by,
    )
    db.add(d)
    await db.flush()
    return d


def _url(d: ReceiptDoc, purpose: str, path: str = "") -> str:
    base = get_settings().crm_internal_url.rstrip("/")
    return f"{base}/api/receipt-doc-files/{d.id}{path}?t={agr.signed(d.id, purpose)}"


async def convert(d: ReceiptDoc) -> bytes:
    """Word -> PDF with the ONLYOFFICE conversion service. Replaced in tests."""
    s = get_settings()
    payload = {
        "async": False,
        "filetype": "docx",
        "outputtype": "pdf",
        "key": f"{d.doc_key}-pdf",
        "title": f"receipt-v{d.version}.docx",
        "url": _url(d, "rfile"),
    }
    body = {**payload, "token": jwt.encode(payload, s.onlyoffice_jwt_secret, algorithm="HS256")}
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.post(
            f"{(s.onlyoffice_internal_url or s.onlyoffice_url).rstrip('/')}/ConvertService.ashx",
            json=body,
            headers={"Accept": "application/json"},
        )
        out = r.json()
    if out.get("error") or not out.get("endConvert") or not out.get("fileUrl"):
        raise RuntimeError(f"conversion error {out.get('error', 'unknown')}")
    return await agr.fetch(out["fileUrl"])


async def make_pdf(d: ReceiptDoc) -> None:
    if agr.editor_problem():
        d.pdf_error = "The PDF is made by the Word editor, which isn't set up on the server yet"
        return
    try:
        data = await convert(d)
        if not data.startswith(b"%PDF"):
            raise RuntimeError("the editor didn't return a PDF")
        d.pdf_path, d.pdf_error = svc.store(data, "pdf"), None
    except Exception as exc:  # noqa: BLE001 - kept on the version and shown, with a retry
        d.pdf_error = f"The PDF couldn't be made ({type(exc).__name__}: {exc})"[:300]


@router.get("")
async def get_doc(case_id: int, rid: int, user: Viewer, db: DbSession) -> dict:
    case, r = await _load(db, case_id, rid)
    return await state(db, case, r, user)


@router.post("/create")
async def create(
    case_id: int, rid: int, body: CreateIn, request: Request, user: Viewer, db: DbSession
) -> dict:
    """Fill the receipt format with this payment."""
    _editor(user)
    case, r = await _load(db, case_id, rid)
    if r.status != ReceiptStatus.confirmed:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "A receipt document is made once the payment is confirmed",
        )
    tpl = svc.template_for(case.booking.project.name)
    if tpl is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "There's no receipt format yet")
    if await _versions(db, r.id) and not body.replace:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "A receipt document already exists: open it, or fill the format again",
        )
    ctx = await svc.context(db, case, r, rno(r))
    d = await _new_version(
        db, r, await asyncio.to_thread(agr.svc.render, tpl, ctx), "template", user.id
    )
    await make_pdf(d)
    cases.event(db, case, "receipt_doc_created", user, {"receipt": rno(r), "version": d.version})
    log_audit(
        db,
        action="receipt_doc.created",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"receipt": rno(r), "version": d.version},
        request=request,
    )
    await db.commit()
    return await state(db, case, r, user)


@router.get("/editor")
async def editor(case_id: int, rid: int, user: Viewer, db: DbSession) -> dict:
    """The Word editor's settings for the latest version (signed for ONLYOFFICE)."""
    problem = agr.editor_problem()
    if problem:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, problem)
    case, r = await _load(db, case_id, rid)
    versions = await _versions(db, r.id)
    if not versions:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Create the receipt document first"
        )
    d = versions[0]
    s = get_settings()
    edit = user.role in EDITORS and r.status == ReceiptStatus.confirmed
    config = {
        "document": {
            "fileType": "docx",
            "key": d.doc_key,
            "title": file_name(r, d),
            "url": _url(d, "rfile"),
            "permissions": {"edit": edit, "download": True, "print": True, "comment": edit},
        },
        "documentType": "word",
        "editorConfig": {
            "callbackUrl": _url(d, "rcb", "/callback"),
            "lang": "en",
            "mode": "edit" if edit else "view",
            "user": {"id": str(user.id), "name": user.full_name},
            "customization": {"forcesave": True, "autosave": True, "compactHeader": True},
        },
    }
    config["token"] = jwt.encode(config, s.onlyoffice_jwt_secret, algorithm="HS256")
    return {
        "config": config,
        "api_js": f"{s.onlyoffice_url.rstrip('/')}/web-apps/apps/api/documents/api.js",
        "version": d.version,
    }


@router.post("/save")
async def save(case_id: int, rid: int, user: Viewer, db: DbSession) -> dict:
    """Ask the editor to save now; the saved file arrives as a new version within a few seconds."""
    _editor(user)
    problem = agr.editor_problem()
    if problem:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, problem)
    case, r = await _load(db, case_id, rid)
    versions = await _versions(db, r.id)
    if not versions:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Create the receipt document first"
        )
    try:
        res = await agr.command(
            {"c": "forcesave", "key": versions[0].doc_key, "userdata": str(user.id)}
        )
    except (httpx.HTTPError, ValueError):
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "The Word editor couldn't be reached"
        ) from None
    err = res.get("error", 1)
    if err == 4:
        return {**await state(db, case, r, user), "message": "No changes since the last save"}
    if err != 0:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"The Word editor didn't save (error {err}). Is the document still open?",
        )
    return {**await state(db, case, r, user), "message": "Saving…"}


async def _doc(
    db, case_id: int, rid: int, doc_id: int
) -> tuple[PostSalesCase, Receipt, ReceiptDoc]:
    case, r = await _load(db, case_id, rid)
    d = await db.get(ReceiptDoc, doc_id)
    if d is None or d.receipt_id != r.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return case, r, d


@router.get("/{doc_id}/download")
async def download(
    case_id: int, rid: int, doc_id: int, request: Request, user: Viewer, db: DbSession
) -> FileResponse:
    case, r, d = await _doc(db, case_id, rid, doc_id)
    log_audit(
        db,
        action="receipt_doc.downloaded",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"receipt": rno(r), "version": d.version},
        request=request,
    )
    await db.commit()
    return FileResponse(
        svc.path_of(d.file_path),
        media_type=DOCX,
        headers={
            "Content-Disposition": f'attachment; filename="{file_name(r, d)}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/{doc_id}/pdf")
async def remake_pdf(case_id: int, rid: int, doc_id: int, user: Viewer, db: DbSession) -> dict:
    _editor(user)
    case, r, d = await _doc(db, case_id, rid, doc_id)
    await make_pdf(d)
    await db.commit()
    return {
        **await state(db, case, r, user),
        "message": d.pdf_error or f"PDF ready for version {d.version}",
    }


@router.get("/{doc_id}/pdf")
async def download_pdf(
    case_id: int, rid: int, doc_id: int, request: Request, user: Viewer, db: DbSession
) -> FileResponse:
    case, r, d = await _doc(db, case_id, rid, doc_id)
    if not d.pdf_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    log_audit(
        db,
        action="receipt_doc.pdf_downloaded",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"receipt": rno(r), "version": d.version},
        request=request,
    )
    await db.commit()
    return FileResponse(
        svc.path_of(d.pdf_path),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{file_name(r, d)[:-5]}.pdf"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/send")
async def send(case_id: int, rid: int, request: Request, user: Viewer, db: DbSession) -> dict:
    """Email the latest version to the customer as a PDF (the Word file stays internal)."""
    _editor(user)
    case, r = await _load(db, case_id, rid)
    if r.status != ReceiptStatus.confirmed:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only a confirmed payment's receipt can be sent"
        )
    versions = await _versions(db, r.id)
    if not versions:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Create the receipt document first"
        )
    if not await db.scalar(
        select(CommTemplate.id).where(
            CommTemplate.event == EVENT, CommTemplate.status == "approved"
        )
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Approve the “{comms.EVENTS[EVENT]['label']}” email template under Communications first",
        )
    d = versions[0]
    if not d.pdf_path:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The PDF of the latest version isn't ready yet: click “Make PDF”, then send",
        )
    msgs = await comms.emit(
        db,
        EVENT,
        case,
        {
            "receipt_no": rno(r),
            "amount": comms.money(r.amount),
            "received_on": r.received_on.strftime("%d %b %Y"),
        },
        f"{d.id}:{int(time.time())}",
        attachment=(f"{svc.FOLDER}/{d.pdf_path}", file_name(r, d)[:-5] + ".pdf"),
    )
    m = next((x for x in msgs if x.channel == "email"), None)
    if m is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The email couldn't be prepared")
    if m.status == "skipped":
        await db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Not sent: {m.reason}")
    d.sent_at, d.sent_to, d.sent_by_id, d.message_id = datetime.now(UTC), m.recipient, user.id, m.id
    cases.event(
        db,
        case,
        "receipt_doc_sent",
        user,
        {"receipt": rno(r), "version": d.version, "to": m.recipient},
    )
    log_audit(
        db,
        action="receipt_doc.sent",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"receipt": rno(r), "version": d.version, "to": m.recipient},
        request=request,
    )
    await db.commit()
    return {
        **await state(db, case, r, user),
        "message": f"Receipt {rno(r)} queued for {m.recipient}",
    }


# ------------------------------------------------------------------ called by the ONLYOFFICE server, not by browsers
@files_router.get("/{doc_id}")
async def editor_file(doc_id: int, t: str, db: DbSession) -> FileResponse:
    agr.check(doc_id, "rfile", t)
    d = await db.get(ReceiptDoc, doc_id)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return FileResponse(svc.path_of(d.file_path), media_type=DOCX)


@files_router.post("/{doc_id}/callback")
async def editor_callback(doc_id: int, t: str, request: Request, db: DbSession) -> dict:
    """ONLYOFFICE reports a save (status 2: closed with changes; 6: saved with the Save button). Each save is a new version."""
    agr.check(doc_id, "rcb", t)
    body = await request.json()
    try:
        body = jwt.decode(
            body.get("token", ""), get_settings().onlyoffice_jwt_secret, algorithms=["HS256"]
        )
        body = body.get("payload", body)
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid signature") from None
    if body.get("status") not in (2, 6) or not body.get("url"):
        return {"error": 0}
    d = await db.get(ReceiptDoc, doc_id)
    if d is None:
        return {"error": 1}
    r = await db.get(Receipt, d.receipt_id)
    data = await agr.fetch(body["url"])
    latest = (await _versions(db, r.id))[0]
    if (
        hashlib.sha256(data).digest()
        == hashlib.sha256(svc.path_of(latest.file_path).read_bytes()).digest()
    ):
        return {"error": 0}  # nothing changed
    users = body.get("users") or []
    by = int(users[0]) if users and str(users[0]).isdigit() else None
    v = await _new_version(db, r, data, "edited", by)
    await db.commit()  # visible before the PDF is made (the editor fetches it by its link)
    await make_pdf(v)
    log_audit(
        db,
        action="receipt_doc.saved",
        entity_type="postsales_case",
        entity_id=r.case_id,
        details={"receipt": rno(r), "version": v.version, "editor_status": body.get("status")},
    )
    await db.commit()
    return {"error": 0}
