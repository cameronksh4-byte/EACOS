"""Fixed-rule estimator for service and construction bids.

Code, not AI, sets every price. The rules, in order (base year first):

1. Labor line cost = hours x cost per hour, where
       cost per hour = wage x (1 + paid leave) x (1 + payroll burden)
                     + fringe x (1 + paid leave)
   - Paid leave (SERVICE_PAID_LEAVE_PCT, holidays + vacation) applies only to
     SCA work: the Service Contract Act wage determination requires it, and
     health & welfare is paid on those hours too.
   - Payroll burden (SERVICE_PAYROLL_BURDEN_PCT: FICA, FUTA, SUTA, workers'
     comp) applies to wages, not to fringe.
   - When the contract has an SCA or Davis-Bacon wage determination, every
     labor line needs the wage AND the fringe (health & welfare for SCA) from
     that determination; enter 0 when the determination lists none. A missing
     value makes the estimate INCOMPLETE. No wage rates are built in: they
     change every year and differ by county, so they come from the
     determination attached to the solicitation.
2. Overhead = SERVICE_OVERHEAD_PCT of labor cost (supervision, vehicles,
   insurance, phones, small tools).
3. Subcontractor quotes, materials, equipment and other costs go in at cost.
4. G&A = SERVICE_GA_PCT of everything above.
5. Price = total cost x (1 + SERVICE_PROFIT_PCT), rounded UP to the cent.
6. Bonds: on construction (specialty trade or general) when the whole
   contract is at or over BOND_THRESHOLD, a performance + payment bond premium
   of BOND_RATE_PCT of the price is added, with profit on it.
7. Price to beat: if you enter the incumbent's base-year price, the target is
   MARKET_UNDERCUT_PCT under it (rounded down to the cent) and the base-year
   price is the lower of the rules price and the target.
8. Option years: each year's price and cost rise by the escalation rate
   (SERVICE_ESCALATION_PCT unless the estimate sets its own).
9. Verdict:
   - INCOMPLETE: a line is missing hours, wage, fringe or amount, or there is
     no cost at all.
   - REJECT: the bid loses money, or it is a set-aside and pays more to
     subcontractors that are not similarly situated (not SDVOSBs) than the
     limitations on subcontracting allow (13 CFR 125.6, FAR 52.219-14):
     50% for services, 75% for specialty trade, 85% for general construction,
     with materials and equipment left out of the math.
   - REVIEW: profitable but under SERVICE_MARGIN_FLOOR_PCT margin or under
     MIN_PROFIT_DOLLARS over the whole contract. Your call.
   - PASS otherwise.
"""
from __future__ import annotations

import csv
import io
import math
import re
from typing import Optional, Sequence

from app.config import Settings
from app.schemas import (
    OpportunityDetail,
    PricedServiceLine,
    SERVICE_CATEGORY_LABELS,
    ServiceCategory,
    ServiceInputs,
    ServiceLineIn,
    ServiceResult,
    Verdict,
    WageRule,
    WorkType,
)
from app.services.pricing import acquisition_band

# Limitations on subcontracting (13 CFR 125.6): most a prime may pay to firms
# that are not similarly situated, as a % of the contract less materials.
LOS_LIMITS = {
    WorkType.SERVICES: 50.0,
    WorkType.SPECIALTY_TRADE: 75.0,
    WorkType.GENERAL_CONSTRUCTION: 85.0,
}
# Micro-purchase limits are lower when labor standards apply (FAR 2.101).
SCA_MICRO_LIMIT = 2_500.0
DBA_MICRO_LIMIT = 2_000.0
# Between this and BOND_THRESHOLD the contracting officer picks a payment protection (FAR 28.102-1(b)).
PAYMENT_PROTECTION_FLOOR = 35_000.0

_SERVICE_NAICS = ("23", "56", "54", "81", "48", "49", "71", "72")


def _r(value: float) -> float:
    return round(value + 0.0, 2)


def _ceil_cents(value: float) -> float:
    return math.ceil(round(value * 100, 6)) / 100


def _floor_cents(value: float) -> float:
    return math.floor(round(value * 100, 6)) / 100


def _ref(line_no: int, clin: str) -> str:
    return f"Line {line_no}" + (f" (CLIN {clin})" if clin else "")


# ---------------------------------------------------------------------------
# Defaults from the notice
# ---------------------------------------------------------------------------


def guess_work_type(naics: str = "", psc: str = "") -> WorkType:
    """NAICS 238 → specialty trade; 236/237 or a Y/Z PSC → general construction; else services."""
    naics = (naics or "").strip()
    psc = (psc or "").strip().upper()
    if naics.startswith("238"):
        return WorkType.SPECIALTY_TRADE
    if naics.startswith(("236", "237")):
        return WorkType.GENERAL_CONSTRUCTION
    if psc[:1] in ("Y", "Z"):
        return WorkType.GENERAL_CONSTRUCTION
    return WorkType.SERVICES


def default_wage_rule(work_type: WorkType) -> WageRule:
    return WageRule.SCA if work_type == WorkType.SERVICES else WageRule.DBA


def is_set_aside(set_aside_code: str) -> bool:
    code = (set_aside_code or "").strip().upper()
    return bool(code) and code not in ("NONE", "N/A")


def recommends_service(detail: OpportunityDetail) -> bool:
    """True when the notice reads as services or construction rather than a product buy.

    PSC codes that start with a letter are services/construction; numeric PSCs are products.
    With no PSC, fall back to the NAICS sector.
    """
    psc = (detail.psc or "").strip()
    if psc:
        return psc[0].isalpha()
    return (detail.naics or "").startswith(_SERVICE_NAICS)


def default_inputs(detail: OpportunityDetail) -> ServiceInputs:
    work_type = guess_work_type(detail.naics, detail.psc)
    return ServiceInputs(work_type=work_type, wage_rule=default_wage_rule(work_type),
                         set_aside=is_set_aside(detail.set_aside_code))


def seed_lines(detail: OpportunityDetail) -> list[ServiceLineIn]:
    """A labor line and a materials line to start from (edit or delete them)."""
    title = re.sub(r"\s+", " ", detail.title or "").strip()[:120]
    return [
        ServiceLineIn(category=ServiceCategory.LABOR, clin="0001",
                      description=f"Labor – {title}" if title else "Labor"),
        ServiceLineIn(category=ServiceCategory.MATERIALS, clin="0002", description="Materials and supplies"),
    ]


# ---------------------------------------------------------------------------
# Pricing
# ---------------------------------------------------------------------------


def _missing(line: ServiceLineIn, wage_rule: WageRule) -> list[str]:
    if line.category == ServiceCategory.LABOR:
        missing = []
        if not line.hours:
            missing.append("hours")
        if line.wage_rate is None:
            missing.append("wage")
        if line.fringe_rate is None and wage_rule != WageRule.NONE:
            missing.append("fringe" if wage_rule == WageRule.DBA else "health & welfare")
        return missing
    return [] if line.amount is not None else ["amount"]


def _allocate(total: float, weights: Sequence[float]) -> list[float]:
    """Split a dollar total by weight; the rounding remainder goes to the largest share."""
    weight_sum = sum(weights)
    if not weights or weight_sum <= 0:
        return [0.0 for _ in weights]
    shares = [_r(total * w / weight_sum) for w in weights]
    biggest = max(range(len(weights)), key=lambda i: weights[i])
    shares[biggest] = _r(shares[biggest] + total - sum(shares))
    return shares


def price_service_estimate(lines: Sequence[ServiceLineIn], inputs: ServiceInputs,
                           settings: Settings) -> ServiceResult:
    wage_rule = inputs.wage_rule
    construction = inputs.work_type != WorkType.SERVICES
    leave = settings.service_paid_leave_pct / 100 if wage_rule == WageRule.SCA else 0.0
    burden = settings.service_payroll_burden_pct / 100
    oh_rate = settings.service_overhead_pct / 100
    ga_rate = settings.service_ga_pct / 100
    profit_rate = settings.service_profit_pct / 100
    bond_rate = settings.bond_rate_pct / 100
    esc_pct = settings.service_escalation_pct if inputs.escalation_pct is None else inputs.escalation_pct
    esc = esc_pct / 100
    floor = settings.service_margin_floor_pct / 100
    years = 1 + inputs.option_years
    factors = [(1 + esc) ** k for k in range(years)]
    year_labels = ["Base year"] + [f"Option year {k}" for k in range(1, years)]

    reasons: list[str] = []
    warnings: list[str] = []

    # 1-3: direct cost per line
    direct: list[float] = []
    cost_per_hour: list[Optional[float]] = []
    incomplete: list[str] = []
    totals = {c: 0.0 for c in ServiceCategory}
    non_ss_subs = 0.0
    for n, line in enumerate(lines, start=1):
        missing = _missing(line, wage_rule)
        if missing:
            incomplete.append(f"{_ref(n, line.clin)}: enter {', '.join(missing)}.")
        if line.category == ServiceCategory.LABOR:
            wage = line.wage_rate or 0.0
            fringe = line.fringe_rate or 0.0
            cph = wage * (1 + leave) * (1 + burden) + fringe * (1 + leave)
            cost = (line.hours or 0.0) * cph
            cost_per_hour.append(_r(cph))
        else:
            cost = line.amount or 0.0
            cost_per_hour.append(None)
            if line.category == ServiceCategory.SUBCONTRACTOR and not line.similarly_situated:
                non_ss_subs += cost
        totals[line.category] += cost
        direct.append(cost)

    labor = totals[ServiceCategory.LABOR]
    overhead = labor * oh_rate
    pre_ga = sum(direct) + overhead
    ga = pre_ga * ga_rate
    cost_no_bond = pre_ga + ga

    # 5-6: rules price, with bonds when construction reaches the threshold
    def contract_total(base: float) -> float:
        return sum(base * f for f in factors)

    rules_no_bond = _ceil_cents(cost_no_bond * (1 + profit_rate))
    bond_required = False
    rules_price = rules_no_bond
    if construction and bond_rate < 1 / (1 + profit_rate) and contract_total(rules_no_bond) >= settings.bond_threshold:
        bond_required = True
        rules_price = _ceil_cents(cost_no_bond * (1 + profit_rate) / (1 - bond_rate * (1 + profit_rate)))

    # 7: price to beat
    target = None
    basis = "rules"
    base_price = rules_price
    if inputs.price_to_beat:
        target = _floor_cents(inputs.price_to_beat * (1 - settings.market_undercut_pct / 100))
        if target < rules_price:
            base_price = target
            basis = "price_to_beat"
            if bond_required and contract_total(target) < settings.bond_threshold:
                bond_required = False
        elif target > rules_price:
            warnings.append(f"The rules price {rules_price:,.2f} is under the price to beat; you have room up to "
                            f"{target:,.2f} for the base year if you want more margin.")

    bond_premium = _r(base_price * bond_rate) if bond_required else 0.0
    base_cost = cost_no_bond + bond_premium

    # 8: option years (each line's price escalates; year totals are the sum of the lines)
    line_base = _allocate(base_price, direct)
    line_years = [[_r(lb * f) for f in factors] for lb in line_base]
    if lines:
        year_prices = [_r(sum(ly[k] for ly in line_years)) for k in range(years)]
    else:
        year_prices = [_r(base_price * f) for f in factors]
    year_costs = [_r(base_cost * f) for f in factors]
    price_total = _r(sum(year_prices))
    cost_total = _r(sum(year_costs))
    net_profit = _r(price_total - cost_total)
    margin_pct = _r(net_profit / price_total * 100) if price_total else 0.0
    required_profit = _r(max(price_total * floor, settings.min_profit_dollars))

    # Base-year price that would clear the floor and the minimum profit
    min_passing = None
    if cost_no_bond > 0:
        r = bond_rate if bond_required else 0.0
        denom = 1 - r - floor
        if denom > 0:
            by_margin = cost_no_bond / denom
            by_dollars = (settings.min_profit_dollars / sum(factors) + cost_no_bond) / (1 - r)
            min_passing = _ceil_cents(max(by_margin, by_dollars))

    # Limitations on subcontracting (materials and equipment left out)
    los_limit = LOS_LIMITS[inputs.work_type]
    los_base = base_price - totals[ServiceCategory.MATERIALS] - totals[ServiceCategory.EQUIPMENT]
    if not non_ss_subs:
        los_pct: Optional[float] = 0.0
    else:
        los_pct = _r(non_ss_subs / los_base * 100) if los_base > 0 else None  # None: subs exceed the whole price

    # 9: verdict
    if not lines or sum(direct) <= 0:
        incomplete.insert(0, "Add at least one cost: labor hours, a subcontractor quote or materials.")
    if incomplete:
        verdict = Verdict.INCOMPLETE
        reasons.extend(incomplete)
    else:
        verdict = Verdict.PASS
        if net_profit < 0:
            verdict = Verdict.REJECT
            reasons.append(f"The bid loses {abs(net_profit):,.2f} over the contract. Cost {cost_total:,.2f} is more "
                           f"than the price {price_total:,.2f}.")
        los_over = los_pct is None or los_pct > los_limit
        if non_ss_subs and los_over:
            msg = (f"Subcontractors that are not SDVOSBs get {los_pct if los_pct is not None else 100:.1f}% of the "
                   f"contract (materials and equipment left out); the limit for "
                   f"{inputs.work_type.value.replace('_', ' ')} is {los_limit:g}% (13 CFR 125.6).")
            if inputs.set_aside:
                verdict = Verdict.REJECT
                reasons.append(msg + " Self-perform more of the work, or use a similarly situated sub.")
            else:
                warnings.append(msg + " This only binds on a set-aside.")
        if verdict == Verdict.PASS and (net_profit < required_profit - 0.005):
            verdict = Verdict.REVIEW
            reasons.append(f"Profit {net_profit:,.2f} ({margin_pct:.1f}%) is under the floor of "
                           f"{settings.service_margin_floor_pct:g}% and {settings.min_profit_dollars:,.0f} "
                           f"(needs {required_profit:,.2f})."
                           + (f" A base-year price of {min_passing:,.2f} would clear it." if min_passing else ""))
        if verdict == Verdict.PASS:
            reasons.append(f"Profit {net_profit:,.2f} ({margin_pct:.1f}%) clears the "
                           f"{settings.service_margin_floor_pct:g}% floor.")

    if verdict in (Verdict.PASS, Verdict.INCOMPLETE):
        min_passing = None  # only useful when the bid is under the floor or losing money

    # Warnings that do not change the verdict
    if wage_rule == WageRule.SCA:
        warnings.append(f"SCA: pay at least the wage determination's rate and health & welfare for each labor "
                        f"category, plus its holidays and vacation. The micro-purchase limit for SCA services is "
                        f"{SCA_MICRO_LIMIT:,.0f}.")
        if any(l.category == ServiceCategory.LABOR and l.fringe_rate == 0 for l in lines):
            warnings.append("A labor line has 0 health & welfare. SCA determinations almost always set one; check it.")
    elif wage_rule == WageRule.DBA:
        warnings.append(f"Davis-Bacon: pay at least the wage determination's rate and fringe for each trade, "
                        f"and file certified payroll weekly. The micro-purchase limit for construction is "
                        f"{DBA_MICRO_LIMIT:,.0f}.")
    elif inputs.work_type == WorkType.SERVICES and price_total > SCA_MICRO_LIMIT:
        warnings.append(f"Services over {SCA_MICRO_LIMIT:,.0f} usually fall under the Service Contract Act. "
                        f"Check the solicitation for a wage determination.")
    if bond_required:
        warnings.append(f"Construction at or over {settings.bond_threshold:,.0f}: performance and payment bonds are "
                        f"required (Miller Act). Premium {bond_premium:,.2f} ({settings.bond_rate_pct:g}%) included. "
                        f"Line up a surety first; the SBA Surety Bond Guarantee program helps new firms.")
    elif construction and price_total >= PAYMENT_PROTECTION_FLOOR:
        warnings.append(f"Construction over {PAYMENT_PROTECTION_FLOOR:,.0f}: the contracting officer may require a "
                        f"payment bond or other payment protection. Ask a surety for the rate.")
    if basis == "price_to_beat":
        warnings.append(f"Priced {settings.market_undercut_pct:g}% under the price to beat "
                        f"(rules price {rules_price:,.2f}).")
    if inputs.set_aside and not non_ss_subs and totals[ServiceCategory.SUBCONTRACTOR]:
        warnings.append("All subcontractors are marked similarly situated. Keep proof that each one is an SDVOSB.")

    priced = []
    for n, (line, cost, cph, lb, ly) in enumerate(zip(lines, direct, cost_per_hour, line_base, line_years), start=1):
        is_labor = line.category == ServiceCategory.LABOR
        priced.append(PricedServiceLine(
            line_no=n, clin=line.clin, category=line.category, description=line.description,
            similarly_situated=line.similarly_situated,
            hours=line.hours if is_labor else None,
            cost_per_hour=cph,
            direct_cost=_r(cost),
            base_price=lb,
            billing_rate=_r(lb / line.hours) if is_labor and line.hours else None,
            year_prices=ly,
            line_total=_r(sum(ly)),
        ))

    return ServiceResult(
        lines=priced,
        labor_cost=_r(labor), overhead=_r(overhead),
        subcontract_cost=_r(totals[ServiceCategory.SUBCONTRACTOR]),
        materials_cost=_r(totals[ServiceCategory.MATERIALS]),
        equipment_cost=_r(totals[ServiceCategory.EQUIPMENT]),
        other_cost=_r(totals[ServiceCategory.OTHER]),
        ga=_r(ga), bond_required=bond_required, bond_premium=bond_premium, base_cost=_r(base_cost),
        payroll_burden_pct=settings.service_payroll_burden_pct,
        paid_leave_pct=_r(leave * 100), overhead_pct=settings.service_overhead_pct,
        ga_pct=settings.service_ga_pct, profit_pct=settings.service_profit_pct,
        bond_rate_pct=settings.bond_rate_pct, escalation_pct=esc_pct,
        rules_base_price=rules_price, price_to_beat_target=target, price_basis=basis, base_price=base_price,
        year_labels=year_labels, year_prices=year_prices, year_costs=year_costs,
        price_total=price_total, cost_total=cost_total, net_profit=net_profit, margin_pct=margin_pct,
        floor_pct=settings.service_margin_floor_pct, required_profit=required_profit,
        min_passing_base_price=min_passing,
        los_pct=los_pct, los_limit_pct=los_limit,
        verdict=verdict, reasons=reasons, warnings=warnings,
        acquisition_band=acquisition_band(price_total, settings),
    )


# ---------------------------------------------------------------------------
# Quote sheet
# ---------------------------------------------------------------------------


def quote_sheet_rows(result: ServiceResult) -> list[list[str]]:
    header = ["CLIN", "Description", "Type", "Hours", "Rate / hour", *result.year_labels, "Total"]
    rows = [header]
    for p in result.lines:
        rows.append([
            p.clin or str(p.line_no), p.description, SERVICE_CATEGORY_LABELS[p.category],
            f"{p.hours:g}" if p.hours else "",
            f"{p.billing_rate:.2f}" if p.billing_rate is not None else "",
            *[f"{v:.2f}" for v in p.year_prices],
            f"{p.line_total:.2f}" if p.line_total is not None else "",
        ])
    rows.append(["", "Total", "", "", "", *[f"{v:.2f}" for v in result.year_prices], f"{result.price_total:.2f}"])
    return rows


def quote_sheet_csv(result: ServiceResult) -> str:
    buf = io.StringIO()
    csv.writer(buf).writerows(quote_sheet_rows(result))
    return buf.getvalue()
