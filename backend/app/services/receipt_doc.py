"""Filling the payment receipt format for one receipt (docxtpl keeps the document's formatting).

The receipt splits each payment by milestone: towards the consideration (the agreement cost) first, then the
stage's GST, the way the ledger counts it. Statutory and other charges get their own rows; anything not yet
matched shows as an advance."""

from datetime import date
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.models.inventory import Building, Floor
from app.models.ledger import Ledger
from app.models.payment import Allocation, Receipt, ReceiptMode, ReceiptStatus
from app.models.postsales import CoApplicant, CustomerProfile, PostSalesCase
from app.models.project_legal import ProjectLegal
from app.services import ledger as ledger_svc
from app.services.agreement_doc import BLANK, floor_in_words, inr, rupees_in_words, slug

TEMPLATES = Path(__file__).resolve().parent.parent / "receipt_templates"
FOLDER = "receipt_docs"
MODES = {
    ReceiptMode.cheque: "Cheque",
    ReceiptMode.dd: "Demand draft",
    ReceiptMode.neft: "NEFT",
    ReceiptMode.rtgs: "RTGS",
    ReceiptMode.imps: "IMPS",
    ReceiptMode.upi: "UPI",
    ReceiptMode.card: "Card",
    ReceiptMode.cash: "Cash",
    ReceiptMode.other: "Other",
}


def template_for(project_name: str) -> Path | None:
    """The project's own receipt format if one was uploaded, else the shared one."""
    for p in (
        Path(get_settings().file_storage_path) / "receipt_templates" / f"{slug(project_name)}.docx",
        TEMPLATES / f"{slug(project_name)}.docx",
        TEMPLATES / "default.docx",
    ):
        if p.exists():
            return p
    return None


def _amt(n: int) -> str:
    return inr(n) if n else "0"


async def rows_for(db, r: Receipt) -> list[dict]:
    """This receipt by milestone. Earlier confirmed receipts on the same stage count first, so the split between
    consideration and GST continues where they left off."""
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == r.case_id))
    stages = {i.seq: i for i in (ledger.schedule if ledger else [])}
    earlier: dict[int, int] = {}
    for seq, amount in await db.execute(
        select(Allocation.stage_seq, Allocation.amount)
        .join(Receipt, Receipt.id == Allocation.receipt_id)
        .where(
            Receipt.case_id == r.case_id,
            Receipt.id < r.id,
            Receipt.status == ReceiptStatus.confirmed,
            Allocation.stage_seq.is_not(None),
        )
    ):
        earlier[seq] = earlier.get(seq, 0) + amount
    out = []
    allocs = sorted(
        r.allocations, key=lambda a: (a.stage_seq is None, a.stage_seq or 0, str(a.charge_head))
    )
    for a in allocs:
        if a.stage_seq is not None:
            item = stages.get(a.stage_seq)
            room = max(0, (item.amount if item else a.amount) - earlier.get(a.stage_seq, 0))
            gst_room = max(
                0,
                (item.gst if item else 0)
                - max(0, earlier.get(a.stage_seq, 0) - (item.amount if item else 0)),
            )
            if r.source == "gst":  # a GST payment pays the stage's GST first
                cons = max(0, a.amount - gst_room)
                cons = min(cons, room)
            else:
                cons = min(a.amount, room)
            earlier[a.stage_seq] = earlier.get(a.stage_seq, 0) + a.amount
            out.append(
                {
                    "name": item.name if item else f"Stage {a.stage_seq}",
                    "cons": cons,
                    "gst": a.amount - cons,
                }
            )
        else:
            out.append(
                {
                    "name": ledger_svc.HEAD_LABELS.get(a.charge_head, str(a.charge_head)),
                    "cons": a.amount,
                    "gst": 0,
                }
            )
    rest = r.amount - sum(a.amount for a in r.allocations)
    if rest > 0:
        out.append({"name": "Advance (to be adjusted)", "cons": rest, "gst": 0})
    return out


async def context(db, case: PostSalesCase, r: Receipt, receipt_no: str) -> dict:
    b = case.booking
    u = b.unit
    p = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == case.id))
    co = list(
        await db.scalars(
            select(CoApplicant).where(CoApplicant.case_id == case.id).order_by(CoApplicant.id)
        )
    )
    legal = await db.scalar(select(ProjectLegal).where(ProjectLegal.project_id == b.project_id))
    floor = await db.get(Floor, u.floor_id) if u.floor_id else None
    building = await db.get(Building, u.building_id) if u.building_id else None
    name = (p.legal_name if p and p.legal_name else None) or b.customer_name or b.lead.name
    names = " & ".join([name, *[c.name for c in co if c.name]])
    mobile = (p.mobile if p and p.mobile else None) or b.lead.mobile or ""
    mobile = mobile.removeprefix("+91").strip()
    rows = await rows_for(db, r)
    builder = (legal.developer_legal_name if legal and legal.developer_legal_name else None) or (
        b.project.developer.name if b.project.developer else BLANK
    )
    particulars = ", ".join(
        x
        for x in [
            r.bank_name,
            "Home loan disbursement"
            if r.source == "loan"
            else "GST"
            if r.source == "gst"
            else "TDS u/s 194-IA deposited by the purchaser"
            if r.source == "tds"
            else None,
            r.payer_name,
        ]
        if x
    )
    words = rupees_in_words(r.amount).removesuffix(" Only")
    return {
        "Name": names,
        "Mobile": mobile or BLANK,
        "Date": r.received_on.strftime("%d-%m-%Y"),
        "Receipt_No": receipt_no,
        "Project": b.project.name,
        "Site_Address": b.project.location or "",
        "Building": building.name if building else BLANK,
        "Flat_no": u.unit_no,
        "Floor": floor_in_words(floor.number if floor else None),
        "rows": [
            {
                "name": x["name"],
                "cons": _amt(x["cons"]),
                "gst": _amt(x["gst"]),
                "interest": "0",
                "admin": "0",
                "gst_ab": "0",
                "total": _amt(x["cons"] + x["gst"]),
            }
            for x in rows
        ],
        "t": {
            "cons": _amt(sum(x["cons"] for x in rows)),
            "gst": _amt(sum(x["gst"] for x in rows)),
            "interest": "0",
            "admin": "0",
            "gst_ab": "0",
            "total": _amt(r.amount),
        },
        "Amount_words": words,
        "GSTIN": (legal.gstin if legal and legal.gstin else BLANK),
        "Mode": MODES.get(r.mode, str(r.mode)),
        "Particulars": particulars or "-",
        "Instrument_Date": r.received_on.strftime("%d-%m-%Y"),
        "Instrument_No": r.reference or "-",
        "Amount": inr(r.amount),
        "Builder": builder,
        "Builder_Address": "Builder Address: "
        + (legal.registered_address if legal and legal.registered_address else BLANK),
        "CIN": (legal.cin if legal and legal.cin else "-"),
    }


def store(data: bytes, ext: str = "docx") -> str:
    import uuid

    folder = Path(get_settings().file_storage_path) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    (folder / name).write_bytes(data)
    return name


def path_of(stored: str) -> Path:
    folder = (Path(get_settings().file_storage_path) / FOLDER).resolve()
    p = (folder / stored).resolve()
    if p.parent != folder:
        raise ValueError("Invalid file")
    return p


def today_ist() -> date:
    from datetime import UTC, datetime, timedelta, timezone

    return datetime.now(UTC).astimezone(timezone(timedelta(hours=5, minutes=30))).date()
