from datetime import datetime, timedelta, timezone

from app.schemas import OpportunityIn, PricingInput
from app.services import pricing
from app.services.filters import agency_matches, evaluate


def _opp(**kw):
    base = dict(notice_id="N1", title="HVAC filters", naics="423730", psc="4130", set_aside_code="SDVOSBC",
                ptype="o", agency="VETERANS AFFAIRS, DEPARTMENT OF",
                response_deadline=(datetime.now(timezone.utc) + timedelta(days=5)).isoformat())
    base.update(kw)
    return OpportunityIn(**base)


def test_sdvosb_product_notice_passes(settings):
    result = evaluate(_opp(), settings)
    assert result.passed
    assert "NAICS 423730" in result.terms and "PSC 4130" in result.terms


def test_excluded_and_expired_notices_fail(settings):
    assert not evaluate(_opp(title="Elevator Maintenance Services"), settings).passed
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    assert evaluate(_opp(response_deadline=past), settings).reason == "response deadline has passed"


def test_unrelated_notice_fails(settings):
    result = evaluate(_opp(title="Ambulance billing study", naics="541611", psc="R408"), settings)
    assert not result.passed


def test_agency_match(settings):
    assert agency_matches(_opp(), settings)
    assert not agency_matches(_opp(agency="DEPT OF THE NAVY", sub_agency="", office=""), settings)


def test_pricing_math_multiplies_out(settings):
    data = PricingInput(unit_cost=12.37, quantity=48, shipping_total=35, markup_pct=18, card_fee_pct=2.5)
    r = pricing.calculate(data, settings)
    assert r.price_total == round(r.unit_price * 48, 2)
    assert r.cost_total == round(12.37 * 48 + 35, 2)
    assert abs(r.net_profit - (r.price_total - r.cost_total - r.card_fee)) < 0.011
    assert r.acquisition_band == "Micro-purchase"
    assert r.breakeven_unit_price < r.unit_price


def test_pricing_warnings(settings):
    loss = pricing.calculate(PricingInput(unit_cost=100, quantity=1, markup_pct=0, card_fee_pct=3), settings)
    assert any("loses money" in w for w in loss.warnings)
    big = pricing.calculate(PricingInput(unit_cost=400_000, quantity=1, shipping_total=10, markup_pct=10), settings)
    assert big.acquisition_band.startswith("Above")
    high = pricing.calculate(PricingInput(unit_cost=10, quantity=10, shipping_total=5, markup_pct=20), settings,
                             benchmark_unit_price=5)
    assert any("above the historical estimate" in w for w in high.warnings)
