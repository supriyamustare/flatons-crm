"""The demand letter in the company's format (Demand & Tax Invoice), filled for one demand.

(A) principal: everything due up to and including this stage, less what has been received towards it;
(B) taxes: CGST and SGST (half the project's GST rate each) on the same stages, less GST received;
(C) interest on delayed payment (the formula sheet, see demand_interest), plus GST on that interest.
Each payment covers a stage's consideration and GST in the stage's own ratio (a GST payment clears GST first)."""

import re
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.core.crypto import decrypt
from app.models.demand import Demand
from app.models.inventory import Building
from app.models.ledger import Ledger
from app.models.postsales import CoApplicant, CustomerProfile, PostSalesCase
from app.models.project_legal import ProjectBank, ProjectLegal
from app.services import demand_interest
from app.services import ledger as ledger_svc
from app.services.agreement_doc import BLANK, inr, slug
from app.services.cost_sheet import merged

TEMPLATES = Path(__file__).resolve().parent.parent / "demand_templates"
FOLDER = "demand_docs"


def template_for(project_name: str) -> Path | None:
    """The project's own demand format if one was uploaded, else the shared one."""
    for p in (
        Path(get_settings().file_storage_path) / "demand_templates" / f"{slug(project_name)}.docx",
        TEMPLATES / f"{slug(project_name)}.docx",
        TEMPLATES / "default.docx",
    ):
        if p.exists():
            return p
    return None


def money(x: float) -> str:
    """12,34,567.89"""
    x = round(float(x), 2)
    neg = x < 0
    rupees, paise = divmod(round(abs(x) * 100), 100)
    return f"{'-' if neg else ''}{inr(int(rupees)) if rupees else '0'}.{int(paise):02d}"


def figures(ledger: Ledger, receipts, stage_seq: int, as_of: date) -> dict:
    """(A) and (B): every stage demanded up to and including this one, less what was received towards it."""
    pays = demand_interest.stage_payments(receipts)
    due = gst_due = got = gst_got = 0
    for i in ledger.schedule:
        if i.seq > stage_seq or not (i.seq == stage_seq or ledger_svc.is_due(i, as_of)):
            continue
        # each payment covers consideration and GST in the stage's ratio (a GST payment: GST first)
        p, g = demand_interest.paid_split(i.amount, i.gst, pays.get(i.seq, []))
        due += i.amount
        gst_due += i.gst
        got += p
        gst_got += g
    cgst = gst_due // 2
    return {
        "due": due,
        "received": got,
        "A": due - got,
        "cgst": cgst,
        "sgst": gst_due - cgst,
        "gst_received": gst_got,
        "B": gst_due - gst_got,
    }


async def context(
    db, case: PostSalesCase, d: Demand, as_of: date, due_on: date | None = None
) -> dict:
    b = case.booking
    project = b.project
    t = merged(project.cost_sheet, None)
    ledger = await db.scalar(select(Ledger).where(Ledger.case_id == case.id))
    from app.services.demands import receipts_for

    f = figures(ledger, await receipts_for(db, case.id), d.stage_seq, as_of)
    interest = await demand_interest.for_demand(db, case, ledger, d, as_of)
    # interest still to be paid (after Interest receipts), split back into its consideration and GST parts
    share = interest["total"] / interest["accrued"] if interest["accrued"] else 0
    own_i = round(sum(r["own_interest"] for r in interest["rows"]) * share, 2)
    gst_i = round(interest["total"] - own_i, 2) if share else 0.0
    tax_rate = interest["gst_on_interest_rate"]
    tax_on_i = interest["gst_on_interest"]
    p = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == case.id))
    co = list(
        await db.scalars(
            select(CoApplicant).where(CoApplicant.case_id == case.id).order_by(CoApplicant.id)
        )
    )
    name = (p.legal_name if p and p.legal_name else None) or b.customer_name or b.lead.name
    legal = await db.scalar(select(ProjectLegal).where(ProjectLegal.project_id == project.id))
    bank = await db.get(ProjectBank, project.id)
    building = await db.get(Building, b.unit.building_id) if b.unit.building_id else None
    builder = (legal.developer_legal_name if legal and legal.developer_legal_name else None) or (
        project.developer.name if project.developer else BLANK
    )
    account = decrypt(bank.account_number_enc) if bank and bank.account_number_enc else BLANK
    acct = {
        "bank": (bank.bank_name if bank and bank.bank_name else BLANK),
        "account": account,
        "ifsc": (bank.ifsc if bank and bank.ifsc else BLANK),
        "type": "Escrow",
    }
    days = int(t.get("demand_due_days", 15))
    due_on = due_on or (as_of + timedelta(days=days))
    gst_pct = float(t.get("gst_pct", 5.0))
    address = (p.correspondence_address or p.permanent_address) if p else None
    return {
        "Date": as_of.strftime("%d-%m-%Y"),
        "Invoice_No": f"DMD-{d.id:05d}",
        "Name": " & ".join([name, *[c.name for c in co if c.name]]),
        "Dear": name,
        "Address": address or BLANK,
        "Phone": ((p.mobile if p and p.mobile else None) or b.lead.mobile or BLANK),
        "Unit": b.unit.unit_no,
        "Tower": building.name if building else BLANK,
        "Project": project.name,
        "Due_Days": days,
        "Due_Date": due_on.strftime("%d-%m-%Y"),
        "Half_GST": f"{gst_pct / 2:.2f}",
        "A": {"due": money(f["due"]), "received": money(f["received"]), "total": money(f["A"])},
        "B": {
            "cgst": money(f["cgst"]),
            "sgst": money(f["sgst"]),
            "received": money(f["gst_received"]),
            "total": money(f["B"]),
        },
        "C": {
            "own": money(own_i),
            "gst": money(gst_i),
            "gst_on_interest": money(tax_on_i),
            "total": money(own_i + gst_i + tax_on_i),
            "own_label": f"{interest['base_rate']:g}% + {interest['margin']:g}% = {interest['own_rate']:g}% per annum",
            "gst_rate": f"{interest['gst_rate']:g}",
            "gst_on_interest_rate": f"{tax_rate:g}",
        },
        "GSTIN": legal.gstin if legal and legal.gstin else BLANK,
        "Builder": builder,
        "Favoring": (bank.account_holder_name if bank and bank.account_holder_name else builder),
        "Account_No": account,
        "IFSC": acct["ifsc"],
        "accounts": {"unit": acct, "gst": acct, "interest": acct},
        "Site_Address": t.get("site_address") or project.location or "",
        "totals": {"A": f["A"], "B": f["B"], "C": round(own_i + gst_i + tax_on_i, 2)},
    }


def store(data: bytes, ext: str = "docx") -> str:
    import uuid

    folder = Path(get_settings().file_storage_path) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    (folder / name).write_bytes(data)
    return name


_DUE_RE = re.compile(r"i\.\s*e\.?\s*,?\s*by\s+(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", re.I)


def printed_due(path: Path) -> date | None:
    """The due date printed in a demand letter ("... within N days, i.e. by 15-12-2026 (calculated from
    the demand date) ..."): the date the customer was told, and the one interest counts from."""
    import zipfile

    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
    except (OSError, KeyError, zipfile.BadZipFile):
        return None
    text = " ".join(re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", " ", xml)).split())
    m = _DUE_RE.search(text)
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def path_of(stored: str) -> Path:
    folder = (Path(get_settings().file_storage_path) / FOLDER).resolve()
    p = (folder / stored).resolve()
    if p.parent != folder:
        raise ValueError("Invalid file")
    return p
