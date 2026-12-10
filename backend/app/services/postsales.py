"""Post-sales rules: handover from sales, the customer master, KYC requirements and onboarding."""

import hashlib
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.booking import Booking
from app.models.postsales import (
    ENTITY_OWNERSHIP,
    CaseEvent,
    CaseStatus,
    CoApplicant,
    CustomerProfile,
    KycDocType,
    KycDocument,
    KycStatus,
    OnboardingStatus,
    OwnershipType,
    PostSalesCase,
)
from app.models.project import Project
from app.models.user import Role, User
from app.services.cost_sheet import merged
from app.services.notifications import notify


class CaseRuleError(ValueError):
    """Broken rule; shown to the user."""


def customer_name(booking) -> str:
    """The customer's name as corrected in post-sales (it starts as the lead's name)."""
    return booking.customer_name or booking.lead.name


def code(case: PostSalesCase) -> str:
    return f"PSC-{case.id:05d}"


def event(
    db: AsyncSession,
    case: PostSalesCase,
    action: str,
    actor: User | None,
    details: dict | None = None,
) -> None:
    db.add(
        CaseEvent(
            case_id=case.id, action=action, actor_id=actor.id if actor else None, details=details
        )
    )


async def create_for_booking(
    db: AsyncSession, booking: Booking, actor: User | None
) -> PostSalesCase:
    """Called when a booking is recorded: the post-sales case and customer profile, filled from the booking."""
    case = PostSalesCase(
        booking_id=booking.id,
        status=CaseStatus.handover_pending,
        onboarding_status=OnboardingStatus.not_started,
    )
    db.add(case)
    await db.flush()
    lead = booking.lead
    db.add(
        CustomerProfile(
            case_id=case.id,
            ownership_type=OwnershipType.individual,
            legal_name=booking.customer_name or lead.name,
            mobile=booking.customer_mobile or lead.mobile,
            email=booking.customer_email or lead.email,
            correspondence_address=booking.customer_address,
        )
    )
    await db.flush()
    await sync_handover(db, booking, case)
    event(db, case, "created", actor, {"booking_id": booking.id})
    for uid in await db.scalars(
        select(User.id).where(
            User.is_active.is_(True), User.role.in_([Role.crm_manager, Role.postsales_exec])
        )
    ):
        notify(
            db,
            user_id=uid,
            type="handover",
            title=f"New handover: {lead.name}",
            body=f"Booking {booking.id:05d} is ready for post-sales to check and accept",
            link=f"/post-sales/{case.id}?tab=handover",
        )
    return case


async def sync_handover(
    db: AsyncSession, booking: Booking, case: PostSalesCase | None = None
) -> bool:
    """Copies the booking's Stage 1 details to the post-sales profile and co-applicants, so post-sales doesn't
    enter them again. Only until post-sales accepts the handover; after that changes go through a change request.
    Co-applicants are replaced only while none of them has a KYC document."""
    case = case or await db.scalar(
        select(PostSalesCase).where(PostSalesCase.booking_id == booking.id)
    )
    if case is None or case.status not in (
        CaseStatus.handover_pending,
        CaseStatus.returned_to_sales,
    ):
        return False
    profile = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == case.id))
    if profile is None:
        return False
    if booking.ownership_type:
        profile.ownership_type = OwnershipType(booking.ownership_type)
    profile.entity_name = (
        booking.entity_name
        if booking.ownership_type in [o.value for o in ENTITY_OWNERSHIP]
        else None
    )
    if booking.customer_dob:
        profile.date_of_birth = booking.customer_dob
    profile.ownership_pct = booking.primary_share_pct if booking.ownership_type == "joint" else None
    existing = list(await db.scalars(select(CoApplicant).where(CoApplicant.case_id == case.id)))
    has_docs = bool(existing) and bool(
        await db.scalar(
            select(KycDocument.id)
            .where(KycDocument.co_applicant_id.in_([c.id for c in existing]))
            .limit(1)
        )
    )
    if not has_docs:
        for c in existing:
            await db.delete(c)
        for i, c in enumerate(booking.co_applicants or []):
            db.add(
                CoApplicant(
                    case_id=case.id,
                    name=c["name"],
                    relation=c.get("relation"),
                    mobile=c.get("mobile"),
                    email=c.get("email"),
                    date_of_birth=datetime.fromisoformat(c["date_of_birth"]).date()
                    if c.get("date_of_birth")
                    else None,
                    ownership_pct=Decimal(str(c["ownership_pct"]))
                    if c.get("ownership_pct") is not None
                    else None,
                    sort_order=i,
                )
            )
    return True


BOOKING_DOCS = (
    ("Booking form", ("booking form",)),
    ("Application", ("application",)),
    ("Quotation", ("quotation", "quote")),
    ("Cost sheet", ("cost sheet",)),
    ("Payment proof", ("payment proof", "receipt", "cheque", "transfer")),
)


async def booking_doc_names(db: AsyncSession, case: PostSalesCase) -> list[str]:
    """Type and title of each current document in the case's 01 Booking & Application folder."""
    from app.models.case_document import CaseDocument, DocCategory

    rows = await db.execute(
        select(CaseDocument.doc_type, CaseDocument.title).where(
            CaseDocument.case_id == case.id,
            CaseDocument.category == DocCategory.booking,
            CaseDocument.superseded_by_id.is_(None),
        )
    )
    return [f"{t} {title}".casefold() for t, title in rows]


def handover_checklist(
    case: PostSalesCase, project: Project, booking_docs: list[str] | None = None
) -> list[dict]:
    """What post-sales needs from sales (Stage 1). `required` items must be present before accepting;
    the rest are shown so gaps are visible."""
    b = case.booking
    stages = merged(project.cost_sheet, None)["stages"] if project.cost_sheet else []
    plan_ok = bool(project.cost_sheet) and round(sum(float(s["pct"]) for s in stages), 4) == 100
    joint = b.ownership_type == "joint"
    co = b.co_applicants or []
    shares = [b.primary_share_pct, *(c.get("ownership_pct") for c in co)]
    shares_ok = all(x is not None for x in shares) and sum(Decimal(str(x)) for x in shares) == 100
    docs = booking_docs or []

    def has(words: tuple[str, ...]) -> bool:
        return any(w in d for d in docs for w in words)

    joint_items = (
        [
            {"item": "Co-applicant(s) for joint ownership", "ok": bool(co), "required": True},
            {"item": "Ownership shares add up to 100%", "ok": shares_ok, "required": True},
        ]
        if joint
        else []
    )
    return [
        {"item": "Customer name", "ok": bool(b.customer_name or b.lead.name), "required": True},
        {"item": "Mobile number", "ok": bool(b.customer_mobile or b.lead.mobile), "required": True},
        {"item": "Email", "ok": bool(b.customer_email or b.lead.email), "required": False},
        {"item": "Address", "ok": bool(b.customer_address), "required": False},
        {"item": "Date of birth", "ok": b.customer_dob is not None, "required": False},
        {"item": "Ownership type", "ok": b.ownership_type is not None, "required": False},
        *joint_items,
        {"item": "Unit", "ok": b.unit_id is not None, "required": True},
        {
            "item": "Parking (type and allocation)",
            "ok": bool(b.parking_type and b.parking_status),
            "required": False,
        },
        {"item": "Agreed price", "ok": b.agreed_price > 0, "required": True},
        {"item": "Booking amount received", "ok": b.booking_amount > 0, "required": False},
        {"item": "Payment plan (project payment stages)", "ok": plan_ok, "required": True},
        {"item": "Payment plan type", "ok": b.payment_plan_type is not None, "required": False},
        {"item": "Salesperson", "ok": b.sales_exec_id is not None, "required": False},
        {"item": "Sales manager", "ok": b.sales_manager_id is not None, "required": False},
        *(
            {"item": f"Booking document: {label}", "ok": has(words), "required": False}
            for label, words in BOOKING_DOCS
        ),
        {
            "item": "Source system IDs (ERP or accounting code)",
            "ok": bool(b.erp_id or b.accounting_code),
            "required": False,
        },
    ]


# ---------------------------------------------------------------- KYC requirements

ID_PROOFS = (
    KycDocType.aadhaar,
    KycDocType.passport,
    KycDocType.voter_id,
    KycDocType.driving_licence,
)
PERSON_REQUIREMENTS = [
    ("pan", "PAN card", (KycDocType.pan,)),
    ("identity", "Identity proof (Aadhaar, passport, voter ID or driving licence)", ID_PROOFS),
    ("address", "Address proof", (*ID_PROOFS, KycDocType.address_proof)),
    ("photo", "Photograph", (KycDocType.photo,)),
]
ENTITY_REQUIREMENTS = [
    ("entity_pan", "PAN card of the entity", (KycDocType.entity_pan,)),
    ("registration", "Registration certificate or deed", (KycDocType.registration_certificate,)),
    ("authority", "Board resolution or authority letter", (KycDocType.board_resolution,)),
]


def requirements(
    profile: CustomerProfile, co_applicants: list[CoApplicant], docs: list[KycDocument]
) -> list[dict]:
    """Each requirement, for whom, and the best current document for it (verified > pending > rejected)."""
    live = [d for d in docs if d.status != KycStatus.superseded]
    rank = {
        KycStatus.verified: 0,
        KycStatus.pending: 1,
        KycStatus.rejected: 2,
        KycStatus.expired: 3,
    }
    people = [(None, profile.legal_name or "Primary applicant")] + [
        (c.id, c.name) for c in co_applicants
    ]
    out = []

    def add(applicant_id, who, key, label, types):
        matches = sorted(
            (d for d in live if d.co_applicant_id == applicant_id and d.doc_type in types),
            key=lambda d: (rank[d.status], -d.id),
        )
        best = matches[0] if matches else None
        out.append(
            {
                "applicant_id": applicant_id,
                "applicant": who,
                "key": key,
                "label": label,
                "accepted_types": [t.value for t in types],
                "status": best.status.value if best else "missing",
                "document_id": best.id if best else None,
            }
        )

    if profile.ownership_type in ENTITY_OWNERSHIP:
        for key, label, types in ENTITY_REQUIREMENTS:
            add(None, profile.entity_name or "Entity", key, label, types)
        signatory = profile.legal_name or "Authorized signatory"
        for key, label, types in PERSON_REQUIREMENTS:
            add(None, signatory, key, label, types)
    else:
        for applicant_id, who in people:
            for key, label, types in PERSON_REQUIREMENTS:
                add(applicant_id, who, key, label, types)
    return out


def profile_problems(profile: CustomerProfile, co_applicants: list[CoApplicant]) -> list[str]:
    """What stops onboarding approval in the customer details themselves."""
    problems = []
    if not profile.legal_name:
        problems.append("Legal name")
    if not profile.pan:
        problems.append("PAN")
    if not profile.correspondence_address:
        problems.append("Correspondence address")
    if profile.ownership_type in ENTITY_OWNERSHIP and not profile.entity_name:
        problems.append("Entity name")
    if profile.ownership_type == OwnershipType.joint:
        if not co_applicants:
            problems.append("At least one co-applicant for joint ownership")
        shares = [profile.ownership_pct, *[c.ownership_pct for c in co_applicants]]
        if any(s is None for s in shares) or sum(shares) != Decimal(100):
            problems.append("Ownership shares must add up to 100%")
    if not profile.consent_data_at:
        problems.append("Consent for data processing")
    return problems


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now() -> datetime:
    return datetime.now(UTC)
