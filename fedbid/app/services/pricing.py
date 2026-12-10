"""Bid pricing & margin calculator.

Model:
    cost_total  = unit_cost * quantity + shipping_total + other_costs
    price_total = cost_total * (1 + markup_pct / 100)
    card_fee    = price_total * card_fee_pct / 100      (purchase-card processing)
    net_profit  = price_total - cost_total - card_fee
    margin_pct  = net_profit / price_total * 100

The unit price is rounded to the cent and the total is recomputed from it, so
the numbers on your quote always multiply out exactly.
"""
from __future__ import annotations

from typing import Optional

from app.config import Settings
from app.schemas import PricingInput, PricingResult


def acquisition_band(total: float, settings: Settings) -> str:
    if total <= settings.micro_purchase_threshold:
        return "Micro-purchase"
    if total <= settings.simplified_acquisition_threshold:
        return "Simplified acquisition"
    return "Above simplified acquisition threshold"


def _r(value: float) -> float:
    return round(value + 0.0, 2)


def calculate(
    data: PricingInput,
    settings: Settings,
    benchmark_unit_price: Optional[float] = None,
) -> PricingResult:
    cost_total = data.unit_cost * data.quantity + data.shipping_total + data.other_costs
    raw_price = cost_total * (1 + data.markup_pct / 100)
    unit_price = _r(raw_price / data.quantity)
    price_total = _r(unit_price * data.quantity)
    card_fee = _r(price_total * data.card_fee_pct / 100)
    net_profit = _r(price_total - cost_total - card_fee)
    margin_pct = _r(net_profit / price_total * 100) if price_total else 0.0
    # Price per unit that exactly covers costs and the card fee.
    fee_factor = 1 - data.card_fee_pct / 100
    breakeven = _r(cost_total / fee_factor / data.quantity) if fee_factor > 0 else 0.0

    warnings: list[str] = []
    if net_profit < 0:
        warnings.append("This price loses money.")
    elif margin_pct < 10:
        warnings.append("Margin is under 10%; one freight surprise or return could wipe it out.")
    if data.markup_pct > 35:
        warnings.append("Markup above 35% is rarely competitive on commodity products.")
    band = acquisition_band(price_total, settings)
    if price_total > settings.micro_purchase_threshold and data.card_fee_pct > 0:
        warnings.append(
            f"Total is above the ${settings.micro_purchase_threshold:,.0f} micro-purchase threshold; "
            "the order will probably be paid by invoice, not purchase card."
        )
    if price_total > settings.simplified_acquisition_threshold:
        warnings.append("Total is above the simplified acquisition threshold; expect full FAR Part 15/14 procedures.")
    if benchmark_unit_price and unit_price > benchmark_unit_price * 1.15:
        warnings.append(
            f"Unit price ${unit_price:,.2f} is more than 15% above the historical estimate "
            f"${benchmark_unit_price:,.2f}. Check the comparison is like-for-like."
        )
    if data.shipping_total == 0:
        warnings.append("Shipping is $0. Confirm the distributor's freight to the VA dock (FOB Destination).")

    return PricingResult(
        cost_total=_r(cost_total),
        unit_price=unit_price,
        price_total=price_total,
        card_fee=card_fee,
        net_profit=net_profit,
        margin_pct=margin_pct,
        markup_pct=data.markup_pct,
        breakeven_unit_price=breakeven,
        acquisition_band=band,
        warnings=warnings,
    )
