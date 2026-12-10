"""The demand reminder schedule (spec 4D): configurable per project; this is the suggested default.

Each step is a day relative to the due date (negative = before it) and what happens that day. The case's CRM
(or the CRM managers) and admins are told about every step; a step can also email the customer, create a
follow-up task for the CRM, and escalate to the CRM manager (collections supervisor), the finance/CRM managers
or management."""

ESCALATIONS = {
    "none": "No escalation",
    "supervisor": "Collections supervisor (CRM managers)",
    "manager": "Finance and CRM managers",
    "management": "Management review (management and legal)",
}
DEFAULT_SCHEDULE: list[dict] = [
    {"days": -7, "label": "Courtesy reminder", "customer": True, "task": False, "escalate": "none"},
    {
        "days": -3,
        "label": "Upcoming payment reminder",
        "customer": True,
        "task": False,
        "escalate": "none",
    },
    {
        "days": 0,
        "label": "Payment due notification",
        "customer": True,
        "task": False,
        "escalate": "none",
    },
    {
        "days": 1,
        "label": "Initial overdue notification",
        "customer": True,
        "task": False,
        "escalate": "none",
    },
    {
        "days": 7,
        "label": "CRM executive follow-up",
        "customer": True,
        "task": True,
        "escalate": "none",
    },
    {
        "days": 15,
        "label": "Escalation to collections supervisor",
        "customer": True,
        "task": False,
        "escalate": "supervisor",
    },
    {
        "days": 30,
        "label": "Escalation to finance/CRM manager",
        "customer": True,
        "task": False,
        "escalate": "manager",
    },
    {
        "days": 60,
        "label": "Management review and contractual/legal escalation",
        "customer": False,
        "task": False,
        "escalate": "management",
    },
]


def schedule_for(project) -> list[dict]:
    return sorted(project.reminder_schedule or DEFAULT_SCHEDULE, key=lambda s: s["days"])


def describe(step: dict) -> str:
    d = step["days"]
    return (
        "On the due date"
        if d == 0
        else f"{-d} day{'s' if d != -1 else ''} before due"
        if d < 0
        else f"{d} day{'s' if d != 1 else ''} overdue"
    )
