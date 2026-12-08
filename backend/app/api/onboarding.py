"""Stage 2 onboarding link (see models/onboarding.py).

Staff: POST/GET /post-sales/cases/{id}/onboarding-link sends the link (also sent automatically when a case is
accepted, if the customer portal is switched on) and shows where the customer is.

Customer, at /onboarding/{token}: verify the email (and mobile, once SMS is set up) with a one-time code; then
review the imported details (empty ones can be filled in; anything already on file is changed only through a
correction request, never overwritten), add joint purchasers, upload the KYC documents, set preferences and
consents, and submit for review. Staff then review and approve as before."""

import asyncio
import hashlib
import hmac
import re
import secrets
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import func, select

from app.api.portal import enabled
from app.core.config import get_settings
from app.core.deps import DbSession, require_role
from app.models.onboarding import OnboardingCode, OnboardingInvite
from app.models.postsales import (
    CoApplicant,
    CustomerProfile,
    KycDocType,
    KycDocument,
    KycStatus,
    OnboardingStatus,
    PostSalesCase,
)
from app.models.ticket import Priority, Team, Ticket, TicketCategory, TicketEvent
from app.models.user import POSTSALES_ROLES, Role, User
from app.schemas.common import Mobile, PlainText
from app.services import comms
from app.services import postsales as svc
from app.services import tickets as ticket_svc
from app.services.audit import log_audit
from app.services.notifications import notify

staff = APIRouter(prefix="/post-sales/cases/{case_id}/onboarding-link", tags=["onboarding"])
router = APIRouter(prefix="/onboarding/{token}", tags=["onboarding"])

COOKIE = "onboard_session"
LINK_DAYS = 14
SESSION_HOURS = 2
CODE_MINUTES = 10
CODE_TRIES = 5
CODE_SENDS = 5  # per 15 minutes
EDITABLE = (
    OnboardingStatus.otp_verification,
    OnboardingStatus.documents_pending,
    OnboardingStatus.clarification_required,
)
# On file already? Then only a correction request can change it
LOCKED = (
    "legal_name",
    "date_of_birth",
    "pan",
    "mobile",
    "email",
    "correspondence_address",
    "permanent_address",
    "ownership_pct",
)
FIELD_LABELS = {
    "legal_name": "Name (as on PAN)",
    "date_of_birth": "Date of birth",
    "pan": "PAN",
    "mobile": "Mobile",
    "email": "Email",
    "correspondence_address": "Correspondence address",
    "permanent_address": "Permanent address",
    "ownership_pct": "Your ownership share (%)",
    "co_applicant": "A joint purchaser's details",
    "other": "Something else",
}
DOC_LABELS = {
    "pan": "PAN card",
    "aadhaar": "Aadhaar",
    "passport": "Passport",
    "voter_id": "Voter ID",
    "driving_licence": "Driving licence",
    "address_proof": "Address proof (utility bill, bank statement, rent agreement)",
    "photo": "Photograph",
    "entity_pan": "PAN card of the entity",
    "registration_certificate": "Registration certificate or deed",
    "board_resolution": "Board resolution or authority letter",
    "other": "Other",
}
PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


def now() -> datetime:
    return datetime.now(UTC)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _code_hash(invite_id: int, channel: str, code: str) -> str:
    key = get_settings().secret_key.encode()
    return hmac.new(
        key, f"onboarding:{invite_id}:{channel}:{code}".encode(), hashlib.sha256
    ).hexdigest()


def clean_pan(v: str | None) -> str | None:
    if v is None:
        return v
    v = v.strip().upper()
    if not PAN.match(v):
        raise ValueError("Enter the PAN as on the card, e.g. ABCDE1234F")
    return v


def mask_email(e: str) -> str:
    name, _, domain = e.partition("@")
    return f"{name[:2]}{'*' * max(1, len(name) - 2)}@{domain}"


def mask_mobile(m: str | None) -> str | None:
    return f"{'*' * max(0, len(m) - 4)}{m[-4:]}" if m else None


def sms_ready() -> bool:
    return "sms" in comms.SENDERS and comms.channel_ready("sms") is None


def mobile_required(inv: OnboardingInvite) -> bool:
    return bool(inv.mobile) and sms_ready()


def verified(inv: OnboardingInvite) -> bool:
    return inv.email_verified_at is not None and (
        not mobile_required(inv) or inv.mobile_verified_at is not None
    )


# ------------------------------------------------------------------ staff: send the link
async def create_invite(
    db, case: PostSalesCase, actor: User | None
) -> tuple[OnboardingInvite | None, str | None]:
    """A new link for the case (the old one stops working) and its email. Returns (invite, problem)."""
    ok, why = enabled()
    if not ok:
        return None, f"{why} The onboarding link opens in the customer portal."
    profile = await db.get(CustomerProfile, case.id)
    if profile is None or not profile.email:
        return None, "Add the customer's email address first"
    for old in await db.scalars(
        select(OnboardingInvite).where(
            OnboardingInvite.case_id == case.id, OnboardingInvite.revoked_at.is_(None)
        )
    ):
        old.revoked_at = now()
    token = secrets.token_urlsafe(32)
    inv = OnboardingInvite(
        case_id=case.id,
        token_hash=_hash(token),
        email=profile.email.lower(),
        mobile=profile.mobile,
        sent_by_id=actor.id if actor else None,
        expires_at=now() + timedelta(days=LINK_DAYS),
    )
    db.add(inv)
    await db.flush()
    if case.onboarding_status in (OnboardingStatus.not_started, OnboardingStatus.documents_pending):
        case.onboarding_status = OnboardingStatus.otp_verification
    svc.event(db, case, "onboarding_link_sent", actor, {"invite_id": inv.id, "email": inv.email})
    await comms.emit(
        db,
        "onboarding_link",
        case,
        {
            "onboarding_link": comms.full_link(f"/portal/onboarding/{token}"),
            "valid_until": (inv.expires_at + timedelta(hours=5, minutes=30)).strftime("%d %b %Y"),
        },
        f"invite:{inv.id}",
    )
    return inv, None


def invite_out(inv: OnboardingInvite | None) -> dict | None:
    if inv is None:
        return None
    return {
        "sent_at": inv.created_at,
        "email": inv.email,
        "expires_at": inv.expires_at,
        "expired": inv.expires_at <= now(),
        "revoked": inv.revoked_at is not None,
        "opened_at": inv.opened_at,
        "email_verified_at": inv.email_verified_at,
        "mobile_verified_at": inv.mobile_verified_at,
        "details_confirmed_at": inv.details_confirmed_at,
        "submitted_at": inv.submitted_at,
    }


Editor = Annotated[User, Depends(require_role(Role.admin, Role.crm_manager, Role.postsales_exec))]
Viewer = Annotated[User, Depends(require_role(*POSTSALES_ROLES))]


async def _staff_view(db, case: PostSalesCase, user: User) -> dict:
    inv = await db.scalar(
        select(OnboardingInvite)
        .where(OnboardingInvite.case_id == case.id)
        .order_by(OnboardingInvite.id.desc())
    )
    ok, why = enabled()
    return {
        "invite": invite_out(inv),
        "onboarding_status": case.onboarding_status.value,
        "portal_ready": ok,
        "problem": None if ok else why,
        "can_send": user.role in (Role.admin, Role.crm_manager, Role.postsales_exec)
        and ok
        and case.onboarding_status
        not in (OnboardingStatus.under_review, OnboardingStatus.approved),
    }


async def _case(db, case_id: int) -> PostSalesCase:
    case = await db.get(PostSalesCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Case not found")
    return case


@staff.get("")
async def link_status(case_id: int, user: Viewer, db: DbSession) -> dict:
    return await _staff_view(db, await _case(db, case_id), user)


@staff.post("")
async def send_link(case_id: int, request: Request, user: Editor, db: DbSession) -> dict:
    case = await _case(db, case_id)
    if case.onboarding_status in (OnboardingStatus.under_review, OnboardingStatus.approved):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Onboarding is already under review or approved"
        )
    inv, problem = await create_invite(db, case, user)
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    log_audit(
        db,
        action="onboarding.link_sent",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"email": inv.email},
        request=request,
    )
    await db.commit()
    return await _staff_view(db, case, user)


# ------------------------------------------------------------------ customer: the link
GONE = HTTPException(
    status.HTTP_404_NOT_FOUND,
    "This link isn't valid any more. Please ask your relationship executive for a new one.",
)


async def _invite(db, token: str) -> OnboardingInvite:
    if not enabled()[0]:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, enabled()[1])
    inv = await db.scalar(
        select(OnboardingInvite).where(OnboardingInvite.token_hash == _hash(token))
    )
    if inv is None or inv.revoked_at is not None or inv.expires_at <= now():
        raise GONE
    return inv


async def signed_in(
    token: str, db: DbSession, onboard_session: Annotated[str | None, Cookie()] = None
) -> OnboardingInvite:
    inv = await _invite(db, token)
    if (
        not onboard_session
        or inv.session_hash is None
        or not hmac.compare_digest(inv.session_hash, _hash(onboard_session))
        or inv.session_expires_at is None
        or inv.session_expires_at <= now()
    ):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Please verify the code sent to you again"
        )
    inv.session_expires_at = now() + timedelta(hours=SESSION_HOURS)  # stays signed in while active
    return inv


Session = Annotated[OnboardingInvite, Depends(signed_in)]


@router.get("")
async def open_link(
    token: str,
    request: Request,
    db: DbSession,
    onboard_session: Annotated[str | None, Cookie()] = None,
) -> dict:
    inv = await _invite(db, token)
    case = await db.get(PostSalesCase, inv.case_id)
    if inv.opened_at is None:
        inv.opened_at = now()
        log_audit(
            db,
            action="onboarding.opened",
            entity_type="postsales_case",
            entity_id=case.id,
            details={"invite_id": inv.id},
            request=request,
        )
        await db.commit()
    name = (case.booking.customer_name or case.booking.lead.name).split()[0]
    active = bool(
        onboard_session
        and inv.session_hash
        and hmac.compare_digest(inv.session_hash, _hash(onboard_session))
        and inv.session_expires_at
        and inv.session_expires_at > now()
    )
    return {
        "first_name": name,
        "project": case.booking.project.name,
        "unit": case.booking.unit.unit_no,
        "email": mask_email(inv.email),
        "mobile": mask_mobile(inv.mobile),
        "email_verified": inv.email_verified_at is not None,
        "mobile_required": mobile_required(inv),
        "mobile_verified": inv.mobile_verified_at is not None,
        "signed_in": active,
    }


class CodeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: Literal["email", "sms"] = "email"


class VerifyIn(CodeIn):
    code: Annotated[str, StringConstraints(pattern=r"^\d{6}$")]


@router.post("/code")
async def send_code(token: str, body: CodeIn, request: Request, db: DbSession) -> dict:
    inv = await _invite(db, token)
    if body.channel == "sms" and not mobile_required(inv):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Mobile verification isn't needed"
        )
    recent = await db.scalar(
        select(func.count())
        .select_from(OnboardingCode)
        .where(
            OnboardingCode.invite_id == inv.id,
            OnboardingCode.created_at > now() - timedelta(minutes=15),
        )
    )
    if recent >= CODE_SENDS:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many codes. Please wait 15 minutes and try again",
        )
    code = f"{secrets.randbelow(10**6):06d}"
    db.add(
        OnboardingCode(
            invite_id=inv.id,
            channel=body.channel,
            code_hash=_code_hash(inv.id, body.channel, code),
            expires_at=now() + timedelta(minutes=CODE_MINUTES),
        )
    )
    text = f"Your verification code for completing your home booking details is {code}. It expires in {CODE_MINUTES} minutes. Don't share it with anyone."
    try:
        if body.channel == "email":
            await asyncio.to_thread(
                comms.SENDERS["email"], inv.email, "Your verification code", text
            )
        else:
            await asyncio.to_thread(comms.SENDERS["sms"], inv.mobile, None, text)
        sent, reason = True, None
    except Exception as exc:  # noqa: BLE001 - recorded for staff, the customer is asked to try again
        sent, reason = False, f"{type(exc).__name__}: {exc}"[:300]
    log_audit(
        db,
        action="onboarding.code_sent" if sent else "onboarding.code_not_sent",
        entity_type="postsales_case",
        entity_id=inv.case_id,
        details={"channel": body.channel, "reason": reason},
        request=request,
    )
    await db.commit()
    if not sent:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "We couldn't send the code just now. Please try again in a few minutes",
        )
    return {
        "message": f"We've sent a 6-digit code to {mask_email(inv.email) if body.channel == 'email' else mask_mobile(inv.mobile)}."
    }


@router.post("/verify")
async def verify(
    token: str, body: VerifyIn, request: Request, response: Response, db: DbSession
) -> dict:
    inv = await _invite(db, token)
    bad = HTTPException(
        status.HTTP_400_BAD_REQUEST,
        "That code isn't right or has expired. Please request a new one",
    )
    c = await db.scalar(
        select(OnboardingCode)
        .where(
            OnboardingCode.invite_id == inv.id,
            OnboardingCode.channel == body.channel,
            OnboardingCode.used_at.is_(None),
        )
        .order_by(OnboardingCode.id.desc())
    )
    if c is None or c.expires_at <= now() or c.attempts >= CODE_TRIES:
        raise bad
    if not hmac.compare_digest(c.code_hash, _code_hash(inv.id, body.channel, body.code)):
        c.attempts += 1
        await db.commit()
        raise bad
    c.used_at = now()
    if body.channel == "email":
        inv.email_verified_at = inv.email_verified_at or now()
    else:
        inv.mobile_verified_at = inv.mobile_verified_at or now()
    case = await db.get(PostSalesCase, inv.case_id)
    if verified(inv):
        session = secrets.token_urlsafe(32)
        inv.session_hash, inv.session_expires_at = (
            _hash(session),
            now() + timedelta(hours=SESSION_HOURS),
        )
        response.set_cookie(
            COOKIE,
            session,
            max_age=SESSION_HOURS * 3600,
            httponly=True,
            secure=get_settings().secure_cookies,
            samesite="strict",
            path="/api/onboarding",
        )
        if case.onboarding_status in (
            OnboardingStatus.not_started,
            OnboardingStatus.otp_verification,
        ):
            case.onboarding_status = OnboardingStatus.documents_pending
            svc.event(
                db,
                case,
                "onboarding_verified",
                None,
                {"email": inv.email, "mobile": inv.mobile_verified_at is not None},
            )
    log_audit(
        db,
        action=f"onboarding.{body.channel}_verified",
        entity_type="postsales_case",
        entity_id=case.id,
        details={"invite_id": inv.id},
        request=request,
    )
    await db.commit()
    return {"verified": verified(inv), "mobile_required": mobile_required(inv)}


async def _parts(db, case_id: int):
    profile = await db.get(CustomerProfile, case_id)
    co = list(
        await db.scalars(
            select(CoApplicant)
            .where(CoApplicant.case_id == case_id)
            .order_by(CoApplicant.sort_order, CoApplicant.id)
        )
    )
    docs = list(
        await db.scalars(
            select(KycDocument).where(KycDocument.case_id == case_id).order_by(KycDocument.id)
        )
    )
    return profile, co, docs


def _val(v):
    return float(v) if isinstance(v, Decimal) else v


async def details(db, inv: OnboardingInvite) -> dict:
    case = await db.get(PostSalesCase, inv.case_id)
    profile, co, docs = await _parts(db, case.id)
    reqs = svc.requirements(profile, co, docs)
    notes = {d.id: d.review_note for d in docs}
    added = set(inv_added(inv))
    tickets = list(
        await db.scalars(
            select(Ticket)
            .where(Ticket.case_id == case.id, Ticket.subcategory == "Onboarding correction")
            .order_by(Ticket.id.desc())
        )
    )
    fields = {
        k: _val(getattr(profile, k))
        for k in (
            "ownership_type",
            "legal_name",
            "entity_name",
            "date_of_birth",
            "pan",
            "mobile",
            "email",
            "correspondence_address",
            "permanent_address",
            "ownership_pct",
            "preferred_language",
            "communication_needs",
            "contact_email",
            "contact_sms",
            "contact_whatsapp",
            "nominee_name",
            "nominee_relation",
            "nominee_mobile",
        )
    }
    fields["ownership_type"] = profile.ownership_type.value
    return {
        "status": case.onboarding_status.value,
        "clarification_reason": case.clarification_reason
        if case.onboarding_status == OnboardingStatus.clarification_required
        else None,
        "can_edit": case.onboarding_status in EDITABLE,
        "project": case.booking.project.name,
        "unit": case.booking.unit.unit_no,
        "profile": fields,
        "locked": [k for k in LOCKED if getattr(profile, k) not in (None, "")],
        "consents": {
            "portal": profile.consent_portal_at is not None,
            "electronic": profile.consent_electronic_at is not None,
            "data": profile.consent_data_at is not None,
        },
        "co_applicants": [
            {
                "id": c.id,
                **{
                    k: _val(getattr(c, k))
                    for k in (
                        "name",
                        "relation",
                        "date_of_birth",
                        "pan",
                        "mobile",
                        "email",
                        "ownership_pct",
                    )
                },
                "can_remove": c.id in added and case.onboarding_status in EDITABLE,
            }
            for c in co
        ],
        "requirements": [
            {
                **r,
                "accepted": [{"value": t, "label": DOC_LABELS[t]} for t in r["accepted_types"]],
                "note": notes.get(r["document_id"]) if r["status"] == "rejected" else None,
            }
            for r in reqs
        ],
        "corrections": [
            {
                "number": f"TKT-{t.id:05d}",
                "title": t.title,
                "open": t.status.value != "closed",
                "raised_at": t.created_at,
            }
            for t in tickets
        ],
        "field_labels": FIELD_LABELS,
        "still_needed": [p for p in svc.profile_problems(profile, co)],
        "details_confirmed": inv.details_confirmed_at is not None,
        "submitted_at": inv.submitted_at,
    }


def inv_added(inv: OnboardingInvite) -> list[int]:
    return list(inv.added_co_applicants or [])


@router.get("/details")
async def get_details(inv: Session, db: DbSession) -> dict:
    await db.commit()  # keeps the session alive
    return await details(db, inv)


def _editable(case: PostSalesCase) -> None:
    if case.onboarding_status not in EDITABLE:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Your details are with our team for review. To change something, raise a request with your relationship executive",
        )


class DetailsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    legal_name: Annotated[PlainText, StringConstraints(min_length=2, max_length=200)] | None = None
    date_of_birth: date | None = None
    pan: str | None = None
    correspondence_address: (
        Annotated[PlainText, StringConstraints(min_length=10, max_length=500)] | None
    ) = None
    permanent_address: (
        Annotated[PlainText, StringConstraints(min_length=10, max_length=500)] | None
    ) = None
    ownership_pct: Annotated[Decimal, Field(gt=0, le=100, decimal_places=2)] | None = None
    preferred_language: Annotated[PlainText, StringConstraints(max_length=40)] | None = None
    communication_needs: Annotated[PlainText, StringConstraints(max_length=300)] | None = None
    contact_email: bool | None = None
    contact_sms: bool | None = None
    contact_whatsapp: bool | None = None
    nominee_name: Annotated[PlainText, StringConstraints(max_length=150)] | None = None
    nominee_relation: Annotated[PlainText, StringConstraints(max_length=60)] | None = None
    nominee_mobile: Mobile | None = None
    consent_portal: bool | None = None
    consent_electronic: bool | None = None
    consent_data: bool | None = None
    confirm_details: bool | None = None  # "the details above are correct"

    @field_validator("pan")
    @classmethod
    def _pan(cls, v):
        return clean_pan(v)
        v = v.strip().upper()
        if not PAN.match(v):
            raise ValueError("Enter the PAN as on the card, e.g. ABCDE1234F")
        return v

    @field_validator("date_of_birth")
    @classmethod
    def _dob(cls, v):
        if v is not None and (v >= date.today() or v.year < 1900):
            raise ValueError("Enter a valid date of birth")
        return v


@router.put("/details")
async def save_details(body: DetailsIn, request: Request, inv: Session, db: DbSession) -> dict:
    case = await db.get(PostSalesCase, inv.case_id)
    _editable(case)
    profile = await db.get(CustomerProfile, case.id)
    sent = body.model_fields_set
    changed = []
    for k in LOCKED:
        if k in sent and getattr(body, k) is not None:
            if getattr(profile, k) not in (None, ""):
                if _val(getattr(profile, k)) == _val(getattr(body, k)):
                    continue
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"{FIELD_LABELS[k]} is already on file. To change it, request a correction",
                )
            setattr(profile, k, getattr(body, k))
            changed.append(k)
    for k in (
        "preferred_language",
        "communication_needs",
        "contact_email",
        "contact_sms",
        "contact_whatsapp",
        "nominee_name",
        "nominee_relation",
        "nominee_mobile",
    ):
        if k in sent and getattr(body, k) != getattr(profile, k):
            if k.startswith("contact_") and getattr(body, k) is None:
                continue
            setattr(profile, k, getattr(body, k))
            changed.append(k)
    for k in ("portal", "electronic", "data"):
        v = getattr(body, f"consent_{k}")
        if (
            f"consent_{k}" in sent
            and v is not None
            and v != (getattr(profile, f"consent_{k}_at") is not None)
        ):
            setattr(profile, f"consent_{k}_at", now() if v else None)
            changed.append(f"consent_{k}")
    if body.confirm_details:
        inv.details_confirmed_at = inv.details_confirmed_at or now()
        changed.append("details_confirmed")
    if changed:
        svc.event(db, case, "onboarding_details_by_customer", None, {"fields": changed})
        log_audit(
            db,
            action="onboarding.details_saved",
            entity_type="postsales_case",
            entity_id=case.id,
            details={"fields": changed},
            request=request,
        )
    await db.commit()
    return await details(db, inv)


class CorrectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: Literal[
        "legal_name",
        "date_of_birth",
        "pan",
        "mobile",
        "email",
        "correspondence_address",
        "permanent_address",
        "ownership_pct",
        "co_applicant",
        "other",
    ]
    new_value: Annotated[PlainText, StringConstraints(min_length=1, max_length=500)]
    note: Annotated[PlainText, StringConstraints(max_length=500)] | None = None


async def _tell_team(db, case: PostSalesCase, title: str, body: str, link: str) -> None:
    ids = (
        [case.owner_id]
        if case.owner_id
        else list(
            await db.scalars(
                select(User.id).where(User.is_active.is_(True), User.role == Role.crm_manager)
            )
        )
    )
    for uid in ids:
        notify(db, user_id=uid, type="onboarding", title=title, body=body, link=link)


@router.post("/corrections", status_code=status.HTTP_201_CREATED)
async def request_correction(
    body: CorrectionIn, request: Request, inv: Session, db: DbSession
) -> dict:
    """Changes to details already on file are never applied directly: they become a request for the team to verify."""
    case = await db.get(PostSalesCase, inv.case_id)
    if "<" in body.new_value or ">" in body.new_value:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Text can't contain < or >")
    label = FIELD_LABELS[body.field]
    cfg = await ticket_svc.get_settings(db)
    t = Ticket(
        case_id=case.id,
        category=TicketCategory.kyc,
        subcategory="Onboarding correction",
        title=f"Onboarding correction: {label}",
        description=f"The customer says {label.lower()} should be: {body.new_value}"
        + (f"\nNote: {body.note}" if body.note else ""),
        channel="portal",
        priority=Priority.normal,
        team=Team(cfg["categories"]["kyc"]["team"]),
        events=[],
    )
    ticket_svc.set_targets(t, ticket_svc.now(), cfg)
    db.add(t)
    await db.flush()
    t.events.append(
        TicketEvent(
            kind="raised",
            internal=False,
            text_=t.description,
            data={"channel": "onboarding link", "by_customer": inv.email},
        )
    )
    log_audit(
        db,
        action="onboarding.correction_requested",
        entity_type="ticket",
        entity_id=t.id,
        details={"field": body.field},
        request=request,
    )
    await _tell_team(
        db,
        case,
        f"Onboarding correction: {case.booking.customer_name or case.booking.lead.name}",
        t.title,
        f"/service/{t.id}",
    )
    await db.commit()
    return {
        **(await details(db, inv)),
        "message": f"Thank you. Your request TKT-{t.id:05d} has been sent; our team will verify and update your details.",
    }


class CoApplicantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[PlainText, StringConstraints(min_length=2, max_length=200)]
    relation: Annotated[PlainText, StringConstraints(max_length=60)] | None = None
    date_of_birth: date | None = None
    pan: str | None = None
    mobile: Mobile | None = None
    email: Annotated[str, StringConstraints(max_length=254)] | None = None
    ownership_pct: Annotated[Decimal, Field(gt=0, le=100, decimal_places=2)] | None = None

    @field_validator("pan")
    @classmethod
    def _pan(cls, v):
        return clean_pan(v)

    @field_validator("date_of_birth")
    @classmethod
    def _dob(cls, v):
        if v is not None and (v >= date.today() or v.year < 1900):
            raise ValueError("Enter a valid date of birth")
        return v


@router.post("/co-applicants", status_code=status.HTTP_201_CREATED)
async def add_co_applicant(
    body: CoApplicantIn, request: Request, inv: Session, db: DbSession
) -> dict:
    case = await db.get(PostSalesCase, inv.case_id)
    _editable(case)
    if body.email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", body.email):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Enter a valid email address")
    count = await db.scalar(
        select(func.count()).select_from(CoApplicant).where(CoApplicant.case_id == case.id)
    )
    if count >= 5:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Up to 5 joint purchasers can be added here"
        )
    c = CoApplicant(case_id=case.id, sort_order=count + 1, **body.model_dump())
    db.add(c)
    await db.flush()
    inv.added_co_applicants = [*inv_added(inv), c.id]
    profile = await db.get(CustomerProfile, case.id)
    from app.models.postsales import OwnershipType

    if profile.ownership_type == OwnershipType.individual:
        profile.ownership_type = OwnershipType.joint
    svc.event(db, case, "co_applicant_added_by_customer", None, {"name": c.name})
    log_audit(
        db,
        action="onboarding.co_applicant_added",
        entity_type="postsales_case",
        entity_id=case.id,
        details={"name": c.name},
        request=request,
    )
    await db.commit()
    return await details(db, inv)


@router.delete("/co-applicants/{cid}")
async def remove_co_applicant(cid: int, request: Request, inv: Session, db: DbSession) -> dict:
    case = await db.get(PostSalesCase, inv.case_id)
    _editable(case)
    c = await db.get(CoApplicant, cid)
    if c is None or c.case_id != case.id or cid not in inv_added(inv):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Only joint purchasers you added here can be removed; for others, request a correction",
        )
    for d in await db.scalars(
        select(KycDocument).where(
            KycDocument.co_applicant_id == cid, KycDocument.status != KycStatus.superseded
        )
    ):
        d.status = KycStatus.superseded
        d.co_applicant_id = None
    await db.delete(c)
    inv.added_co_applicants = [x for x in inv_added(inv) if x != cid]
    svc.event(db, case, "co_applicant_removed_by_customer", None, {"name": c.name})
    log_audit(
        db,
        action="onboarding.co_applicant_removed",
        entity_type="postsales_case",
        entity_id=case.id,
        details={"name": c.name},
        request=request,
    )
    await db.commit()
    return await details(db, inv)


@router.post("/kyc", status_code=status.HTTP_201_CREATED)
async def upload(
    request: Request,
    inv: Session,
    db: DbSession,
    doc_type: Annotated[KycDocType, Form()],
    file: Annotated[UploadFile, File()],
    applicant_id: Annotated[int | None, Form()] = None,
    expiry_date: Annotated[date | None, Form()] = None,
) -> dict:
    from app.api.postsales import store_kyc

    case = await db.get(PostSalesCase, inv.case_id)
    _editable(case)
    try:
        doc = await store_kyc(
            db,
            case,
            doc_type=doc_type,
            file=file,
            co_applicant_id=applicant_id,
            expiry_date=expiry_date,
            actor=None,
            auto_review=False,
        )
    except HTTPException as exc:
        await db.rollback()
        raise exc from None
    log_audit(
        db,
        action="onboarding.kyc_uploaded",
        entity_type="kyc_document",
        entity_id=doc.id,
        details={"case_id": case.id, "doc_type": doc_type.value},
        request=request,
    )
    await db.commit()
    return await details(db, inv)


@router.post("/submit")
async def submit(request: Request, inv: Session, db: DbSession) -> dict:
    case = await db.get(PostSalesCase, inv.case_id)
    _editable(case)
    profile, co, docs = await _parts(db, case.id)
    missing = [
        f"{r['applicant']}: {r['label']}"
        for r in svc.requirements(profile, co, docs)
        if r["status"] not in ("pending", "verified")
    ]
    if not inv.details_confirmed_at:
        missing.insert(0, "Confirm that your details are correct (or request corrections)")
    if not profile.consent_data_at:
        missing.append("Consent for processing your data")
    if missing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Still needed: " + "; ".join(missing)
        )
    case.onboarding_status = OnboardingStatus.under_review
    inv.submitted_at = now()
    svc.event(
        db,
        case,
        "onboarding_under_review",
        None,
        {"reason": "Submitted by the customer through the onboarding link"},
    )
    log_audit(
        db,
        action="onboarding.submitted",
        entity_type="postsales_case",
        entity_id=case.id,
        details={"invite_id": inv.id},
        request=request,
    )
    await _tell_team(
        db,
        case,
        f"Onboarding submitted: {case.booking.customer_name or case.booking.lead.name}",
        "Ready for KYC review",
        f"/post-sales/{case.id}?tab=kyc",
    )
    await db.commit()
    return await details(db, inv)


@router.post("/sign-out")
async def sign_out(inv: Session, response: Response, db: DbSession) -> dict:
    inv.session_hash = inv.session_expires_at = None
    await db.commit()
    response.delete_cookie(COOKIE, path="/api/onboarding")
    return {"ok": True}
