"""Pay-application vs. field-verification / material-invoice reconciliation.

Pure, deterministic logic (no AI). Money uses Decimal and is rounded to cents.

Input A - Schedule of Values / pay application (AIA G703 continuation-sheet columns):
    item_no, description, scheduled_value, work_completed_previous,
    work_completed_this_period, materials_presently_stored[, retainage_pct]

Input B - field verification and vendor invoices (one or more rows per item):
    item_no, field_verified_pct, vendor, invoice_number, invoice_date,
    invoice_amount[, material_description]
"""
from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")

SOV_ALIASES = {
    "item_no": ["item_no", "item", "item no", "a", "item number"],
    "description": ["description", "description of work", "b"],
    "scheduled_value": ["scheduled_value", "scheduled value", "c"],
    "work_completed_previous": ["work_completed_previous", "from previous application", "previous", "d"],
    "work_completed_this_period": ["work_completed_this_period", "this period", "e"],
    "materials_presently_stored": ["materials_presently_stored", "materials stored", "stored", "f"],
    "retainage_pct": ["retainage_pct", "retainage %", "retainage"],
}
FIELD_ALIASES = {
    "item_no": ["item_no", "item", "item no"],
    "field_verified_pct": ["field_verified_pct", "field verified %", "verified_pct", "field_pct"],
    "vendor": ["vendor", "supplier"],
    "invoice_number": ["invoice_number", "invoice no", "invoice #", "invoice"],
    "invoice_date": ["invoice_date", "date"],
    "invoice_amount": ["invoice_amount", "amount"],
    "material_description": ["material_description", "material", "description"],
}


class ReconciliationError(ValueError):
    pass


def money(value) -> Decimal:
    if value is None:
        return Decimal("0")
    s = str(value).strip().replace("$", "").replace(",", "")
    if s in ("", "-"):
        return Decimal("0")
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    try:
        return Decimal(s)
    except InvalidOperation as e:
        raise ReconciliationError(f"Not a number: {value!r}") from e


def pct(value) -> Decimal | None:
    if value is None:
        return None
    s = str(value).strip().replace("%", "")
    if s == "":
        return None
    try:
        return Decimal(s)
    except InvalidOperation as e:
        raise ReconciliationError(f"Not a percentage: {value!r}") from e


def _parse_date(value: str) -> date | None:
    s = (value or "").strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def _norm_key(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def normalize_invoice_number(s: str) -> str:
    """INV-000123, inv 123 and #123 all normalize to '123' (prefix letters dropped
    only when followed by digits)."""
    t = re.sub(r"[^A-Za-z0-9]", "", (s or "").upper())
    m = re.fullmatch(r"(?:INV|INVOICE|NO)?0*(\d+)", t)
    return m.group(1) if m else t.lstrip("0")


def normalize_vendor(s: str) -> str:
    t = re.sub(r"[^a-z0-9 ]", "", (s or "").lower())
    t = re.sub(r"\b(llc|inc|co|corp|company|ltd)\b", "", t)
    return re.sub(r"\s+", " ", t).strip()


def _read_rows(text: str, aliases: dict[str, list[str]], required: list[str], label: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    if not reader.fieldnames:
        raise ReconciliationError(f"{label}: the file is empty")
    header_map: dict[str, str] = {}
    for raw in reader.fieldnames:
        k = _norm_key(raw)
        for canon, names in aliases.items():
            if k in names and canon not in header_map.values():
                header_map[raw] = canon
                break
    missing = [r for r in required if r not in header_map.values()]
    if missing:
        raise ReconciliationError(f"{label}: missing column(s): {', '.join(missing)}")
    rows = []
    for raw_row in reader:
        row = {header_map[k]: (v or "").strip() for k, v in raw_row.items() if k in header_map}
        if not any(row.values()):
            continue
        rows.append(row)
    return rows


def parse_sov_csv(text: str) -> list[dict]:
    return _read_rows(text, SOV_ALIASES, ["item_no", "description", "scheduled_value",
                                          "work_completed_previous", "work_completed_this_period"], "Pay application CSV")


def parse_field_csv(text: str) -> list[dict]:
    return _read_rows(text, FIELD_ALIASES, ["item_no", "field_verified_pct"], "Field verification / invoice CSV")


@dataclass
class Flag:
    code: str
    severity: str  # High | Medium | Info
    item_no: str
    message: str


@dataclass
class LineResult:
    item_no: str
    description: str
    scheduled_value: Decimal
    billed_to_date: Decimal
    billed_pct: Decimal
    field_verified_pct: Decimal | None
    field_verified_value: Decimal | None
    variance_pct_points: Decimal | None
    variance_amount: Decimal | None
    materials_stored: Decimal
    invoiced_amount: Decimal
    balance_to_finish: Decimal
    retainage: Decimal
    flags: list[str] = field(default_factory=list)


def _m(d: Decimal) -> str:
    return f"${_q(d):,.2f}"


def _q(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def reconcile(sov_rows: list[dict], field_rows: list[dict], threshold_pct: float = 10.0,
              default_retainage_pct: float = 10.0, duplicate_window_days: int = 30) -> dict:
    """Return a JSON-serializable reconciliation result."""
    threshold = Decimal(str(threshold_pct))
    flags: list[Flag] = []

    # ---- field verification per item ------------------------------------
    verified: dict[str, Decimal] = {}
    invoices_by_item: dict[str, Decimal] = defaultdict(Decimal)
    invoices: list[dict] = []
    for r in field_rows:
        item = r["item_no"]
        p = pct(r.get("field_verified_pct"))
        if p is not None:
            if item in verified and verified[item] != p:
                flags.append(Flag("CONFLICTING_FIELD_PCT", "Medium", item,
                                  f"Item {item}: field-verified % reported as both {verified[item]}% and {p}%; the higher value was used."))
                verified[item] = max(verified[item], p)
            else:
                verified[item] = p
        if r.get("invoice_number") or r.get("invoice_amount"):
            amt = money(r.get("invoice_amount"))
            invoices_by_item[item] += amt
            invoices.append({
                "item_no": item, "vendor": r.get("vendor", ""), "invoice_number": r.get("invoice_number", ""),
                "invoice_date": r.get("invoice_date", ""), "invoice_amount": amt,
            })

    # ---- duplicate invoice detection -----------------------------------
    by_vendor_number: dict[tuple[str, str], list[dict]] = defaultdict(list)
    by_number: dict[str, set[str]] = defaultdict(set)
    for inv in invoices:
        n = normalize_invoice_number(inv["invoice_number"])
        v = normalize_vendor(inv["vendor"])
        if n:
            by_vendor_number[(v, n)].append(inv)
            by_number[n].add(v)
    duplicate_groups = []
    for (v, n), group in by_vendor_number.items():
        if len(group) > 1:
            items = sorted({g["item_no"] for g in group})
            total = sum((g["invoice_amount"] for g in group), Decimal("0"))
            duplicate_groups.append({"type": "Same vendor, same invoice number", "vendor": group[0]["vendor"],
                                     "invoice_number": group[0]["invoice_number"], "count": len(group),
                                     "items": items, "total_amount": _q(total)})
            for item in items:
                flags.append(Flag("DUPLICATE_INVOICE", "High", item,
                                  f"Invoice {group[0]['invoice_number']} from {group[0]['vendor']} appears {len(group)} times (items {', '.join(items)})."))
    for n, vendors in by_number.items():
        if len(vendors) > 1:
            duplicate_groups.append({"type": "Same invoice number, different vendors", "vendor": ", ".join(sorted(vendors)),
                                     "invoice_number": n, "count": len(vendors), "items": [], "total_amount": None})
            flags.append(Flag("INVOICE_NUMBER_REUSED", "Info", "-",
                              f"Invoice number {n} is used by more than one vendor ({', '.join(sorted(vendors))}). Usually harmless; confirm."))
    by_vendor_amount: dict[tuple[str, Decimal], list[dict]] = defaultdict(list)
    for inv in invoices:
        if inv["invoice_amount"] > 0:
            by_vendor_amount[(normalize_vendor(inv["vendor"]), _q(inv["invoice_amount"]))].append(inv)
    for (v, amt), group in by_vendor_amount.items():
        nums = {normalize_invoice_number(g["invoice_number"]) for g in group}
        if len(group) > 1 and len(nums) > 1:
            dates = [d for d in (_parse_date(g["invoice_date"]) for g in group) if d]
            if len(dates) == len(group) and (max(dates) - min(dates)).days > duplicate_window_days:
                continue
            items = sorted({g["item_no"] for g in group})
            duplicate_groups.append({"type": f"Same vendor and amount within {duplicate_window_days} days",
                                     "vendor": group[0]["vendor"],
                                     "invoice_number": ", ".join(sorted(g["invoice_number"] for g in group)),
                                     "count": len(group), "items": items, "total_amount": _q(amt * len(group))})
            flags.append(Flag("POSSIBLE_DUPLICATE_AMOUNT", "Medium", ", ".join(items),
                              f"{group[0]['vendor']} billed {_m(amt)} on {len(group)} invoices with different numbers "
                              f"({', '.join(sorted(g['invoice_number'] for g in group))}). Confirm these are separate deliveries."))

    # ---- line items -------------------------------------------------------
    lines: list[LineResult] = []
    seen_items = set()
    totals = defaultdict(Decimal)
    for r in sov_rows:
        item = r["item_no"]
        if item in seen_items:
            flags.append(Flag("DUPLICATE_SOV_ITEM", "High", item, f"Item {item} appears more than once in the pay application."))
        seen_items.add(item)
        sv = money(r["scheduled_value"])
        prev = money(r.get("work_completed_previous"))
        this = money(r.get("work_completed_this_period"))
        stored = money(r.get("materials_presently_stored"))
        billed = prev + this + stored
        billed_pct = (billed / sv * 100) if sv else Decimal("0")
        ret_pct = pct(r.get("retainage_pct"))
        ret_pct = Decimal(str(default_retainage_pct)) if ret_pct is None else ret_pct
        retainage = billed * ret_pct / 100
        fv_pct = verified.get(item)
        line_flags: list[str] = []
        if fv_pct is None:
            fv_value = variance_pts = variance_amt = None
            if billed > 0:
                line_flags.append("NOT_VERIFIED")
                flags.append(Flag("NOT_VERIFIED", "Medium", item, f"Item {item} ({r['description']}) is billed at {_q(billed_pct)}% but has no field verification."))
        else:
            fv_value = sv * fv_pct / 100
            variance_pts = billed_pct - fv_pct
            variance_amt = billed - fv_value
            if variance_pts > threshold:
                line_flags.append("FRONT_LOADED")
                flags.append(Flag("FRONT_LOADED", "High", item,
                                  f"Item {item} ({r['description']}) billed {_q(billed_pct)}% vs. {_q(fv_pct)}% field-verified "
                                  f"({_q(variance_pts)} points over); about {_m(variance_amt)} billed ahead of verified work."))
            elif variance_pts < -threshold:
                line_flags.append("UNDERBILLED")
                flags.append(Flag("UNDERBILLED", "Info", item,
                                  f"Item {item} ({r['description']}) is billed {_q(-variance_pts)} points below verified progress."))
        if billed_pct > 100:
            line_flags.append("OVER_100_PCT")
            flags.append(Flag("OVER_100_PCT", "High", item, f"Item {item} is billed at {_q(billed_pct)}% of its scheduled value."))
        inv_total = invoices_by_item.get(item, Decimal("0"))
        if stored > 0 and stored > inv_total:
            line_flags.append("STORED_EXCEEDS_INVOICES")
            flags.append(Flag("STORED_EXCEEDS_INVOICES", "High", item,
                              f"Item {item} bills {_m(stored)} in stored materials, but vendor invoices support only {_m(inv_total)}."))
        for g in duplicate_groups:
            if item in (g["items"] or []):
                code = "DUPLICATE_INVOICE" if g["type"].startswith("Same vendor, same invoice") else "POSSIBLE_DUPLICATE"
                if code not in line_flags:
                    line_flags.append(code)
        lines.append(LineResult(
            item_no=item, description=r["description"], scheduled_value=_q(sv), billed_to_date=_q(billed),
            billed_pct=_q(billed_pct), field_verified_pct=None if fv_pct is None else _q(fv_pct),
            field_verified_value=None if fv_value is None else _q(fv_value),
            variance_pct_points=None if variance_pts is None else _q(variance_pts),
            variance_amount=None if variance_amt is None else _q(variance_amt),
            materials_stored=_q(stored), invoiced_amount=_q(inv_total), balance_to_finish=_q(sv - billed),
            retainage=_q(retainage), flags=line_flags,
        ))
        totals["scheduled_value"] += sv
        totals["billed_to_date"] += billed
        totals["this_period"] += this
        totals["materials_stored"] += stored
        totals["retainage"] += retainage
        if fv_value is not None:
            totals["field_verified_value"] += fv_value
        if variance_amt is not None and "FRONT_LOADED" in line_flags:
            totals["front_loaded_amount"] += variance_amt

    for item in verified:
        if item not in seen_items:
            flags.append(Flag("UNKNOWN_ITEM", "Medium", item, f"Field data references item {item}, which is not on the pay application."))

    sv_total = totals["scheduled_value"]
    summary = {
        "contract_sum": _q(sv_total),
        "billed_to_date": _q(totals["billed_to_date"]),
        "billed_pct": _q(totals["billed_to_date"] / sv_total * 100) if sv_total else Decimal("0.00"),
        "field_verified_value": _q(totals["field_verified_value"]),
        "field_verified_pct": _q(totals["field_verified_value"] / sv_total * 100) if sv_total else Decimal("0.00"),
        "net_variance": _q(totals["billed_to_date"] - totals["field_verified_value"]),
        "front_loaded_amount": _q(totals["front_loaded_amount"]),
        "work_this_period": _q(totals["this_period"]),
        "materials_stored": _q(totals["materials_stored"]),
        "retainage": _q(totals["retainage"]),
        "line_count": len(lines),
        "flag_counts": {s: sum(1 for f in flags if f.severity == s) for s in ("High", "Medium", "Info")},
        "threshold_pct": float(threshold),
        "recommended_withholding": _q(totals["front_loaded_amount"] + sum(
            (Decimal(str(ln.materials_stored)) - Decimal(str(ln.invoiced_amount))
             for ln in lines if "STORED_EXCEEDS_INVOICES" in ln.flags), Decimal("0"))),
    }
    return to_jsonable({
        "summary": summary,
        "lines": [asdict(ln) for ln in lines],
        "flags": [asdict(f) for f in flags],
        "duplicate_groups": duplicate_groups,
    })


def reconcile_csv(sov_text: str, field_text: str, threshold_pct: float = 10.0) -> dict:
    return reconcile(parse_sov_csv(sov_text), parse_field_csv(field_text), threshold_pct=threshold_pct)


def to_jsonable(obj):
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    return obj


def result_to_csv(result: dict) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Item", "Description", "Scheduled value", "Billed to date", "Billed %", "Field-verified %",
                "Field-verified value", "Variance (pts)", "Variance ($)", "Materials stored", "Invoiced",
                "Balance to finish", "Retainage", "Flags"])
    for ln in result["lines"]:
        w.writerow([ln["item_no"], ln["description"], ln["scheduled_value"], ln["billed_to_date"], ln["billed_pct"],
                    "" if ln["field_verified_pct"] is None else ln["field_verified_pct"],
                    "" if ln["field_verified_value"] is None else ln["field_verified_value"],
                    "" if ln["variance_pct_points"] is None else ln["variance_pct_points"],
                    "" if ln["variance_amount"] is None else ln["variance_amount"],
                    ln["materials_stored"], ln["invoiced_amount"], ln["balance_to_finish"], ln["retainage"],
                    "; ".join(ln["flags"])])
    w.writerow([])
    w.writerow(["Summary"])
    for k, v in result["summary"].items():
        w.writerow([k, v if not isinstance(v, dict) else "; ".join(f"{a}: {b}" for a, b in v.items())])
    w.writerow([])
    w.writerow(["Flags"])
    w.writerow(["Severity", "Code", "Item", "Message"])
    for f in result["flags"]:
        w.writerow([f["severity"], f["code"], f["item_no"], f["message"]])
    return out.getvalue()
