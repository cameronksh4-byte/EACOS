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
4. Line cost = goods + freight + other. Markup price = line cost x (1 + markup
   for the line's product type). Markups come from MARKUP_<TYPE> in .env.
5. If the bid total is at or under the micro-purchase threshold, the buyer will
   most likely pay by government purchase card, so the price is grossed up by
   CARD_FEE_PCT to cover the processing fee.
6. Market low: if you enter the lowest delivered unit price a buyer can see
   (GSA Advantage, Grainger, Amazon Business), the target is MARKET_UNDERCUT_PCT
   under it, rounded down to the cent.
   - Micro-purchase (at or under the threshold): the line is priced at the
     target, even when that is above the markup price (keep the extra margin).
   - Above the threshold (competitive RFQ): the lower of the markup price and
     the target.
7. Markup prices round UP to the cent; line totals are unit price x quantity.
8. Margin floor: net profit (after freight and card fee) must be at least the
   floor for each line's product type, weighted by sales (MARGIN_FLOOR_PCT, or
   MARGIN_FLOOR_<TYPE>), AND at least MIN_PROFIT_DOLLARS.
   - Under the floor only on REVIEW_TYPES lines (medical, IT by default): the
     verdict is REVIEW. It is flagged for your decision, not blocked.
   - Otherwise, or if the bid loses money: REJECT.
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


def _floor_cents(value: float) -> float:
    return math.floor(round(value * 100, 6)) / 100


def _line_ref(p: PricedLine) -> str:
    return f"{p.line_no}" + (f" (CLIN {p.clin})" if p.clin else "")


def _label(product_type: ProductType) -> str:
    return PRODUCT_TYPE_LABELS.get(product_type, product_type.value)


def price_estimate(lines: Sequence[EstimateLineIn], inputs: EstimateInputs, settings: Settings) -> EstimateResult:
    """Price every line with the fixed rules and decide PASS / REVIEW / REJECT / INCOMPLETE."""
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
            markup_pct=settings.markups[line.product_type.value],
            floor_pct=settings.floor_for(line.product_type.value),
            market_unit_price=line.market_unit_price, missing=missing,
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
    undercut = settings.market_undercut_pct / 100

    def build(fee_pct: float, micro: bool) -> dict[int, tuple[float, float, float, str]]:
        """{line index: (unit price, line total, markup unit price, basis)}"""
        out = {}
        for i in ready_idx:
            m = settings.markups[lines[i].product_type.value] / 100
            markup_unit = _ceil_cents(line_cost[i] * (1 + m) / (1 - fee_pct / 100) / lines[i].quantity)
            unit, basis = markup_unit, "markup"
            market = lines[i].market_unit_price
            if market is not None:
                target = _floor_cents(market * (1 - undercut))
                if micro or target < markup_unit:
                    unit, basis = target, "market"
            out[i] = (unit, _r(unit * lines[i].quantity), markup_unit, basis)
        return out

    def total(prices: dict[int, tuple[float, float, float, str]]) -> float:
        return sum(v[1] for v in prices.values())

    # Micro-purchase first (card fee, priced to the market low); if that comes
    # out over the threshold, price it as a competitive buy instead.
    fee_pct = settings.card_fee_pct
    prices = build(fee_pct, micro=True)
    if ready_idx and total(prices) > settings.micro_purchase_threshold:
        prices = build(0.0, micro=False)
        fee_pct = 0.0
        if total(prices) <= settings.micro_purchase_threshold:
            fee_pct = settings.card_fee_pct
            prices = build(fee_pct, micro=False)
    if not ready_idx:
        fee_pct = 0.0

    for i in ready_idx:
        p = priced[i]
        p.goods_cost, p.freight, p.other_costs, p.line_cost = goods[i], freight[i], other[i], line_cost[i]
        p.freight_estimated = i in estimated
        p.unit_price, p.line_total, p.markup_unit_price, p.price_basis = prices[i]
        p.net_profit = _r(p.line_total - line_cost[i] - p.line_total * fee_pct / 100)
        p.margin_pct = _r(p.net_profit / p.line_total * 100) if p.line_total else 0.0

    ready = [priced[i] for i in ready_idx]
    price_total = _r(sum(p.line_total for p in ready))
    goods_total = _r(sum(goods.values()))
    freight_total = _r(sum(freight.values()))
    other_total = _r(sum(other.values()))
    cost_total = _r(sum(line_cost.values()))
    card_fee = _r(price_total * fee_pct / 100)
    net_profit = _r(price_total - cost_total - card_fee)
    margin_pct = _r(net_profit / price_total * 100) if price_total else 0.0
    floor_dollars = sum(p.floor_pct / 100 * p.line_total for p in ready)
    floor_pct = _r(floor_dollars / price_total * 100) if price_total else (
        min((p.floor_pct for p in priced), default=settings.margin_floor_pct))
    required = _r(max(floor_dollars, settings.min_profit_dollars))

    reasons: list[str] = []
    warnings: list[str] = []
    cut_needed: Optional[float] = None
    min_price: Optional[float] = None
    review_types = set(settings.review_types)

    incomplete = [p for p in priced if p.missing]
    if not lines:
        verdict = Verdict.INCOMPLETE
        reasons.append("Add at least one line.")
    elif incomplete:
        verdict = Verdict.INCOMPLETE
        for p in incomplete:
            reasons.append(f"Line {_line_ref(p)}: enter {' and '.join(p.missing)}.")
    else:
        floor_fail = net_profit + 1e-9 < floor_dollars - 0.005
        profit_fail = net_profit + 1e-9 < settings.min_profit_dollars
        verdict = Verdict.PASS
        if floor_fail or profit_fail:
            offenders = [p for p in ready if (p.margin_pct or 0) + 1e-9 < p.floor_pct]
            all_review = all(p.product_type.value in review_types for p in ready)
            only_review = all(p.product_type.value in review_types for p in offenders) and (offenders or all_review)
            verdict = Verdict.REVIEW if (only_review and net_profit > 0) else Verdict.REJECT
            if net_profit <= 0:
                reasons.append(f"This bid loses money (profit ${net_profit:,.2f}).")
            if floor_fail:
                reasons.append(f"Margin {margin_pct:.1f}% is under the {floor_pct:g}% floor.")
            if profit_fail:
                reasons.append(f"Profit ${net_profit:,.2f} is under the ${settings.min_profit_dollars:,.2f} minimum.")
            for p in offenders:
                reasons.append(f"Line {_line_ref(p)} ({_label(p.product_type)}): {p.margin_pct:.1f}% margin,"
                               f" floor {p.floor_pct:g}%.")
            if verdict is Verdict.REVIEW:
                types = sorted({_label(p.product_type) for p in (offenders or ready)})
                reasons.insert(0, f"Flagged for your review, not blocked: {' and '.join(types)} run on thin margins."
                                  " Bid it if the buy is worth it to you (a new VA customer, past performance,"
                                  " follow-on work); otherwise pass.")
            cut_needed = _r(required - net_profit)
            f, floor = fee_pct / 100, floor_pct / 100
            candidates = [(cost_total + settings.min_profit_dollars) / (1 - f)]
            if 1 - f - floor > 0:
                candidates.append(cost_total / (1 - f - floor))
            min_price = _ceil_cents(max(candidates))
            reasons.append(
                f"To clear the floor at these prices, supplier cost must drop by ${cut_needed:,.2f}"
                f" ({cut_needed / goods_total * 100:.1f}% of goods cost)." if goods_total else
                f"To clear the floor at these prices, costs must drop by ${cut_needed:,.2f}."
            )
            if any(p.price_basis == "market" for p in ready):
                reasons.append(f"The market low sets the price here, so a higher bid (${min_price:,.2f})"
                               " would likely lose. Look for a cheaper source once, then pass.")
            else:
                reasons.append(f"Or the bid total would have to be at least ${min_price:,.2f}.")
            low = sorted({p.product_type for p in ready
                          if minimum_margin_for_markup(settings.markups[p.product_type.value], fee_pct) < p.floor_pct})
            for pt in low:
                reasons.append(
                    f"The {_label(pt)} markup ({settings.markups[pt.value]:g}%) can never reach its "
                    f"{settings.floor_for(pt.value):g}% floor. Raise MARKUP_{pt.value.upper()} in .env or lower"
                    f" MARGIN_FLOOR_{pt.value.upper()}."
                )

    # --- warnings --------------------------------------------------------
    pct = f"{settings.market_undercut_pct:g}%"
    at_market = [p for p in ready if p.price_basis == "market"]
    if at_market:
        warnings.append(f"Priced {pct} under the market low on line(s) "
                        f"{', '.join(str(p.line_no) for p in at_market)}.")
    no_market = [p for p in ready if p.market_unit_price is None]
    if no_market and ready:
        warnings.append(
            f"No market low on line(s) {', '.join(str(p.line_no) for p in no_market)}: these use your markup only."
            " Look up the same part on GSA Advantage, the distributor's web price and Amazon Business (delivered),"
            f" enter the lowest, and the price drops to {pct} under it when that is lower."
        )
    if estimated:
        warnings.append(
            f"Freight is estimated ({settings.freight_default_pct:g}% of cost, ${settings.freight_min_dollars:,.0f} minimum)."
            " Get the supplier's delivered freight to the VA dock before you submit."
        )
        if any(priced[i].product_type is ProductType.FURNITURE for i in estimated):
            warnings.append("Furniture freight and delivery usually cost more than the default estimate; get a real quote.")
    if any(p.product_type in (ProductType.JANITORIAL, ProductType.PAPER_TOILETRIES) for p in priced):
        warnings.append("Check the AbilityOne Procurement List (SKILCRAFT) first: if an item is on it,"
                        " the VA must buy it from AbilityOne.")
    if fee_pct:
        warnings.append(f"Includes a {fee_pct:g}% purchase-card fee (bid is at or under the micro-purchase threshold).")
        if price_total > settings.micro_purchase_threshold:
            warnings.append("The card-fee gross-up pushed the total over the micro-purchase threshold; check the buy type.")
    if price_total > settings.simplified_acquisition_threshold:
        warnings.append("Total is above the simplified acquisition threshold; expect full FAR Part 15/14 procedures.")

    return EstimateResult(
        lines=priced, goods_cost=goods_total, freight_total=freight_total, other_costs=other_total,
        cost_total=cost_total, card_fee_pct=fee_pct, card_fee=card_fee, price_total=price_total,
        net_profit=net_profit, margin_pct=margin_pct, floor_pct=floor_pct, required_profit=required,
        verdict=verdict, reasons=reasons, warnings=warnings, supplier_cost_cut_needed=cut_needed,
        min_passing_price=min_price,
        acquisition_band=acquisition_band(price_total, settings) if price_total else "",
    )


def markup_floor_conflicts(settings: Settings) -> list[str]:
    """Product types whose markup alone can never meet their margin floor."""
    out = []
    for name, markup in settings.markups.items():
        floor = settings.floor_for(name)
        margin = minimum_margin_for_markup(markup, 0)
        if margin < floor:
            label = PRODUCT_TYPE_LABELS.get(ProductType(name), name)
            outcome = ("flagged for your review" if name in settings.review_types else "rejected")
            out.append(f"{label}: a {markup:g}% markup gives about {margin:.1f}% margin, under its {floor:g}% floor,"
                       f" so every {label} bid priced by markup will be {outcome}."
                       f" Raise MARKUP_{name.upper()} or lower MARGIN_FLOOR_{name.upper()} in .env.")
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
