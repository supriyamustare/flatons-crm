"""Business calendar (working days, business hours, holidays) and each project's demand reminder schedule."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession, require_role
from app.models.business_calendar import BusinessCalendar, Holiday
from app.models.project import Project
from app.models.user import Role, User
from app.schemas.common import PlainText
from app.services import business_calendar as svc
from app.services import mis, reminders
from app.services.audit import log_audit

router = APIRouter(prefix="/business-calendar", tags=["calendar"])
schedule_router = APIRouter(prefix="/projects/{project_id}/reminder-schedule", tags=["calendar"])
Admin = Annotated[User, Depends(require_role(Role.admin))]
ScheduleEditor = Annotated[User, Depends(require_role(Role.admin, Role.crm_manager))]
Time = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    working_days: Annotated[
        list[Annotated[int, Field(ge=0, le=6)]], Field(min_length=1, max_length=7)
    ]
    open: Time
    close: Time
    move_due_dates: bool = True

    @field_validator("working_days")
    @classmethod
    def _unique(cls, v: list[int]) -> list[int]:
        return sorted(set(v))


class HolidayIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: date
    name: Annotated[PlainText, StringConstraints(min_length=2, max_length=120)]
    project_id: int | None = None


class StepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: Annotated[int, Field(ge=-60, le=365)]
    label: Annotated[PlainText, StringConstraints(min_length=2, max_length=80)]
    customer: bool = False
    task: bool = False
    escalate: Literal["none", "supervisor", "manager", "management"] = "none"


class ScheduleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    steps: Annotated[list[StepIn], Field(min_length=1, max_length=15)] | None = (
        None  # None = back to the default
    )


def _holiday(h: Holiday, projects: dict[int, str]) -> dict:
    return {
        "id": h.id,
        "on": h.on,
        "name": h.name,
        "project_id": h.project_id,
        "project": projects.get(h.project_id) if h.project_id else None,
        "weekday": svc.DAY_NAMES[h.on.weekday()],
    }


async def state(db, user: User, year: int) -> dict:
    projects = {p.id: p.name for p in await db.scalars(select(Project).order_by(Project.name))}
    rows = await db.scalars(
        select(Holiday)
        .where(Holiday.on >= date(year, 1, 1), Holiday.on <= date(year, 12, 31))
        .order_by(Holiday.on, Holiday.project_id.nulls_first())
    )
    return {
        "settings": await svc.settings(db),
        "year": year,
        "holidays": [_holiday(h, projects) for h in rows],
        "projects": [{"id": k, "name": v} for k, v in projects.items()],
        "day_names": list(svc.DAY_NAMES),
        "can_edit": user.role == Role.admin,
    }


@router.get("")
async def get_calendar(user: CurrentUser, db: DbSession, year: int | None = None) -> dict:
    return await state(db, user, year or mis.today().year)


@router.get("/check")
async def check(_: CurrentUser, db: DbSession, on: date, project_id: int | None = None) -> dict:
    """Is this a working day (for a project)? With the reason if not, and the next working day."""
    cal = await svc.load(db, project_id, on, on)
    return {
        "on": on,
        "working": cal.working(on),
        "reason": cal.why_not(on),
        "next_working": cal.next_working(on),
    }


@router.put("/settings")
async def save_settings(body: SettingsIn, request: Request, user: Admin, db: DbSession) -> dict:
    if body.close <= body.open:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Closing time must be after opening time"
        )
    row = await db.get(BusinessCalendar, 1)
    before = row.data if row else svc.DEFAULTS
    data = body.model_dump()
    if row is None:
        db.add(BusinessCalendar(id=1, data=data, updated_by_id=user.id))
    else:
        row.data, row.updated_by_id = data, user.id
    log_audit(
        db,
        action="calendar.settings",
        entity_type="business_calendar",
        entity_id=1,
        actor=user,
        details={"from": before, "to": data},
        request=request,
    )
    await db.commit()
    return await state(db, user, mis.today().year)


@router.post("/holidays", status_code=status.HTTP_201_CREATED)
async def add_holiday(body: HolidayIn, request: Request, user: Admin, db: DbSession) -> dict:
    if body.project_id is not None and await db.get(Project, body.project_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Project not found")
    same = select(Holiday.id).where(Holiday.on == body.on)
    same = (
        same.where(Holiday.project_id == body.project_id)
        if body.project_id
        else same.where(Holiday.project_id.is_(None))
    )
    if await db.scalar(same):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{body.on:%d %b %Y} is already a holiday"
            + (" for that project" if body.project_id else ""),
        )
    h = Holiday(
        on=body.on, name=body.name.strip(), project_id=body.project_id, created_by_id=user.id
    )
    db.add(h)
    await db.flush()
    log_audit(
        db,
        action="calendar.holiday_added",
        entity_type="holiday",
        entity_id=h.id,
        actor=user,
        details={"on": body.on.isoformat(), "name": h.name, "project_id": body.project_id},
        request=request,
    )
    await db.commit()
    return await state(db, user, body.on.year)


@router.delete("/holidays/{hid}")
async def remove_holiday(hid: int, request: Request, user: Admin, db: DbSession) -> dict:
    h = await db.get(Holiday, hid)
    if h is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Holiday not found")
    year = h.on.year
    log_audit(
        db,
        action="calendar.holiday_removed",
        entity_type="holiday",
        entity_id=h.id,
        actor=user,
        details={"on": h.on.isoformat(), "name": h.name},
        request=request,
    )
    await db.delete(h)
    await db.commit()
    return await state(db, user, year)


# ------------------------------------------------------------ the project's reminder schedule


def schedule_out(project: Project, user: User) -> dict:
    steps = reminders.schedule_for(project)
    return {
        "project_id": project.id,
        "custom": project.reminder_schedule is not None,
        "steps": [{**s, "when": reminders.describe(s)} for s in steps],
        "default": reminders.DEFAULT_SCHEDULE,
        "escalations": reminders.ESCALATIONS,
        "can_edit": user.role in (Role.admin, Role.crm_manager),
    }


async def _project(db, project_id: int) -> Project:
    p = await db.get(Project, project_id)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    return p


@schedule_router.get("")
async def get_schedule(project_id: int, user: CurrentUser, db: DbSession) -> dict:
    return schedule_out(await _project(db, project_id), user)


@schedule_router.put("")
async def save_schedule(
    project_id: int, body: ScheduleIn, request: Request, user: ScheduleEditor, db: DbSession
) -> dict:
    p = await _project(db, project_id)
    new = None
    if body.steps is not None:
        days = [s.days for s in body.steps]
        if len(set(days)) != len(days):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "Each day can have only one step"
            )
        new = sorted((s.model_dump() for s in body.steps), key=lambda s: s["days"])
        if not any(s["customer"] for s in new):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "At least one step must remind the customer"
            )
    log_audit(
        db,
        action="project.reminder_schedule",
        entity_type="project",
        entity_id=p.id,
        actor=user,
        details={"from": p.reminder_schedule, "to": new},
        request=request,
    )
    p.reminder_schedule = new
    await db.commit()
    return schedule_out(p, user)
