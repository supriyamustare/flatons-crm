"""Reading bank statements (CSV or Excel) and matching their credits to receipts.

Column names differ between banks, so the header row is found by name (Date / Txn Date, Narration / Description /
Particulars, Chq./Ref.No. / UTR, Deposit / Credit, Withdrawal / Debit, Balance; or one Amount column with a Cr/Dr
column). Only credits (money in) are kept. Each line gets a fingerprint (date, amount, reference, narration, balance,
and its position among identical lines in the file) so importing the same statement, or an overlapping one, never
stores a transaction twice."""

import csv
import hashlib
import io
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

HEADERS = {
    "date": (
        "txn date",
        "transaction date",
        "tran date",
        "date",
        "posting date",
        "txn. date",
        "trans date",
    ),
    "value_date": ("value date", "value dt", "val date"),
    "narration": (
        "narration",
        "description",
        "particulars",
        "transaction details",
        "transaction remarks",
        "remarks",
        "details",
    ),
    "reference": (
        "chq./ref.no.",
        "chq/ref no",
        "chq / ref no",
        "chq./ref. no.",
        "ref no./cheque no.",
        "cheque no",
        "chq no",
        "chq. no.",
        "ref no",
        "reference no",
        "reference",
        "utr",
        "utr no",
        "cheque/reference no",
    ),
    "credit": (
        "deposit amt.",
        "deposit amt",
        "deposit",
        "deposits",
        "credit",
        "credit amount",
        "credit amt",
        "cr amount",
        "cr",
    ),
    "debit": (
        "withdrawal amt.",
        "withdrawal amt",
        "withdrawal",
        "withdrawals",
        "debit",
        "debit amount",
        "debit amt",
        "dr amount",
        "dr",
    ),
    "amount": ("amount", "transaction amount", "amount (inr)", "amt"),
    "type": ("cr/dr", "dr/cr", "type", "transaction type", "credit/debit"),
    "balance": ("balance", "closing balance", "balance amt", "available balance", "balance (inr)"),
}


class StatementError(ValueError):
    pass


@dataclass
class Line:
    txn_date: date
    value_date: date | None
    narration: str
    reference: str | None
    amount_paise: int  # positive: credit
    balance_paise: int | None
    fingerprint: str = ""


def _norm(h) -> str:
    return re.sub(r"\s+", " ", str(h or "").strip().lower())


def read_rows(data: bytes, file_name: str) -> list[list]:
    name = file_name.lower()
    if name.endswith((".xlsx", ".xlsm")):
        import openpyxl

        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001 - any parse failure
            raise StatementError("That Excel file couldn't be read") from exc
        ws = wb.worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    if name.endswith((".csv", ".txt")):
        text = None
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        return [row for row in csv.reader(io.StringIO(text), dialect)]
    raise StatementError("Upload the statement as CSV or Excel (.xlsx)")


def _find(header: list[str], names) -> int | None:
    for n in names:
        if n in header:
            return header.index(n)
    return None


def columns(rows: list[list]) -> tuple[int, dict[str, int | None]]:
    """The header row and where each column is."""
    for i, row in enumerate(rows[:40]):
        header = [_norm(c) for c in row]
        cols = {k: _find(header, names) for k, names in HEADERS.items()}
        if cols["date"] is None and cols["value_date"] is not None:
            cols["date"] = cols["value_date"]
        has_amounts = cols["credit"] is not None or cols["amount"] is not None
        if cols["date"] is not None and has_amounts and cols["narration"] is not None:
            return i, cols
    raise StatementError(
        "Couldn't find the statement's header row: it needs a date, a narration/description and a deposit/credit "
        "(or amount) column"
    )


DATE_FORMATS = (
    "%d/%m/%Y",
    "%d/%m/%y",
    "%d-%m-%Y",
    "%d-%m-%y",
    "%d-%b-%Y",
    "%d-%b-%y",
    "%d %b %Y",
    "%d %b %y",
    "%Y-%m-%d",
    "%d.%m.%Y",
    "%d.%m.%y",
    "%d/%b/%Y",
    "%b %d, %Y",
    "%d-%B-%Y",
    "%d %B %Y",
)


def parse_date(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = (
        str(v).strip().split(" ")[0]
        if re.match(r"^\d{4}-\d{2}-\d{2} \d", str(v).strip())
        else str(v).strip()
    )
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None


def parse_money(v) -> int | None:
    """Rupees (text or number) to paise; None when empty."""
    if v is None:
        return None
    if isinstance(v, (int, float, Decimal)):
        return int((Decimal(str(v)) * 100).quantize(Decimal("1")))
    s = (
        str(v)
        .strip()
        .replace(",", "")
        .replace("₹", "")
        .replace("INR", "")
        .replace("Rs.", "")
        .strip()
    )
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()").strip()
    s = re.sub(r"\s*(cr|dr)\.?$", "", s, flags=re.I)
    if s in ("", "-", "0.00-"):
        return None
    try:
        p = int((Decimal(s) * 100).quantize(Decimal("1")))
    except InvalidOperation:
        return None
    return -p if neg else p


REF_TOKEN = re.compile(r"[A-Z0-9]{8,30}")


def references_in(text: str) -> list[str]:
    """UTR / cheque-like tokens in a narration (letters and digits, at least one digit)."""
    return [t for t in REF_TOKEN.findall((text or "").upper()) if any(ch.isdigit() for ch in t)]


def parse(data: bytes, file_name: str) -> tuple[list[Line], int, int]:
    """Credit lines, number of lines read, number of debits skipped."""
    rows = read_rows(data, file_name)
    h, c = columns(rows)
    out: list[Line] = []
    read = debits = 0
    seen: dict[str, int] = {}
    for row in rows[h + 1 :]:

        def cell(k, row=row):
            i = c.get(k)
            return row[i] if i is not None and i < len(row) else None

        d = parse_date(cell("date"))
        if d is None:
            continue  # blank lines, totals, footers
        read += 1
        credit = parse_money(cell("credit")) if c["credit"] is not None else None
        debit = parse_money(cell("debit")) if c["debit"] is not None else None
        if credit is None and c["amount"] is not None:
            amt = parse_money(cell("amount"))
            kind = _norm(cell("type"))
            raw = str(cell("amount") or "").lower()
            if amt is not None and (kind.startswith("cr") or kind == "c" or raw.endswith("cr")):
                credit = amt
            elif amt is not None and (
                kind.startswith("dr") or kind == "d" or raw.endswith("dr") or amt < 0
            ):
                debit = abs(amt)
            elif amt is not None and not kind:
                credit = amt if amt > 0 else None
                debit = abs(amt) if amt < 0 else None
        if not credit or credit <= 0:
            if debit:
                debits += 1
            continue
        narration = re.sub(r"\s+", " ", str(cell("narration") or "")).strip()[:500]
        ref = str(cell("reference") or "").strip().upper()
        ref = None if ref in ("", "0", "-", "NONE") else ref[:100]
        if isinstance(cell("reference"), float) and cell("reference").is_integer():
            ref = str(int(cell("reference")))
        bal = parse_money(cell("balance")) if c["balance"] is not None else None
        line = Line(d, parse_date(cell("value_date")), narration, ref, credit, bal)
        base = f"{d.isoformat()}|{credit}|{ref or ''}|{narration.upper()}|{bal if bal is not None else ''}"
        n = seen.get(base, 0)
        seen[base] = n + 1
        line.fingerprint = hashlib.sha256(f"{base}#{n}".encode()).hexdigest()
        out.append(line)
    if read == 0:
        raise StatementError("No transactions were found under the header row")
    return out, read, debits


def same_reference(receipt_ref: str | None, txn_ref: str | None, narration: str) -> bool:
    """A receipt's UTR / cheque number appears as the transaction's reference or in its narration."""
    r = (receipt_ref or "").strip().upper()
    if len(r) < 5:
        return False
    if txn_ref and (txn_ref.upper() == r or txn_ref.upper().lstrip("0") == r.lstrip("0")):
        return True
    return r in references_in(narration) or r.lstrip("0") in [
        t.lstrip("0") for t in references_in(narration)
    ]


def near(a: date, b: date, days: int = 7) -> bool:
    return abs((a - b).days) <= days


def mode_from(narration: str) -> str:
    n = narration.upper()
    for key, mode in (
        ("RTGS", "rtgs"),
        ("NEFT", "neft"),
        ("IMPS", "imps"),
        ("UPI", "upi"),
        ("CHQ", "cheque"),
        ("CHEQUE", "cheque"),
        ("CLG", "cheque"),
        ("CASH", "cash"),
    ):
        if key in n:
            return mode
    return "neft"


__all__ = [
    "Line",
    "StatementError",
    "parse",
    "same_reference",
    "near",
    "mode_from",
    "references_in",
    "timedelta",
]
