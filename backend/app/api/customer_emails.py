"""Buttons on the case page to send the welcome email and the CRM introduction (services/welcome.py).

Staff send them when they choose; either can be sent again. Each send is a new message in the customer's
Communications history, sent once the event's template is approved."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.core.deps import DbSession, require_role
from app.models.comms import CommMessage, CommTemplate
from app.models.postsales import PostSalesCase
from app.models.user import POSTSALES_ROLES, Role, User
from app.services import postsales as svc
from app.services import welcome
from app.services.audit import log_audit

router = APIRouter(prefix="/post-sales/cases/{case_id}/customer-emails", tags=["customer emails"])
SENDERS = (Role.admin, Role.crm_manager, Role.postsales_exec)
Viewer = Annotated[User, Depends(require_role(*POSTSALES_ROLES))]
Sender = Annotated[User, Depends(require_role(*SENDERS))]
CRM_ROLES = (Role.crm_manager, Role.postsales_exec)
EVENTS = {"welcome": "booking_welcome", "introduction": "crm_introduction"}


class IntroIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    crm_id: int


async def _case(db, case_id: int) -> PostSalesCase:
    case = await db.get(PostSalesCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Case not found")
    return case


async def _ready(db, case: PostSalesCase, event: str) -> bool:
    return bool(
        await db.scalar(
            select(func.count())
            .select_from(CommTemplate)
            .where(
                CommTemplate.event == event,
                CommTemplate.status == "approved",
                (CommTemplate.project_id.is_(None))
                | (CommTemplate.project_id == case.booking.project_id),
            )
        )
    )


def _msg(m: CommMessage | None, names: dict[int, str]) -> dict | None:
    if m is None:
        return None
    parts = m.dedupe_key.split(":")  # crm_introduction:<case>:<crm>:<n>:email:<template>
    crm = (
        int(parts[2])
        if m.event == "crm_introduction" and len(parts) > 5 and parts[2].isdigit()
        else None
    )
    return {
        "status": m.status,
        "reason": m.reason,
        "recipient": m.recipient,
        "queued_at": m.created_at,
        "sent_at": m.sent_at,
        "signed_by": names.get(crm) if crm else None,
    }


async def state(db, case: PostSalesCase, user: User) -> dict:
    out = {}
    names = {
        u.id: u.full_name for u in await db.scalars(select(User).where(User.role.in_(CRM_ROLES)))
    }
    for key, event in EVENTS.items():
        msgs = list(
            await db.scalars(
                select(CommMessage)
                .where(
                    CommMessage.case_id == case.id,
                    CommMessage.event == event,
                    CommMessage.channel == "email",
                )
                .order_by(CommMessage.id.desc())
            )
        )
        out[key] = {
            "template_ready": await _ready(db, case, event),
            "last": _msg(msgs[0] if msgs else None, names),
            "times_sent": sum(1 for m in msgs if m.status != "skipped"),
        }
    crms = list(
        await db.scalars(
            select(User)
            .where(User.is_active.is_(True), User.role.in_(CRM_ROLES))
            .order_by(User.role, User.full_name)
        )
    )
    signer = await welcome.welcome_signer(db, case.booking.project)
    owner = next((u for u in crms if u.id == case.owner_id), None)
    return {
        **out,
        "crms": [
            {"id": u.id, "name": u.full_name, "role": u.role.value, "mobile": u.mobile}
            for u in crms
        ],
        "default_crm_id": (owner or signer).id if (owner or signer) else None,
        "welcome_signer": signer.full_name if signer else None,
        "can_send": user.role in SENDERS,
    }


@router.get("")
async def get_state(case_id: int, user: Viewer, db: DbSession) -> dict:
    return await state(db, await _case(db, case_id), user)


async def _ref(db, case: PostSalesCase, event: str, *parts) -> str:
    n = await db.scalar(
        select(func.count())
        .select_from(CommMessage)
        .where(CommMessage.case_id == case.id, CommMessage.event == event)
    )
    return ":".join(str(p) for p in (case.id, *parts, n + 1))


def _result(msgs: list, what: str) -> None:
    if not msgs:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The {what} template isn't approved yet. Approve it under Communications first",
        )
    email = next((m for m in msgs if m.channel == "email"), msgs[0])
    if email.status == "skipped":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Not sent: {email.reason}")


@router.post("/welcome")
async def send_welcome(case_id: int, request: Request, user: Sender, db: DbSession) -> dict:
    case = await _case(db, case_id)
    try:
        msgs = await welcome.send_welcome(db, case, await _ref(db, case, "booking_welcome", "w"))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - e.g. the unit's cost sheet can't be worked out
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"The welcome email couldn't be prepared: {exc}"
        ) from None
    _result(msgs, "welcome email")
    svc.event(db, case, "welcome_email_sent", user)
    log_audit(
        db,
        action="customer_email.welcome",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        request=request,
    )
    await db.commit()
    return await state(db, case, user)


@router.post("/introduction")
async def send_introduction(
    case_id: int, body: IntroIn, request: Request, user: Sender, db: DbSession
) -> dict:
    case = await _case(db, case_id)
    crm = await db.get(User, body.crm_id)
    if crm is None or not crm.is_active or crm.role not in CRM_ROLES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Choose an active CRM manager or post-sales executive",
        )
    msgs = await welcome.send_introduction(
        db, case, crm, await _ref(db, case, "crm_introduction", crm.id)
    )
    _result(msgs, "introduction email")
    svc.event(db, case, "introduction_email_sent", user, {"crm": crm.full_name})
    log_audit(
        db,
        action="customer_email.introduction",
        entity_type="postsales_case",
        entity_id=case.id,
        actor=user,
        details={"crm_id": crm.id},
        request=request,
    )
    await db.commit()
    return await state(db, case, user)
