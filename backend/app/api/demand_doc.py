"""The demand letter in the company's format (Demand & Tax Invoice) as a Word document, one per demand.

Made automatically when the demand is approved, and made again (as of that day) when it is sent unless staff have
edited it in the Word editor; each save is a new version with its PDF. The demand email carries the PDF, together
with the architect's certificate(s), as one attachment. Like the agreement, the editor fetches and saves the file
server to server through signed links (/api/demand-doc-files)."""

import asyncio
import hashlib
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
from app.core.config import get_settings
from app.core.deps import DbSession, require_role
from app.models.demand import Demand, DemandStatus
from app.models.demand_doc import DemandDoc
from app.models.postsales import PostSalesCase
from app.models.user import LEDGER_VIEWERS, Role, User
from app.services import demand_doc as svc
from app.services.audit import log_audit

router = APIRouter(prefix="/post-sales/cases/{case_id}/demands/{did}/doc", tags=["demand letter"])
files_router = APIRouter(prefix="/demand-doc-files", tags=["demand letter"])
Viewer = Annotated[User, Depends(require_role(*LEDGER_VIEWERS))]
EDITORS = (Role.admin, Role.crm_manager, Role.postsales_exec, Role.finance, Role.finance_approver)
DOCX = agr.DOCX


class CreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    replace: bool = False
    # an issued demand: fill the letter again with the interest on delayed payment till today
    as_of_today: bool = False


def code(d: Demand) -> str:
    return f"DMD-{d.id:05d}"


def file_name(d: Demand, doc: DemandDoc) -> str:
    return f"Demand {code(d)} v{doc.version}.docx"


async def versions(db, did: int) -> list[DemandDoc]:
    return list(
        await db.scalars(
            select(DemandDoc).where(DemandDoc.demand_id == did).order_by(DemandDoc.version.desc())
        )
    )


async def _load(db, case_id: int, did: int) -> tuple[PostSalesCase, Demand]:
    case = await db.get(PostSalesCase, case_id)
    d = await db.get(Demand, did)
    if case is None or d is None or d.case_id != case.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demand not found")
    return case, d


def _url(doc: DemandDoc, purpose: str, path: str = "") -> str:
    base = get_settings().crm_internal_url.rstrip("/")
    return f"{base}/api/demand-doc-files/{doc.id}{path}?t={agr.signed(doc.id, purpose)}"


async def convert(doc: DemandDoc) -> bytes:
    """Word -> PDF with the ONLYOFFICE conversion service. Replaced in tests."""
    s = get_settings()
    payload = {
        "async": False,
        "filetype": "docx",
        "outputtype": "pdf",
        "key": f"{doc.doc_key}-pdf",
        "title": f"demand-v{doc.version}.docx",
        "url": _url(doc, "dfile"),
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


async def make_pdf(doc: DemandDoc) -> None:
    if agr.editor_problem():
        doc.pdf_error = "The PDF is made by the Word editor, which isn't set up on the server yet"
        return
    try:
        data = await convert(doc)
        if not data.startswith(b"%PDF"):
            raise RuntimeError("the editor didn't return a PDF")
        doc.pdf_path, doc.pdf_error = svc.store(data, "pdf"), None
    except Exception as exc:  # noqa: BLE001 - kept on the version and shown, with a retry
        doc.pdf_error = f"The PDF couldn't be made ({type(exc).__name__}: {exc})"[:300]


async def _new_version(
    db, d: Demand, data: bytes, source: str, by: int | None, as_of=None
) -> DemandDoc:
    n = (
        await db.scalar(select(func.max(DemandDoc.version)).where(DemandDoc.demand_id == d.id))
    ) or 0
    doc = DemandDoc(
        demand_id=d.id,
        case_id=d.case_id,
        version=n + 1,
        source=source,
        file_path=svc.store(data),
        doc_key=uuid.uuid4().hex,
        created_by_id=by,
        as_of=as_of,
    )
    db.add(doc)
    await db.flush()
    return doc


async def generate(
    db, case: PostSalesCase, d: Demand, by: int | None, as_of, due_on=None, source="template"
) -> DemandDoc | None:
    """Fill the company's demand format for this demand (a new version) and make its PDF."""
    tpl = svc.template_for(case.booking.project.name)
    if tpl is None:
        return None
    ctx = await svc.context(db, case, d, as_of, due_on)
    doc = await _new_version(
        db, d, await asyncio.to_thread(agr.svc.render, tpl, ctx), source, by, as_of
    )
    await db.commit()  # visible before the PDF is made (the editor fetches it by its link)
    await make_pdf(doc)
    return doc


async def for_sending(
    db, case: PostSalesCase, d: Demand, by: int | None, as_of, due_on
) -> DemandDoc | None:
    """The letter that goes out: filled again as of today, unless staff edited it in the Word editor."""
    vs = await versions(db, d.id)
    if vs and vs[0].source == "edited":
        if not vs[0].pdf_path:
            await make_pdf(vs[0])
        return vs[0]
    return await generate(db, case, d, by, as_of, due_on)


async def state(db, case: PostSalesCase, d: Demand, user: User) -> dict:
    vs = await versions(db, d.id)
    ids = [x for v in vs for x in (v.created_by_id, v.sent_by_id) if x]
    names = (
        {u.id: u.full_name for u in await db.scalars(select(User).where(User.id.in_(ids)))}
        if ids
        else {}
    )
    base = f"/api/post-sales/cases/{case.id}/demands/{d.id}/doc"
    live = d.status != DemandStatus.cancelled
    return {
        "demand_no": code(d),
        "status": d.status.value,
        "template_available": svc.template_for(case.booking.project.name) is not None,
        "editor_problem": agr.editor_problem(),
        "can_edit": user.role in EDITORS and live,
        "issued": d.status == DemandStatus.issued,
        "versions": [
            {
                "id": v.id,
                "version": v.version,
                "source": v.source,
                "as_of": v.as_of,
                "created_at": v.created_at,
                "by": names.get(v.created_by_id),
                "sent_at": v.sent_at,
                "sent_to": v.sent_to,
                "sent_by": names.get(v.sent_by_id),
                "url": f"{base}/{v.id}/download",
                "pdf_url": f"{base}/{v.id}/pdf" if v.pdf_path else None,
                "pdf_error": v.pdf_error,
            }
            for v in vs
        ],
    }


def _editor(user: User) -> None:
    if user.role not in EDITORS:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Finance, post-sales or CRM managers prepare demand letters"
        )


@router.get("")
async def get_doc(case_id: int, did: int, user: Viewer, db: DbSession) -> dict:
    case, d = await _load(db, case_id, did)
    return await state(db, case, d, user)


@router.post("/create")
async def create(
    case_id: int, did: int, body: CreateIn, request: Request, user: Viewer, db: DbSession
) -> dict:
    """Fill the company's demand format for this demand (again, with replace)."""
    _editor(user)
    case, d = await _load(db, case_id, did)
    if d.status == DemandStatus.cancelled:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "This demand was cancelled")
    if await versions(db, d.id) and not body.replace:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The letter already exists: open it, or fill the format again"
        )
    from app.api.demands import today

    issued = d.status == DemandStatus.issued
    if body.as_of_today and not issued:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Only a demand already sent can be updated with today's interest",
        )
    # An issued letter is filled as of the day it was sent, unless it's being updated with the interest
    # on delayed payment till today (a new version; the one sent stays as it was).
    as_of = today() if body.as_of_today or not (issued and d.issued_at) else d.issued_at.date()
    doc = await generate(
        db,
        case,
        d,
        user.id,
        as_of,
        d.due_date if issued else None,
        "interest" if body.as_of_today else "template",
    )
    if doc is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "There's no demand format yet")
    log_audit(
        db,
        action="demand_doc.created",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"demand": code(d), "version": doc.version, "as_of": as_of.isoformat()},
        request=request,
    )
    await db.commit()
    return await state(db, case, d, user)


async def email_interest_letter(
    db, case: PostSalesCase, d: Demand, doc: DemandDoc, by: int | None
) -> int | None:
    """Email a letter version updated with interest (its PDF) to the customer. Returns the interest it shows,
    or None when nothing was sent (already sent, or no email address)."""
    from app.models.ledger import Ledger
    from app.services import comms, demand_interest
    from app.services import demands as dsvc

    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case.id))
    own = set(dsvc.stages_of(d))
    b = await demand_interest.block(db, case, ledger, d.stage_seq, doc.as_of, own)
    interest = demand_interest.rupees(demand_interest.for_stages(b, max(own), own))
    sent = await comms.emit(
        db,
        "demand_interest_update",
        case,
        {
            "demand_no": code(d),
            "stage": d.stage_name,
            "as_of": doc.as_of.strftime("%d %b %Y"),
            "interest": f"{interest:,}",
        },
        f"{d.id}:doc{doc.id}",
        attachment=dsvc.demand_attachment(code(d), svc.path_of(doc.pdf_path), []),
    )
    if not sent:
        return None
    doc.sent_at, doc.sent_to, doc.sent_by_id = datetime.now(UTC), sent[0].recipient, by
    return interest


@router.post("/{doc_id}/send")
async def send(
    case_id: int, did: int, doc_id: int, request: Request, user: Viewer, db: DbSession
) -> dict:
    """Email an issued demand's letter, updated with the interest on delayed payment till its date, to the
    customer (the PDF of that version). The letter sent first stays as it was."""
    _editor(user)
    case, d = await _load(db, case_id, did)
    if d.status != DemandStatus.issued:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only a demand already sent can be sent again"
        )
    doc = await db.get(DemandDoc, doc_id)
    if doc is None or doc.demand_id != d.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Letter version not found")
    if doc.source != "interest":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Send a version updated with today's interest (Update with today's interest)",
        )
    if not doc.pdf_path:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The PDF of this version isn't ready ({doc.pdf_error or 'not made yet'}). Click Make PDF first.",
        )
    interest = await email_interest_letter(db, case, d, doc, user.id)
    if interest is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Not sent: this version was already sent, or the customer has no email address",
        )
    log_audit(
        db,
        action="demand_doc.sent",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"demand": code(d), "version": doc.version, "interest": interest},
        request=request,
    )
    await db.commit()
    return {
        **await state(db, case, d, user),
        "message": f"Sent to the customer: {code(d)} with interest of Rs {interest:,}",
    }


@router.get("/editor")
async def editor(case_id: int, did: int, user: Viewer, db: DbSession) -> dict:
    problem = agr.editor_problem()
    if problem:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, problem)
    case, d = await _load(db, case_id, did)
    vs = await versions(db, d.id)
    if not vs:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Create the letter first")
    doc = vs[0]
    s = get_settings()
    edit = user.role in EDITORS and d.status != DemandStatus.cancelled
    config = {
        "document": {
            "fileType": "docx",
            "key": doc.doc_key,
            "title": file_name(d, doc),
            "url": _url(doc, "dfile"),
            "permissions": {"edit": edit, "download": True, "print": True, "comment": edit},
        },
        "documentType": "word",
        "editorConfig": {
            "callbackUrl": _url(doc, "dcb", "/callback"),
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
        "version": doc.version,
    }


@router.post("/save")
async def save(case_id: int, did: int, user: Viewer, db: DbSession) -> dict:
    _editor(user)
    problem = agr.editor_problem()
    if problem:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, problem)
    case, d = await _load(db, case_id, did)
    vs = await versions(db, d.id)
    if not vs:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Create the letter first")
    try:
        res = await agr.command({"c": "forcesave", "key": vs[0].doc_key, "userdata": str(user.id)})
    except (httpx.HTTPError, ValueError):
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "The Word editor couldn't be reached"
        ) from None
    err = res.get("error", 1)
    if err == 4:
        return {**await state(db, case, d, user), "message": "No changes since the last save"}
    if err != 0:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"The Word editor didn't save (error {err}). Is the document still open?",
        )
    return {**await state(db, case, d, user), "message": "Saving…"}


async def _doc(db, case_id: int, did: int, doc_id: int) -> tuple[PostSalesCase, Demand, DemandDoc]:
    case, d = await _load(db, case_id, did)
    doc = await db.get(DemandDoc, doc_id)
    if doc is None or doc.demand_id != d.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return case, d, doc


@router.get("/{doc_id}/download")
async def download(
    case_id: int, did: int, doc_id: int, user: Viewer, db: DbSession
) -> FileResponse:
    _, d, doc = await _doc(db, case_id, did, doc_id)
    return FileResponse(
        svc.path_of(doc.file_path),
        media_type=DOCX,
        headers={
            "Content-Disposition": f'attachment; filename="{file_name(d, doc)}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/{doc_id}/pdf")
async def remake_pdf(case_id: int, did: int, doc_id: int, user: Viewer, db: DbSession) -> dict:
    _editor(user)
    case, d, doc = await _doc(db, case_id, did, doc_id)
    await make_pdf(doc)
    await db.commit()
    return {
        **await state(db, case, d, user),
        "message": doc.pdf_error or f"PDF ready for version {doc.version}",
    }


@router.get("/{doc_id}/pdf")
async def download_pdf(
    case_id: int, did: int, doc_id: int, user: Viewer, db: DbSession
) -> FileResponse:
    _, d, doc = await _doc(db, case_id, did, doc_id)
    if not doc.pdf_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return FileResponse(
        svc.path_of(doc.pdf_path),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{file_name(d, doc)[:-5]}.pdf"',
            "Cache-Control": "no-store",
        },
    )


# ------------------------------------------------------------------ called by the ONLYOFFICE server, not by browsers
@files_router.get("/{doc_id}")
async def editor_file(doc_id: int, t: str, db: DbSession) -> FileResponse:
    agr.check(doc_id, "dfile", t)
    doc = await db.get(DemandDoc, doc_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return FileResponse(svc.path_of(doc.file_path), media_type=DOCX)


@files_router.post("/{doc_id}/callback")
async def editor_callback(doc_id: int, t: str, request: Request, db: DbSession) -> dict:
    """ONLYOFFICE reports a save (2: closed with changes; 6: the Save button). Each save is a new version."""
    agr.check(doc_id, "dcb", t)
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
    doc = await db.get(DemandDoc, doc_id)
    if doc is None:
        return {"error": 1}
    d = await db.get(Demand, doc.demand_id)
    data = await agr.fetch(body["url"])
    latest = (await versions(db, d.id))[0]
    if (
        hashlib.sha256(data).digest()
        == hashlib.sha256(svc.path_of(latest.file_path).read_bytes()).digest()
    ):
        return {"error": 0}
    users = body.get("users") or []
    by = int(users[0]) if users and str(users[0]).isdigit() else None
    v = await _new_version(db, d, data, "edited", by)
    await db.commit()
    await make_pdf(v)
    log_audit(
        db,
        action="demand_doc.saved",
        entity_type="postsales_case",
        entity_id=d.case_id,
        details={"demand": code(d), "version": v.version},
    )
    await db.commit()
    return {"error": 0}
