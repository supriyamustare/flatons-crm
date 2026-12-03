"""Filling a project's Word agreement template for one customer (docxtpl keeps the document's formatting)."""

import io
import json
import re
import uuid
from datetime import date
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.models.inventory import Building, Floor
from app.models.ledger import Ledger
from app.models.postsales import CoApplicant, CustomerProfile, PostSalesCase
from app.services import ledger as ledger_svc

TEMPLATES = Path(__file__).resolve().parent.parent / "agreement_templates"
FOLDER = "agreement_docs"
BLANK = "______"
_ONES = [
    "",
    "One",
    "Two",
    "Three",
    "Four",
    "Five",
    "Six",
    "Seven",
    "Eight",
    "Nine",
    "Ten",
    "Eleven",
    "Twelve",
    "Thirteen",
    "Fourteen",
    "Fifteen",
    "Sixteen",
    "Seventeen",
    "Eighteen",
    "Nineteen",
]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]
_ORD = {
    "One": "First",
    "Two": "Second",
    "Three": "Third",
    "Five": "Fifth",
    "Eight": "Eighth",
    "Nine": "Ninth",
    "Twelve": "Twelfth",
}


def _below_100(n: int) -> str:
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))


def _below_1000(n: int) -> str:
    h, r = divmod(n, 100)
    return " ".join(
        p for p in ((_ONES[h] + " Hundred") if h else "", _below_100(r) if r else "") if p
    )


def rupees_in_words(n: int) -> str:
    """Indian style: 3953960 -> 'Thirty Nine Lakh Fifty Three Thousand Nine Hundred Sixty Only'."""
    n = int(n)
    if n <= 0:
        return "Zero Only"
    crore, n = divmod(n, 10_000_000)
    lakh, n = divmod(n, 100_000)
    thousand, rest = divmod(n, 1000)
    parts = [
        f"{_below_1000(crore)} Crore" if crore else "",
        f"{_below_100(lakh)} Lakh" if lakh else "",
        f"{_below_100(thousand)} Thousand" if thousand else "",
        _below_1000(rest) if rest else "",
    ]
    return " ".join(p for p in parts if p) + " Only"


def floor_in_words(n: int | None) -> str:
    """0 -> Ground, 1 -> First, 22 -> Twenty Second."""
    if n is None:
        return BLANK
    if n == 0:
        return "Ground"
    words = _below_100(n).split(" ")
    last = words[-1]
    words[-1] = _ORD.get(last) or (last[:-1] + "ieth" if last.endswith("y") else last + "th")
    return " ".join(words)


def inr(n: int) -> str:
    s = str(int(n))
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join([*parts, tail]) if parts else tail


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def template_for(project_name: str) -> tuple[Path, dict] | None:
    """The agreement draft for a project: its own uploaded one, else its own shipped one, else the default draft
    (default.docx), which every project uses."""
    s = slug(project_name)
    candidates = [
        (
            Path(get_settings().file_storage_path) / "agreement_templates" / f"{s}.docx",
            TEMPLATES / f"{s}.json",
        ),
        (TEMPLATES / f"{s}.docx", TEMPLATES / f"{s}.json"),
        (TEMPLATES / "default.docx", TEMPLATES / "default.json"),
    ]
    for docx, meta_file in candidates:
        if docx.exists():
            meta = json.loads(meta_file.read_text()) if meta_file.exists() else {}
            if not meta and (TEMPLATES / "default.json").exists():
                meta = json.loads((TEMPLATES / "default.json").read_text())
            return docx, meta
    return None


def _age(dob: date | None, today: date) -> str:
    if not dob:
        return BLANK
    return str(today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day)))


def _split(total: int, pcts: list[float]) -> list[str]:
    """Each stage's share of the agreement cost; the rounding goes into the last stage so the total matches."""
    amounts = [round(total * p / 100) for p in pcts]
    if amounts:
        amounts[-1] += total - sum(amounts)
    return [inr(a) for a in amounts]


async def context(db, case: PostSalesCase, meta: dict, today: date) -> dict:
    b = case.booking
    u = b.unit
    profile = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == case.id))
    co = list(
        await db.scalars(
            select(CoApplicant).where(CoApplicant.case_id == case.id).order_by(CoApplicant.id)
        )
    )
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case.id))
    cost = ledger_svc.totals(ledger).agreement_value if ledger else int(b.agreed_price or 0)
    floor = await db.get(Floor, u.floor_id) if u.floor_id else None
    building = await db.get(Building, u.building_id) if u.building_id else None
    carpet = round(float(u.carpet_sqft) / 10.7639, 2) if u.carpet_sqft else None
    p = profile
    address = (p.correspondence_address or p.permanent_address) if p else None
    first = co[0] if co else None
    pcts = meta.get("payment_percentages") or []
    return {
        "Name": (p.legal_name if p and p.legal_name else b.customer_name or b.lead.name),
        "Age": _age(p.date_of_birth if p else None, today),
        "Occupation": BLANK,
        "Address": address or BLANK,
        "PAN_No": (p.pan if p and p.pan else BLANK),
        "Contact_No": (p.mobile if p and p.mobile else b.lead.mobile or BLANK),
        "E_Mail": (p.email if p and p.email else b.lead.email or BLANK),
        "co": first is not None,
        "M_2_Name": first.name if first else "",
        "Age1": _age(first.date_of_birth, today) if first else "",
        "Occupation1": BLANK,
        "Address1": address or BLANK,
        "PAN_No1": (first.pan or BLANK) if first else "",
        "Contact_No1": (first.mobile or BLANK) if first else "",
        "E_Mail1": (first.email or BLANK) if first else "",
        "Project": b.project.name.upper(),
        "Building": building.name if building else BLANK,
        "Flat_no": u.unit_no,
        "Floor": floor_in_words(floor.number if floor else None),
        "Carpet": f"{carpet:.2f}" if carpet else BLANK,
        "Open_Balcony_": BLANK,
        "Total_Carpet": f"{carpet:.2f}" if carpet else BLANK,
        "Parking": "One Covered",
        "Agreement_Cost_": inr(cost) if cost else BLANK,
        "Agreement_cost_word": rupees_in_words(cost) if cost else BLANK,
        "Maintanance_amount": BLANK,
        "Maintanance_amount_word": BLANK,
        "pay": _split(cost, pcts) if cost else [BLANK] * len(pcts),
        "pay_total": inr(cost) if cost else BLANK,
    }


def render(template: Path, ctx: dict) -> bytes:
    from docxtpl import DocxTemplate

    doc = DocxTemplate(str(template))
    doc.render(ctx, autoescape=True)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def store(data: bytes, ext: str = "docx") -> str:
    """Save a version's file; returns its stored name."""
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
