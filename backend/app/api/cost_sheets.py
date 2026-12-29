from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from sqlalchemy import select

from app.core.deps import DbSession, require_role
from app.models.booking import Booking, BookingStatus
from app.models.inventory import Building, Floor, Unit, UnitStatus
from app.models.project import Project
from app.models.project_legal import ProjectLegal
from app.models.user import Role, User
from app.schemas.common import PlainText
from app.services import cost_sheet as cs
from app.services.audit import log_audit

router = APIRouter(tags=["cost sheets"])
Viewer = Annotated[User, Depends(require_role(Role.admin, Role.manager, Role.executive, Role.docs))]
Manager = Annotated[User, Depends(require_role(Role.admin, Role.manager))]
Admin = Annotated[User, Depends(require_role(Role.admin))]
Pct = Annotated[float, Field(ge=0, le=100)]
Money = Annotated[int, Field(ge=0, le=100_000_000)]
Text = Annotated[PlainText, StringConstraints(max_length=300)]


class StageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[PlainText, StringConstraints(min_length=1, max_length=80)]
    pct: Annotated[float, Field(gt=0, le=100)]


class TemplateIn(BaseModel):
    """The project's cost sheet: shown on every unit's cost sheet unless the unit overrides a number."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _drop_retired(cls, v):  # furnishing was removed (Dec 2026): ignore it from old pages
        if isinstance(v, dict):
            v = {k: x for k, x in v.items() if k != "furnishing_per_sqft"}
        return v

    developer_name: Text | None = None
    site_address: Text | None = None
    rera_number: Annotated[PlainText, StringConstraints(max_length=80)] | None = None
    gst_pct: Pct = 1.0
    stamp_duty_pct: Pct = 7.0
    registration_pct: Pct = 1.0
    registration_cap: Money = 30000
    legal_charges: Money = 10000
    # deducted from what was received when a registered agreement is cancelled
    cancellation_charge: Money = 300000
    demand_due_days: Annotated[int, Field(ge=0, le=90)] = (
        15  # days to pay after a stage is demanded
    )
    interest_base_pct: Annotated[float, Field(ge=0, le=50)] = (
        8.85  # delayed own contribution: base rate (SBI highest MCLR)
    )
    interest_margin_pct: Annotated[float, Field(ge=0, le=20)] = 2.0  # ... plus this margin
    gst_interest_pct: Annotated[float, Field(ge=0, le=50)] = 18.0  # delayed GST
    interest_gst_pct: Annotated[float, Field(ge=0, le=50)] = 18.0  # GST on the interest
    agreement_min_paid_pct: Annotated[float, Field(ge=0, le=100)] = (
        10  # received before the agreement can start
    )
    agreement_requires_kyc: bool = True
    agreement_clauses: Annotated[
        list[Annotated[PlainText, StringConstraints(min_length=1, max_length=5000)]],
        Field(max_length=80),
    ] = []
    possession_trigger: Annotated[PlainText, StringConstraints(max_length=120)] | None = (
        None  # milestone that starts pre-possession
    )
    possession_documents: Annotated[
        list[Annotated[PlainText, StringConstraints(min_length=1, max_length=200)]],
        Field(max_length=40),
    ] = []
    readiness_items: Annotated[
        list[Annotated[PlainText, StringConstraints(min_length=1, max_length=200)]],
        Field(max_length=60),
    ] = []
    stages: Annotated[list[StageIn], Field(min_length=1, max_length=40)]
    notes: Annotated[list[Text], Field(max_length=30)] = []
    signatory: Annotated[PlainText, StringConstraints(max_length=120)] | None = None
    # For the welcome email sent when a flat is booked
    possession_timeline: Annotated[PlainText, StringConstraints(max_length=500)] | None = None
    specifications: Annotated[PlainText, StringConstraints(max_length=1500)] | None = None
    maintenance_terms: Annotated[PlainText, StringConstraints(max_length=1000)] | None = None
    other_terms: Annotated[PlainText, StringConstraints(max_length=1500)] | None = None
    welcome_signer_id: int | None = None  # the CRM manager who signs it (default: the first one)

    @field_validator(
        "developer_name",
        "site_address",
        "rera_number",
        "signatory",
        "possession_timeline",
        "specifications",
        "maintenance_terms",
        "other_terms",
        mode="before",
    )
    @classmethod
    def _blank_is_none(cls, v):
        return None if isinstance(v, str) and not v.strip() else v

    @model_validator(mode="after")
    def _stages_total(self) -> "TemplateIn":
        total = round(sum(s.pct for s in self.stages), 4)
        if total != 100:
            raise ValueError(f"Payment stages must add up to 100% (now {total:g}%)")
        return self


class UnitCostIn(BaseModel):
    """A unit's own numbers. Leave a field out (or null) to use the project's value."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _drop_retired(cls, v):  # furnishing was removed (Dec 2026): ignore it from old pages
        if isinstance(v, dict):
            v = {k: x for k, x in v.items() if k != "furnishing_per_sqft"}
        return v

    rate_psf: Annotated[Decimal, Field(gt=0, le=1_000_000, decimal_places=2)] | None = None
    chargeable_sqft: Annotated[float, Field(gt=0, le=100_000)] | None = None
    gst_pct: Pct | None = None
    stamp_duty_pct: Pct | None = None
    registration_pct: Pct | None = None
    registration_cap: Money | None = None
    legal_charges: Money | None = None
    other_charges: Money | None = None
    other_charges_label: Annotated[PlainText, StringConstraints(max_length=80)] | None = None
    parking_no: Annotated[PlainText, StringConstraints(max_length=30)] | None = None
    parking_charges: Money | None = None


async def _unit(db: DbSession, unit_id: int) -> Unit:
    unit = await db.get(Unit, unit_id)
    if unit is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unit not found")
    return unit


async def build(db: DbSession, unit: Unit) -> cs.CostSheet:
    project = await db.get(Project, unit.project_id)
    building = await db.get(Building, unit.building_id) if unit.building_id else None
    floor = await db.get(Floor, unit.floor_id) if unit.floor_id else None
    label = " / ".join(
        p
        for p in (
            building.name if building else None,
            ("Ground floor" if floor and floor.number == 0 else f"Floor {floor.number}")
            if floor
            else None,
            f"Unit {unit.unit_no}",
            unit.unit_type.value.replace("bhk", " BHK").title(),
        )
        if p
    )
    customer = None
    if unit.status == UnitStatus.booked:
        b = await db.scalar(
            select(Booking).where(
                Booking.unit_id == unit.id, Booking.status == BookingStatus.booked
            )
        )
        if b is not None:
            customer = {
                "name": b.customer_name or b.lead.name,
                "applicant_name": b.applicant_name,
                "mobile": b.customer_mobile or b.lead.mobile,
                "email": b.customer_email or b.lead.email,
                "address": b.customer_address,
                "booking_code": f"BKG-{b.id:05d}",
                "booking_date": b.booking_date.isoformat(),
                "agreed_price": b.agreed_price,
                "payment_preference": b.payment_preference.value if b.payment_preference else None,
                "bank_name": b.bank_name,
            }
    # A booked unit's cost sheet uses the agreed price
    rate = float(unit.rate_psf) if unit.rate_psf else None
    price = unit.current_asking_price or unit.base_price
    if customer:
        rate, price = None, customer["agreed_price"]
    # The official developer name and RERA number (Legal details) win over the cost sheet's own
    legal = await db.get(ProjectLegal, project.id)
    template = dict(project.cost_sheet or {})
    if legal and legal.developer_legal_name:
        template["developer_name"] = legal.developer_legal_name
    if legal and legal.rera_number:
        template["rera_number"] = legal.rera_number
    return cs.compute(
        project_name=project.name,
        template=template,
        overrides=unit.cost_sheet,
        unit_no=unit.unit_no,
        unit_label=label,
        carpet_sqft=float(unit.carpet_sqft) if unit.carpet_sqft else None,
        builtup_sqft=float(unit.builtup_sqft) if unit.builtup_sqft else None,
        rate_psf=rate,
        asking_price=price,
        customer=customer,
    )


@router.get("/units/{unit_id}/cost-sheet", response_model=cs.CostSheet)
async def unit_cost_sheet(unit_id: int, _: Viewer, db: DbSession) -> cs.CostSheet:
    return await build(db, await _unit(db, unit_id))


@router.put("/units/{unit_id}/cost-sheet", response_model=cs.CostSheet)
async def edit_unit_cost_sheet(
    unit_id: int, body: UnitCostIn, request: Request, user: Manager, db: DbSession
) -> cs.CostSheet:
    """Replace this unit's own numbers (rate and any overrides). Sending {} goes back to the project's values."""
    unit = await _unit(db, unit_id)
    data = body.model_dump(exclude_none=True)
    rate = data.pop("rate_psf", None)
    before = {"rate_psf": str(unit.rate_psf), "overrides": unit.cost_sheet}
    unit.cost_sheet = data or None
    if "rate_psf" in body.model_fields_set:
        unit.rate_psf = rate
        area = data.get("chargeable_sqft") or unit.builtup_sqft or unit.carpet_sqft
        if rate and area:
            unit.current_asking_price = int(round(float(rate) * float(area)))
    log_audit(
        db,
        action="unit.cost_sheet",
        entity_type="unit",
        entity_id=unit.id,
        actor=user,
        details={
            "from": before,
            "to": {"rate_psf": str(unit.rate_psf), "overrides": unit.cost_sheet},
        },
        request=request,
    )
    await db.commit()
    await db.refresh(unit)
    return await build(db, unit)


@router.get("/projects/{project_id}/cost-sheet", response_model=TemplateIn)
async def project_template(project_id: int, _: Viewer, db: DbSession) -> TemplateIn:
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    return TemplateIn.model_validate(cs.merged(project.cost_sheet, None))


@router.put("/projects/{project_id}/cost-sheet", response_model=TemplateIn)
async def edit_project_template(
    project_id: int, body: TemplateIn, request: Request, admin: Admin, db: DbSession
) -> TemplateIn:
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    if body.welcome_signer_id is not None:
        from app.models.user import Role, User

        signer = await db.get(User, body.welcome_signer_id)
        if signer is None or not signer.is_active or signer.role != Role.crm_manager:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "The welcome email must be signed by an active CRM manager",
            )
    project.cost_sheet = body.model_dump()
    log_audit(
        db,
        action="project.cost_sheet",
        entity_type="project",
        entity_id=project.id,
        actor=admin,
        request=request,
    )
    await db.commit()
    return body


# ------------------------------------------------------------------ files attached to a flat
FILES_FOLDER = "unit_files"


async def _files(db: DbSession, unit_id: int) -> list[dict]:
    from app.models.unit_file import UnitFile
    from app.models.user import User

    rows = list(
        await db.scalars(
            select(UnitFile).where(UnitFile.unit_id == unit_id).order_by(UnitFile.id.desc())
        )
    )
    names = (
        {
            u.id: u.full_name
            for u in await db.scalars(
                select(User).where(
                    User.id.in_([r.uploaded_by_id for r in rows if r.uploaded_by_id])
                )
            )
        }
        if rows
        else {}
    )
    return [
        {
            "id": r.id,
            "title": r.title,
            "file_name": r.file_name,
            "uploaded_by": names.get(r.uploaded_by_id),
            "uploaded_at": r.uploaded_at,
            "url": f"/api/units/files/{r.id}",
        }
        for r in rows
    ]


@router.get("/units/{unit_id}/files")
async def unit_files(unit_id: int, _: Viewer, db: DbSession) -> list[dict]:
    await _unit(db, unit_id)
    return await _files(db, unit_id)


@router.post("/units/{unit_id}/files", status_code=status.HTTP_201_CREATED)
async def upload_unit_file(
    unit_id: int,
    request: Request,
    user: Manager,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form(max_length=150)] = None,
) -> list[dict]:
    """Attach a file to this flat (PDF or image, up to 15 MB)."""
    from app.models.unit_file import UnitFile
    from app.services import receipts as files

    unit = await _unit(db, unit_id)
    if title and ("<" in title or ">" in title):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The title can't contain < or >")
    try:
        path, name, mime = await files.save_receipt(
            file, folder=FILES_FOLDER, max_mb=15, what="Files"
        )
    except files.ReceiptError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    f = UnitFile(
        unit_id=unit.id,
        title=(title or "").strip() or name,
        file_path=path,
        file_name=name,
        file_type=mime,
        uploaded_by_id=user.id,
    )
    db.add(f)
    await db.flush()
    log_audit(
        db,
        action="unit.file_uploaded",
        entity_type="unit",
        entity_id=unit.id,
        actor=user,
        details={"file": name, "title": f.title},
        request=request,
    )
    await db.commit()
    return await _files(db, unit.id)


@router.get("/units/files/{fid}")
async def unit_file(fid: int, _: Viewer, db: DbSession) -> FileResponse:
    from app.models.unit_file import UnitFile
    from app.services import receipts as files

    f = await db.get(UnitFile, fid)
    if f is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    path = files.receipt_file(f.file_path, FILES_FOLDER)
    if not path.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The file is missing")
    return FileResponse(
        path,
        media_type=f.file_type,
        headers={"Content-Disposition": f'inline; filename="{f.file_name}"'},
    )


@router.delete("/units/files/{fid}")
async def delete_unit_file(fid: int, request: Request, user: Manager, db: DbSession) -> list[dict]:
    from app.models.unit_file import UnitFile

    f = await db.get(UnitFile, fid)
    if f is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    unit_id = f.unit_id
    log_audit(
        db,
        action="unit.file_removed",
        entity_type="unit",
        entity_id=unit_id,
        actor=user,
        details={"file": f.file_name, "title": f.title},
        request=request,
    )
    await db.delete(f)
    await db.commit()
    return await _files(db, unit_id)
