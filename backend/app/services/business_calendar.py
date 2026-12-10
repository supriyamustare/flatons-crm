"""Working days, business hours and holidays (spec: holiday/calendar master).

Defaults keep every day a working day, so nothing changes until an admin sets the calendar up."""

from datetime import date, timedelta

from sqlalchemy import or_, select

from app.models.business_calendar import BusinessCalendar, Holiday

DEFAULTS: dict = {
    "working_days": [0, 1, 2, 3, 4, 5, 6],
    "open": "09:30",
    "close": "18:30",
    "move_due_dates": True,
}
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
LOOK = 60  # never search further than this for a working day


async def settings(db) -> dict:
    row = await db.get(BusinessCalendar, 1)
    return {**DEFAULTS, **(row.data if row else {})}


async def holidays(db, start: date, end: date, project_id: int | None = None) -> dict[date, str]:
    """Holidays between two dates (inclusive) for a project: company-wide ones plus the project's own."""
    q = select(Holiday).where(Holiday.on >= start, Holiday.on <= end)
    q = (
        q.where(or_(Holiday.project_id.is_(None), Holiday.project_id == project_id))
        if project_id
        else q.where(Holiday.project_id.is_(None))
    )
    return {h.on: h.name for h in await db.scalars(q)}


class Calendar:
    """A loaded view of the calendar for one project over a date range, for quick repeated checks."""

    def __init__(self, cfg: dict, off: dict[date, str]):
        self.cfg, self.off = cfg, off

    def working(self, d: date) -> bool:
        return d.weekday() in self.cfg["working_days"] and d not in self.off

    def why_not(self, d: date) -> str | None:
        if d in self.off:
            return self.off[d]
        if d.weekday() not in self.cfg["working_days"]:
            return f"{DAY_NAMES[d.weekday()]} (not a working day)"
        return None

    def next_working(self, d: date) -> date:
        for i in range(LOOK):
            if self.working(d + timedelta(days=i)):
                return d + timedelta(days=i)
        return d

    def previous_working(self, d: date) -> date | None:
        for i in range(1, LOOK):
            if self.working(d - timedelta(days=i)):
                return d - timedelta(days=i)
        return None


async def load(db, project_id: int | None, start: date, end: date) -> Calendar:
    return Calendar(
        await settings(db),
        await holidays(db, start - timedelta(days=LOOK), end + timedelta(days=LOOK), project_id),
    )


async def due_from(db, project, start: date, days: int) -> date:
    """A demand's due date: `days` after `start`, moved to the next working day if it lands on a holiday
    (when the calendar says so)."""
    due = start + timedelta(days=days)
    cfg = await settings(db)
    if not cfg.get("move_due_dates", True):
        return due
    cal = Calendar(
        cfg, await holidays(db, due, due + timedelta(days=LOOK), project.id if project else None)
    )
    return cal.next_working(due)
