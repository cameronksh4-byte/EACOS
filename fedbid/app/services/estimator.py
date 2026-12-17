"""Fixed-rule bid estimator.

Code, not AI, sets every price. The rules, in order:

1. Goods cost per line = supplier unit cost x quantity.
2. Freight:
   - If you enter one freight quote for the whole order, it is split across the
     lines in proportion to their goods cost.
   - Otherwise a line uses its own quoted freight if it has one.
   - Lines with no quoted freight share a default: FREIGHT_DEFAULT_PCT of their
     goods cost, at least FREIGHT_MIN_DOLLARS, split by goods cost.
     FOB destination (delivered to the VA dock) is assumed.
3. Other costs (labels, packaging) are split by goods cost.
4. Line cost = goods + freight + other. Price = line cost x (1 + markup for the
   line's product type). Markups come from MARKUP_<TYPE> in .env.
5. If the bid total is at or under the micro-purchase threshold, the buyer will
   most likely pay by government purchase card, so the price is grossed up by
   CARD_FEE_PCT to cover the processing fee.
6. Unit prices round UP to the cent; line totals are unit price x quantity.
7. Margin floor (hard reject): net profit must be at least MARGIN_FLOOR_PCT of
   the bid total AND at least MIN_PROFIT_DOLLARS. Otherwise the verdict is REJECT.
"""
from __future__ import annotations

import csv
import io
import math
import re
from typing import Optional, Sequence

from app.config import Settings
from app.schemas import (
    Category,
    EstimateInputs,
    OpportunityDetail,
    EstimateLineIn,
    EstimateResult,
    PRODUCT_TYPE_LABELS,
    PricedLine,
    ProductType,
    Verdict,
)
from app.services.pricing import acquisition_band

# ---------------------------------------------------------------------------
# Product type guessing (you can always change it on the Estimate page)
# ---------------------------------------------------------------------------

# Checked in this order; the first type with a matching word wins.
_TYPE_WORDS: list[tuple[ProductType, tuple[str, ...]]] = [
    (ProductType.HVAC_FILTERS, ("air filter", "air filters", "merv", "hepa", "pleated", "hvac filter",
                                "furnace filter", "filter media", "bag filter", "panel filter")),
    (ProductType.MEDICAL, ("exam", "nitrile", "surgical", "syringe", "catheter", "bandage", "gauze",
                           "wheelchair", "walker", "rollator", "wound", "medical", "patient", "gown",
                           "dental", "stethoscope", "sterile")),
    (ProductType.PAPER_TOILETRIES, ("toilet", "tissue", "paper towel", "paper towels", "roll towel",
                                    "napkin", "toiletries", "toiletry", "shampoo", "toothpaste",
                                    "toothbrush", "deodorant", "lotion", "razor", "hand soap",
                                    "foam soap", "body wash", "seat cover")),
    (ProductType.JANITORIAL, ("janitorial", "mop", "broom", "can liner", "trash liner", "trash bag",
                              "liners", "disinfectant", "cleaner", "degreaser", "detergent", "bleach",
                              "floor finish", "floor stripper", "wipes", "sanitizer", "dispenser",
                              "custodial", "squeegee", "bucket", "absorbent")),
    (ProductType.ELECTRICAL_LIGHTING, ("lamp", "bulb", "led", "ballast", "light fixture", "fixture",
                                       "luminaire", "breaker", "conduit", "wire", "receptacle",
                                       "electrical", "lighting", "battery", "batteries", "fuse",
                                       "extension cord", "surge")),
    (ProductType.FURNITURE, ("chair", "chairs", "desk", "table", "tables", "cabinet", "shelving",
                             "locker", "furniture", "bookcase", "credenza", "workstation", "sofa",
                             "bench", "mattress", "bed frame")),
    (ProductType.IT, ("laptop", "monitor", "toner", "printer", "keyboard", "computer", "docking",
                      "ssd", "hard drive", "network switch", "router", "webcam", "headset", "tablet",
                      "ink cartridge")),
]

_WORD_RE = {pt: re.compile(r"\b(" + "|".join(re.escape(w) for w in words) + r")\b", re.I)
            for pt, words in _TYPE_WORDS}


def guess_product_type(description: str, category: Optional[Category | str] = None,
                       subcategory: str = "") -> ProductType:
    """Best guess from the line's words, then the notice's category."""
    text = description or ""
    for product_type, _ in _TYPE_WORDS:
        if _WORD_RE[product_type].search(text):
            return product_type
    sub = (subcategory or "").lower()
    if "janitor" in sub:
        return ProductType.JANITORIAL
    if "light" in sub or "electric" in sub:
        return ProductType.ELECTRICAL_LIGHTING
    cat = category.value if isinstance(category, Category) else (category or "")
    if cat == Category.MEDICAL.value:
        return ProductType.MEDICAL
    if cat == Category.IT.value:
        return ProductType.IT
    return ProductType.GENERAL_MRO


# ---------------------------------------------------------------------------
# Pricing
# ---------------------------------------------------------------------------


def _r(value: float) -> float:
    return round(value + 0.0, 2)


def _ceil_cents(value: float) -> float:
    # round(.., 6) first so 12.30000000001 from float maths does not become 12.31
    return math.ceil(round(value * 100, 6)) / 100


def _split(total: float, weights: Sequence[float]) -> list[float]:
    """Split ``total`` in proportion to ``weights`` (equally if all are 0), to the cent."""
    if not weights:
        return []
    wsum = sum(weights)
    shares = [w / wsum for w in weights] if wsum > 0 else [1 / len(weights)] * len(weights)
    parts = [_r(total * s) for s in shares]
    parts[-1] = _r(total - sum(parts[:-1]))  # the last line absorbs rounding pennies
    return parts


def minimum_margin_for_markup(markup_pct: float, card_fee_pct: float) -> float:
    """Margin % that a markup alone produces (before rounding up): m(1 - f) / (1 + m).

    With the card-fee gross-up, profit in dollars equals cost x markup, so the
    margin depends only on the markup and the fee, never on the supplier cost.
    """
    m, f = markup_pct / 100, card_fee_pct / 100
    return m * (1 - f) / (1 + m) * 100 if f < 1 else 0.0


def price_estimate(lines: Sequence[EstimateLineIn], inputs: EstimateInputs, settings: Settings) -> EstimateResult:
    """Price every line with the fixed rules and decide PASS / REJECT / INCOMPLETE."""
    priced: list[PricedLine] = []
    ready_idx: list[int] = []
    for n, line in enumerate(lines, start=1):
        missing = []
        if line.quantity is None:
            missing.append("quantity")
        if line.supplier_unit_cost is None:
            missing.append("supplier cost")
        priced.append(PricedLine(
            line_no=n, clin=line.clin, description=line.description, part_number=line.part_number,
            quantity=line.quantity, unit=line.unit, product_type=line.product_type,
            markup_pct=settings.markups[line.product_type.value], missing=missing,
        ))
        if not missing:
            ready_idx.append(n - 1)

    goods = {i: _r(lines[i].supplier_unit_cost * lines[i].quantity) for i in ready_idx}

    # --- freight -------------------------------------------------------
    freight: dict[int, float] = {}
    estimated: set[int] = set()
    if inputs.freight_quoted is not None:
        for i, amount in zip(ready_idx, _split(inputs.freight_quoted, [goods[i] for i in ready_idx])):
            freight[i] = amount
    else:
        no_quote = []
        for i in ready_idx:
            if lines[i].freight is not None:
                freight[i] = _r(lines[i].freight)
            else:
                no_quote.append(i)
        if no_quote:
            base = sum(goods[i] for i in no_quote)
            pool = max(base * settings.freight_default_pct / 100, settings.freight_min_dollars)
            for i, amount in zip(no_quote, _split(_r(pool), [goods[i] for i in no_quote])):
                freight[i] = amount
                estimated.add(i)

    other = dict(zip(ready_idx, _split(inputs.other_costs, [goods[i] for i in ready_idx])))
    line_cost = {i: _r(goods[i] + freight[i] + other[i]) for i in ready_idx}

    # --- prices ----------------------------------------------------------
    def build(fee_pct: float) -> dict[int, tuple[float, float]]:
        out = {}
        for i in ready_idx:
            m = settings.markups[lines[i].product_type.value] / 100
            unit = _ceil_cents(line_cost[i] * (1 + m) / (1 - fee_pct / 100) / lines[i].quantity)
            out[i] = (unit, _r(unit * lines[i].quantity))
        return out

    prices = build(0.0)
    fee_pct = 0.0
    if ready_idx and sum(t for _, t in prices.values()) <= settings.micro_purchase_threshold:
        fee_pct = settings.card_fee_pct
        prices = build(fee_pct)

    for i in ready_idx:
        p = priced[i]
        p.goods_cost, p.freight, p.other_costs, p.line_cost = goods[i], freight[i], other[i], line_cost[i]
        p.freight_estimated = i in estimated
        p.unit_price, p.line_total = prices[i]

    price_total = _r(sum(t for _, t in prices.values()))
    goods_total = _r(sum(goods.values()))
    freight_total = _r(sum(freight.values()))
    other_total = _r(sum(other.values()))
    cost_total = _r(sum(line_cost.values()))
    card_fee = _r(price_total * fee_pct / 100)
    net_profit = _r(price_total - cost_total - card_fee)
    margin_pct = _r(net_profit / price_total * 100) if price_total else 0.0
    required = _r(max(price_total * settings.margin_floor_pct / 100, settings.min_profit_dollars))

    reasons: list[str] = []
    warnings: list[str] = []
    cut_needed: Optional[float] = None
    min_price: Optional[float] = None

    incomplete = [p for p in priced if p.missing]
    if not lines:
        verdict = Verdict.INCOMPLETE
        reasons.append("Add at least one line.")
    elif incomplete:
        verdict = Verdict.INCOMPLETE
        for p in incomplete:
            reasons.append(f"Line {p.line_no}{' (CLIN ' + p.clin + ')' if p.clin else ''}: enter {' and '.join(p.missing)}.")
    else:
        verdict = Verdict.PASS
        if margin_pct + 1e-9 < settings.margin_floor_pct:
            verdict = Verdict.REJECT
            reasons.append(f"Margin {margin_pct:.1f}% is under the {settings.margin_floor_pct:g}% floor.")
        if net_profit + 1e-9 < settings.min_profit_dollars:
            verdict = Verdict.REJECT
            reasons.append(f"Profit ${net_profit:,.2f} is under the ${settings.min_profit_dollars:,.2f} minimum.")
        if verdict is Verdict.REJECT:
            cut_needed = _r(required - net_profit)
            f, floor = fee_pct / 100, settings.margin_floor_pct / 100
            candidates = [(cost_total + settings.min_profit_dollars) / (1 - f)]
            if 1 - f - floor > 0:
                candidates.append(cost_total / (1 - f - floor))
            min_price = _ceil_cents(max(candidates))
            reasons.append(
                f"To pass at these prices, supplier cost must drop by ${cut_needed:,.2f}"
                f" ({cut_needed / goods_total * 100:.1f}% of goods cost)." if goods_total else
                f"To pass at these prices, costs must drop by ${cut_needed:,.2f}."
            )
            reasons.append(f"Or the bid total would have to be at least ${min_price:,.2f}.")
            low = sorted({pt for pt in (lines[i].product_type for i in ready_idx)
                          if minimum_margin_for_markup(settings.markups[pt.value], fee_pct) < settings.margin_floor_pct})
            for pt in low:
                reasons.append(
                    f"The {pt.value} markup ({settings.markups[pt.value]:g}%) can never reach the "
                    f"{settings.margin_floor_pct:g}% floor. Raise MARKUP_{pt.value.upper()} in .env or skip these bids."
                )

    if estimated:
        warnings.append(
            f"Freight is estimated ({settings.freight_default_pct:g}% of cost, ${settings.freight_min_dollars:,.0f} minimum)."
            " Get the supplier's delivered freight to the VA dock before you submit."
        )
    if fee_pct:
        warnings.append(f"Includes a {fee_pct:g}% purchase-card fee (bid is at or under the micro-purchase threshold).")
        if price_total > settings.micro_purchase_threshold:
            warnings.append("The card-fee gross-up pushed the total over the micro-purchase threshold; check the buy type.")
    if price_total > settings.simplified_acquisition_threshold:
        warnings.append("Total is above the simplified acquisition threshold; expect full FAR Part 15/14 procedures.")

    return EstimateResult(
        lines=priced, goods_cost=goods_total, freight_total=freight_total, other_costs=other_total,
        cost_total=cost_total, card_fee_pct=fee_pct, card_fee=card_fee, price_total=price_total,
        net_profit=net_profit, margin_pct=margin_pct, required_profit=required, verdict=verdict,
        reasons=reasons, warnings=warnings, supplier_cost_cut_needed=cut_needed, min_passing_price=min_price,
        acquisition_band=acquisition_band(price_total, settings) if price_total else "",
    )


def markup_floor_conflicts(settings: Settings) -> list[str]:
    """Product types whose markup alone can never meet the margin floor."""
    out = []
    for name, markup in settings.markups.items():
        if minimum_margin_for_markup(markup, 0) < settings.margin_floor_pct:
            label = PRODUCT_TYPE_LABELS.get(ProductType(name), name)
            out.append(f"{label}: a {markup:g}% markup gives about {minimum_margin_for_markup(markup, 0):.1f}% margin, "
                       f"under the {settings.margin_floor_pct:g}% floor, so every {label} bid will be rejected. "
                       f"Raise MARKUP_{name.upper()} in .env or skip these bids.")
    return out


def quote_sheet_rows(result: EstimateResult) -> list[list[str]]:
    """Rows for the quote sheet, in CLIN order: CLIN, description, part #, qty, unit, unit price, extended."""
    def clin_key(p: PricedLine):
        digits = re.sub(r"\D", "", p.clin)
        return (0, int(digits), p.clin) if digits else (1, p.line_no, p.clin)

    rows = [["CLIN", "Description", "Part number", "Quantity", "Unit", "Unit price", "Extended price"]]
    for p in sorted(result.lines, key=clin_key):
        rows.append([
            p.clin or str(p.line_no), p.description, p.part_number,
            f"{p.quantity:g}" if p.quantity is not None else "", p.unit,
            f"{p.unit_price:.2f}" if p.unit_price is not None else "",
            f"{p.line_total:.2f}" if p.line_total is not None else "",
        ])
    rows.append(["", "TOTAL", "", "", "", "", f"{result.price_total:.2f}"])
    return rows


def seed_lines(detail: OpportunityDetail) -> list[EstimateLineIn]:
    """Starting lines for a new estimate, from the line items found in the notice.

    If none were found you get one blank line named after the notice; open the
    solicitation's schedule of items and add the rest.
    """
    analysis = detail.analysis
    category = detail.category or (analysis.category if analysis else None)
    sub = analysis.subcategory if analysis else ""
    items = analysis.line_items if analysis else []
    lines = []
    for item in items:
        lines.append(EstimateLineIn(
            clin=item.clin or "", description=(item.description or "")[:500],
            part_number=item.part_number or "", nsn=item.nsn or "", brand=item.brand or "",
            quantity=item.quantity if item.quantity and item.quantity > 0 else None,
            unit=(item.unit or "EA")[:20],
            product_type=guess_product_type(f"{item.description} {item.brand}", category, sub),
        ))
    if not lines:
        lines.append(EstimateLineIn(
            clin="0001", description=detail.title[:500],
            product_type=guess_product_type(detail.title, category, sub),
        ))
    return lines


def quote_sheet_csv(result: EstimateResult) -> str:
    buf = io.StringIO()
    csv.writer(buf).writerows(quote_sheet_rows(result))
    return buf.getvalue()
