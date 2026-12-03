"""The agreement as a Word document (Agreement tab): create it from the project's template, edit it in the ONLYOFFICE
Word editor, save (every save is a new version) and send it to the customer's email.

The editor fetches and saves the file server to server, through signed, time-limited links (/api/agreement-doc-files),
never with anyone's login; every editor request is signed with ONLYOFFICE_JWT_SECRET."""

import asyncio
import hashlib
import hmac
import time
import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Annotated

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.deps import DbSession, require_role
from app.models.agreement_doc import AgreementDoc
from app.models.comms import CommTemplate
from app.models.postsales import PostSalesCase
from app.models.user import POSTSALES_ROLES, Role, User
from app.services import agreement_doc as svc
from app.services import comms
from app.services import postsales as cases
from app.services.audit import log_audit

router = APIRouter(prefix="/post-sales/cases/{case_id}/agreement-doc", tags=["agreement document"])
files_router = APIRouter(prefix="/agreement-doc-files", tags=["agreement document"])
Viewer = Annotated[User, Depends(require_role(*POSTSALES_ROLES))]
EDITORS = (Role.admin, Role.crm_manager, Role.postsales_exec, Role.legal)
IST = timezone(timedelta(hours=5, minutes=30))
LINK_SECONDS = 6 * 3600
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class CreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    replace: bool = False  # start again from the template (a new version; earlier ones are kept)


def _sign(doc_id: int, purpose: str, exp: int) -> str:
    return hmac.new(
        get_settings().secret_key.encode(), f"{doc_id}:{purpose}:{exp}".encode(), hashlib.sha256
    ).hexdigest()


def signed(doc_id: int, purpose: str) -> str:
    exp = int(time.time()) + LINK_SECONDS
    return f"{exp}.{_sign(doc_id, purpose, exp)}"


def check(doc_id: int, purpose: str, t: str) -> None:
    try:
        exp_s, sig = t.split(".", 1)
        exp = int(exp_s)
    except ValueError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid link") from None
    if exp < time.time() or not hmac.compare_digest(sig, _sign(doc_id, purpose, exp)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid or expired link")


def editor_problem() -> str | None:
    s = get_settings()
    if not (s.onlyoffice_url and s.onlyoffice_jwt_secret and s.crm_internal_url):
        return "The Word editor isn't set up on the server yet (ONLYOFFICE settings)"
    return None


async def _case(db: DbSession, case_id: int) -> PostSalesCase:
    case = await db.get(PostSalesCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Case not found")
    return case


async def _versions(db, case_id: int) -> list[AgreementDoc]:
    return list(
        await db.scalars(
            select(AgreementDoc)
            .where(AgreementDoc.case_id == case_id)
            .order_by(AgreementDoc.version.desc())
        )
    )


async def convert(d: AgreementDoc) -> bytes:
    """Word -> PDF with the ONLYOFFICE conversion service (it fetches the file through a signed link). Replaced in tests."""
    s = get_settings()
    payload = {
        "async": False,
        "filetype": "docx",
        "outputtype": "pdf",
        "key": f"{d.doc_key}-pdf",
        "title": f"agreement-v{d.version}.docx",
        "url": f"{s.crm_internal_url.rstrip('/')}/api/agreement-doc-files/{d.id}?t={signed(d.id, 'file')}",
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
    return await fetch(out["fileUrl"])


async def make_pdf(d: AgreementDoc) -> None:
    """Create this version's PDF (what the customer receives). On failure the reason is kept and it can be retried."""
    if editor_problem():
        d.pdf_error = "The PDF is made by the Word editor, which isn't set up on the server yet"
        return
    try:
        data = await convert(d)
        if not data.startswith(b"%PDF"):
            raise RuntimeError("the editor didn't return a PDF")
        d.pdf_path, d.pdf_error = svc.store(data, "pdf"), None
    except Exception as exc:  # noqa: BLE001 - kept on the version and shown, with a retry
        d.pdf_error = f"The PDF couldn't be made ({type(exc).__name__}: {exc})"[:300]


def file_name(case: PostSalesCase, d: AgreementDoc) -> str:
    return f"Agreement {cases.code(case)} {case.booking.unit.unit_no} v{d.version}.docx"


async def state(db, case: PostSalesCase, user: User) -> dict:
    versions = await _versions(db, case.id)
    ids = [x for d in versions for x in (d.created_by_id, d.sent_by_id) if x]
    names = (
        {u.id: u.full_name for u in await db.scalars(select(User).where(User.id.in_(ids)))}
        if ids
        else {}
    )
    tpl = svc.template_for(case.booking.project.name)
    return {
        "template_available": tpl is not None,
        "editor_problem": editor_problem(),
        "can_edit": user.role in EDITORS,
        "can_send": user.role in EDITORS and bool(versions) and bool(versions[0].pdf_path),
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
                "url": f"/api/post-sales/cases/{case.id}/agreement-doc/{d.id}/download",
                "pdf_url": f"/api/post-sales/cases/{case.id}/agreement-doc/{d.id}/pdf"
                if d.pdf_path
                else None,
                "pdf_error": d.pdf_error,
            }
            for d in versions
        ],
    }


async def _new_version(
    db, case: PostSalesCase, data: bytes, source: str, by: int | None
) -> AgreementDoc:
    n = (
        await db.scalar(
            select(func.max(AgreementDoc.version)).where(AgreementDoc.case_id == case.id)
        )
    ) or 0
    d = AgreementDoc(
        case_id=case.id,
        version=n + 1,
        source=source,
        file_path=svc.store(data),
        doc_key=uuid.uuid4().hex,
        created_by_id=by,
    )
    db.add(d)
    await db.flush()
    return d


@router.get("")
async def get_doc(case_id: int, user: Viewer, db: DbSession) -> dict:
    return await state(db, await _case(db, case_id), user)


@router.post("/create")
async def create(
    case_id: int, body: CreateIn, request: Request, user: Viewer, db: DbSession
) -> dict:
    """Fill the project's template with this customer's details."""
    if user.role not in EDITORS:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Post-sales, CRM managers or legal prepare the agreement"
        )
    case = await _case(db, case_id)
    tpl = svc.template_for(case.booking.project.name)
    if tpl is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"There's no agreement template for {case.booking.project.name} yet",
        )
    if await _versions(db, case.id) and not body.replace:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "A draft already exists: open it, or start again from the template",
        )
    ctx = await svc.context(db, case, tpl[1], datetime.now(UTC).astimezone(IST).date())
    d = await _new_version(
        db, case, await asyncio.to_thread(svc.render, tpl[0], ctx), "template", user.id
    )
    await make_pdf(d)
    cases.event(
        db, case, "agreement_doc_created", user, {"version": d.version, "again": body.replace}
    )
    log_audit(
        db,
        action="agreement_doc.created",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"version": d.version},
        request=request,
    )
    await db.commit()
    return await state(db, case, user)


@router.get("/editor")
async def editor(case_id: int, user: Viewer, db: DbSession) -> dict:
    """The Word editor's settings for the latest version (signed for ONLYOFFICE)."""
    problem = editor_problem()
    if problem:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, problem)
    case = await _case(db, case_id)
    versions = await _versions(db, case.id)
    if not versions:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Create the draft first")
    d = versions[0]
    s = get_settings()
    base = s.crm_internal_url.rstrip("/")
    edit = user.role in EDITORS
    config = {
        "document": {
            "fileType": "docx",
            "key": d.doc_key,
            "title": file_name(case, d),
            "url": f"{base}/api/agreement-doc-files/{d.id}?t={signed(d.id, 'file')}",
            "permissions": {"edit": edit, "download": True, "print": True, "comment": edit},
        },
        "documentType": "word",
        "editorConfig": {
            "callbackUrl": f"{base}/api/agreement-doc-files/{d.id}/callback?t={signed(d.id, 'cb')}",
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


async def command(payload: dict) -> dict:
    """ONLYOFFICE command service (e.g. force a save). Replaced in tests."""
    s = get_settings()
    body = {**payload, "token": jwt.encode(payload, s.onlyoffice_jwt_secret, algorithm="HS256")}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(
            f"{(s.onlyoffice_internal_url or s.onlyoffice_url).rstrip('/')}/coauthoring/CommandService.ashx",
            json=body,
        )
        return r.json()


@router.post("/save")
async def save(case_id: int, user: Viewer, db: DbSession) -> dict:
    """Ask the editor to save now; the saved file arrives as a new version within a few seconds."""
    if user.role not in EDITORS:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only those who prepare the agreement can save it"
        )
    problem = editor_problem()
    if problem:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, problem)
    case = await _case(db, case_id)
    versions = await _versions(db, case.id)
    if not versions:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Create the draft first")
    try:
        r = await command({"c": "forcesave", "key": versions[0].doc_key, "userdata": str(user.id)})
    except (httpx.HTTPError, ValueError):
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "The Word editor couldn't be reached"
        ) from None
    err = r.get("error", 1)
    if err == 4:
        return {**await state(db, case, user), "message": "No changes since the last save"}
    if err != 0:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"The Word editor didn't save (error {err}). Is the document still open?",
        )
    return {**await state(db, case, user), "message": "Saving…"}


@router.get("/{doc_id}/download")
async def download(
    case_id: int, doc_id: int, request: Request, user: Viewer, db: DbSession
) -> FileResponse:
    case = await _case(db, case_id)
    d = await db.get(AgreementDoc, doc_id)
    if d is None or d.case_id != case.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    log_audit(
        db,
        action="agreement_doc.downloaded",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"version": d.version},
        request=request,
    )
    await db.commit()
    return FileResponse(
        svc.path_of(d.file_path),
        media_type=DOCX,
        headers={
            "Content-Disposition": f'attachment; filename="{file_name(case, d)}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/send")
async def send(case_id: int, request: Request, user: Viewer, db: DbSession) -> dict:
    """Email the latest saved version to the customer as a PDF (the Word file stays internal)."""
    if user.role not in EDITORS:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Post-sales, CRM managers or legal send the agreement"
        )
    case = await _case(db, case_id)
    versions = await _versions(db, case.id)
    if not versions:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Create and save the draft first"
        )
    if not await db.scalar(
        select(CommTemplate.id).where(
            CommTemplate.event == "agreement_draft_sent", CommTemplate.status == "approved"
        )
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Approve the \u201cAgreement sent (PDF attached)\u201d email template under Communications first",
        )
    d = versions[0]
    if not d.pdf_path:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The PDF of the latest version isn't ready yet: click \u201cMake PDF\u201d, then send",
        )
    msgs = await comms.emit(
        db,
        "agreement_draft_sent",
        case,
        {},
        f"{d.id}:{int(time.time())}",
        attachment=(f"{svc.FOLDER}/{d.pdf_path}", file_name(case, d)[:-5] + ".pdf"),
    )
    m = next((x for x in msgs if x.channel == "email"), None)
    if m is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The email couldn't be prepared")
    if m.status == "skipped":
        await db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Not sent: {m.reason}")
    d.sent_at, d.sent_to, d.sent_by_id, d.message_id = datetime.now(UTC), m.recipient, user.id, m.id
    cases.event(db, case, "agreement_doc_sent", user, {"version": d.version, "to": m.recipient})
    log_audit(
        db,
        action="agreement_doc.sent",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"version": d.version, "to": m.recipient},
        request=request,
    )
    await db.commit()
    return {
        **await state(db, case, user),
        "message": f"Version {d.version} queued for {m.recipient}",
    }


@router.post("/{doc_id}/pdf")
async def remake_pdf(case_id: int, doc_id: int, user: Viewer, db: DbSession) -> dict:
    """Make (or make again) a version's PDF."""
    if user.role not in EDITORS:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only those who prepare the agreement can make its PDF"
        )
    case = await _case(db, case_id)
    d = await db.get(AgreementDoc, doc_id)
    if d is None or d.case_id != case.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    await make_pdf(d)
    await db.commit()
    out = await state(db, case, user)
    return {**out, "message": d.pdf_error or f"PDF ready for version {d.version}"}


@router.get("/{doc_id}/pdf")
async def download_pdf(
    case_id: int, doc_id: int, request: Request, user: Viewer, db: DbSession
) -> FileResponse:
    case = await _case(db, case_id)
    d = await db.get(AgreementDoc, doc_id)
    if d is None or d.case_id != case.id or not d.pdf_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    log_audit(
        db,
        action="agreement_doc.pdf_downloaded",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"version": d.version},
        request=request,
    )
    await db.commit()
    return FileResponse(
        svc.path_of(d.pdf_path),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{file_name(case, d)[:-5]}.pdf"',
            "Cache-Control": "no-store",
        },
    )


# ------------------------------------------------------------------ called by the ONLYOFFICE server, not by browsers
@files_router.get("/{doc_id}")
async def editor_file(doc_id: int, t: str, db: DbSession) -> FileResponse:
    check(doc_id, "file", t)
    d = await db.get(AgreementDoc, doc_id)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return FileResponse(svc.path_of(d.file_path), media_type=DOCX)


async def fetch(url: str) -> bytes:
    """Download the edited file from the editor (its public address swapped for the internal one). Replaced in tests."""
    s = get_settings()
    if (
        s.onlyoffice_internal_url
        and s.onlyoffice_url
        and url.startswith(s.onlyoffice_url.rstrip("/"))
    ):
        url = s.onlyoffice_internal_url.rstrip("/") + url[len(s.onlyoffice_url.rstrip("/")) :]
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.get(url)
        r.raise_for_status()
        return r.content


@files_router.post("/{doc_id}/callback")
async def editor_callback(doc_id: int, t: str, request: Request, db: DbSession) -> dict:
    """ONLYOFFICE reports a save (status 2: closed with changes; 6: saved with the Save button). Each save is a new version."""
    check(doc_id, "cb", t)
    body = await request.json()
    secret = get_settings().onlyoffice_jwt_secret
    try:
        body = jwt.decode(body.get("token", ""), secret, algorithms=["HS256"])
        body = body.get("payload", body)
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid signature") from None
    if body.get("status") not in (2, 6) or not body.get("url"):
        return {"error": 0}
    d = await db.get(AgreementDoc, doc_id)
    if d is None:
        return {"error": 1}
    case = await db.get(PostSalesCase, d.case_id)
    data = await fetch(body["url"])
    latest = (await _versions(db, case.id))[0]
    if (
        hashlib.sha256(data).digest()
        == hashlib.sha256(svc.path_of(latest.file_path).read_bytes()).digest()
    ):
        return {"error": 0}  # nothing changed
    users = body.get("users") or []
    by = int(users[0]) if users and str(users[0]).isdigit() else None
    v = await _new_version(db, case, data, "edited", by)
    await (
        db.commit()
    )  # the new version is visible before the PDF is made (the editor fetches it by its link)
    await make_pdf(v)
    log_audit(
        db,
        action="agreement_doc.saved",
        entity_type="postsales_case",
        entity_id=case.id,
        details={"version": v.version, "editor_status": body.get("status")},
    )
    await db.commit()
    return {"error": 0}
