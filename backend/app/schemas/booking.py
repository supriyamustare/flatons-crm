from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.booking import BookingStatus, PaymentMode, PaymentPreference
from app.models.inventory import UnitType
from app.models.lead import LeadStatus
from app.schemas.channel_partner import PartnerBrief
from app.schemas.common import LongText, PlainText
from app.schemas.project import ProjectBrief
from app.schemas.user import UserBrief

Rupees = Annotated[int, Field(ge=0, le=10_000_000_000)]
Short = Annotated[PlainText, StringConstraints(max_length=150)]


Phone = Annotated[PlainText, StringConstraints(max_length=20, pattern=r"^[0-9+()\- ]{6,20}$")]
Email = Annotated[
    PlainText, StringConstraints(max_length=254, pattern=r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
]


class CustomerDetails(BaseModel):
    """Who the flat is booked for, and how they will pay. Bank details only with a bank loan."""

    model_config = ConfigDict(extra="forbid")
    customer_name: Short | None = None
    applicant_name: Short | None = None
    customer_mobile: Phone | None = None
    customer_email: Email | None = None
    customer_address: Annotated[PlainText, StringConstraints(max_length=500)] | None = None
    payment_preference: PaymentPreference | None = None
    bank_name: Short | None = None
    banker_name: Short | None = None
    banker_phone: Phone | None = None

    @model_validator(mode="after")
    def _bank(self) -> "CustomerDetails":
        if self.payment_preference != PaymentPreference.bank_loan and (
            self.bank_name or self.banker_name or self.banker_phone
        ):
            raise ValueError("Bank details only apply to bank payment")
        return self


OWNERSHIP = Literal["individual", "joint", "company", "partnership", "huf", "trust", "other"]
ENTITIES = ("company", "partnership", "huf", "trust", "other")
PLAN_TYPES = {
    "construction_linked": "Construction-linked",
    "time_linked": "Time-linked",
    "down_payment": "Down-payment",
    "subvention": "Subvention",
    "other": "Other approved plan",
}
PARKING_TYPES = {
    "covered": "Covered",
    "open": "Open",
    "stilt": "Stilt",
    "basement": "Basement",
    "podium": "Podium",
    "mechanical": "Mechanical / stack",
    "none": "No parking",
}
PARKING_STATUS = {
    "allotted": "Allotted",
    "requested": "Requested",
    "waitlisted": "Waitlisted",
    "not_applicable": "Not applicable",
}
Pct = Annotated[Decimal, Field(gt=0, le=100, max_digits=5, decimal_places=2)]
SourceId = Annotated[PlainText, StringConstraints(max_length=60)]


class CoApplicantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[PlainText, StringConstraints(min_length=2, max_length=200)]
    relation: Annotated[PlainText, StringConstraints(max_length=60)] | None = None
    mobile: Phone | None = None
    email: Email | None = None
    date_of_birth: date | None = None
    ownership_pct: Pct | None = None


class HandoverDetails(BaseModel):
    """Stage 1 of the post-sales spec: what sales hands over, so post-sales needn't re-enter it."""

    model_config = ConfigDict(extra="forbid")
    ownership_type: OWNERSHIP | None = None
    entity_name: Annotated[PlainText, StringConstraints(max_length=200)] | None = None
    customer_dob: date | None = None
    primary_share_pct: Pct | None = None
    co_applicants: Annotated[list[CoApplicantIn], Field(max_length=5)] = []
    sales_manager_id: int | None = None
    payment_plan_type: (
        Literal["construction_linked", "time_linked", "down_payment", "subvention", "other"] | None
    ) = None
    payment_plan_note: Annotated[PlainText, StringConstraints(max_length=500)] | None = None
    parking_type: (
        Literal["covered", "open", "stilt", "basement", "podium", "mechanical", "none"] | None
    ) = None
    parking_status: Literal["allotted", "requested", "waitlisted", "not_applicable"] | None = None
    discount_amount: Rupees | None = None
    discount_note: Annotated[PlainText, StringConstraints(max_length=500)] | None = None
    source_crm_id: SourceId | None = None
    erp_id: SourceId | None = None
    accounting_code: SourceId | None = None

    @model_validator(mode="after")
    def _rules(self) -> "HandoverDetails":
        if (
            self.ownership_type in ENTITIES
            and self.ownership_type != "other"
            and not (self.entity_name or "").strip()
        ):
            raise ValueError("Enter the name of the company, firm, HUF or trust")
        if self.ownership_type == "joint":
            shares = [self.primary_share_pct, *(c.ownership_pct for c in self.co_applicants)]
            if any(x is not None for x in shares) and sum(x or 0 for x in shares) != 100:
                raise ValueError("Ownership shares must add up to 100%")
        elif self.ownership_type is not None and self.primary_share_pct is not None:
            raise ValueError("Ownership shares are only for joint ownership")
        if self.discount_amount and not (self.discount_note or "").strip():
            raise ValueError("Say what the discount is and who approved it")
        if self.customer_dob and self.customer_dob >= date.today():
            raise ValueError("Check the date of birth")
        return self


def reference_problem(mode, reference: str | None) -> str | None:
    """Any payment mode except cash needs its reference: the cheque number, or the UTR / transaction
    reference."""
    if mode is None or getattr(mode, "value", mode) == "cash":
        return None
    if reference and len(reference.strip()) >= 3:
        return None
    return (
        "Enter the cheque number"
        if getattr(mode, "value", mode) == "cheque"
        else "Enter the payment reference (UTR or transaction ID)"
    )


class BookingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lead_id: int
    unit_id: int
    booking_date: date
    agreed_price: Annotated[int, Field(gt=0, le=10_000_000_000)]
    booking_amount: Rupees = 0
    payment_mode: PaymentMode | None = None
    payment_reference: Annotated[PlainText, StringConstraints(max_length=100)] | None = None
    channel_partner: Short | None = None
    notes: LongText | None = None
    commitments: LongText | None = None  # promised at booking; shown in the welcome email
    sales_exec_id: int | None = (
        None  # managers/admins may credit someone else; default: the lead's owner
    )

    customer: CustomerDetails | None = None

    @model_validator(mode="after")
    def _amounts(self) -> "BookingCreate":
        if self.booking_amount > self.agreed_price:
            raise ValueError("The booking amount can't be more than the agreed price")
        problem = reference_problem(self.payment_mode, self.payment_reference)
        if problem:
            raise ValueError(problem)
        return self


class BookingUpdate(BaseModel):
    """Managers and admins correct details. The flat can't change: cancel and book again."""

    model_config = ConfigDict(extra="forbid")
    booking_date: date | None = None
    agreed_price: Annotated[int, Field(gt=0, le=10_000_000_000)] | None = None
    booking_amount: Rupees | None = None
    payment_mode: PaymentMode | None = None
    payment_reference: Annotated[PlainText, StringConstraints(max_length=100)] | None = None
    channel_partner: Short | None = None
    notes: LongText | None = None
    commitments: LongText | None = None
    sales_exec_id: int | None = None
    commission_expected: Rupees | None = None
    commission_received: Rupees | None = None


class BookingCancel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[PlainText, StringConstraints(min_length=3, max_length=255)]


class BookingLead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    lead_code: str
    name: str
    mobile: str
    email: str | None
    city: str | None


class BookingUnit(BaseModel):
    id: int
    unit_no: str
    unit_type: UnitType
    building: str | None
    floor_number: int | None
    carpet_sqft: Decimal | None
    builtup_sqft: Decimal | None
    address_note: str | None


class BookingEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    at: datetime
    action: str
    actor: UserBrief | None
    details: dict[str, Any] | None


class BookingOut(BaseModel):
    id: int
    booking_code: str
    status: BookingStatus
    lead: BookingLead
    project: ProjectBrief
    unit: BookingUnit
    booking_date: date
    agreement_date: date | None = None
    agreed_price: int
    booking_amount: int
    balance: int  # agreed price - booking amount (payment demands come in Phase 3)
    payment_mode: PaymentMode | None
    payment_reference: str | None
    channel_partner: str | None
    partner: PartnerBrief | None = None
    commission_pct: Decimal | None
    commission_expected: int | None
    commission_received: int
    commitments: str | None = None
    notes: str | None
    sales_exec: UserBrief | None
    sales_manager: UserBrief | None = None
    handover: dict[str, Any] = {}  # Stage 1 details, as HandoverDetails plus labels
    recorded_by: UserBrief | None
    customer: CustomerDetails
    created_at: datetime
    cancelled_at: datetime | None
    cancellation_reason: str | None
    history: list[BookingEventOut] = []


class MissingDetails(BaseModel):
    """A lead marked Booked (by status, or before bookings existed) with no booking record."""

    lead_id: int
    lead_code: str
    name: str
    mobile: str
    project: ProjectBrief | None
    assigned_to: UserBrief | None
    booked_since: datetime
    status: LeadStatus = LeadStatus.booked


class BookingTotals(BaseModel):
    count: int
    agreed_value: int
    booking_amount: int
    commission_expected: int
    commission_received: int


class BookingQuery(BaseModel):
    status: BookingStatus | None = BookingStatus.booked
    project_id: int | None = None
    sales_exec_id: int | None = None
    date_from: date | None = None
    date_to: date | None = None
    page: Annotated[int, Field(ge=1)] = 1
    page_size: Annotated[int, Field(ge=1, le=100)] = 50


class BookingPage(BaseModel):
    items: list[BookingOut]
    total: int
    page: int
    page_size: int
    totals: BookingTotals
    missing_details: list[MissingDetails]
