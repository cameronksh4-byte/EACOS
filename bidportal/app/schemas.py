"""Pydantic v2 schemas shared by the database layer, services and API."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class BidStatus(str, Enum):
    NEW = "New"
    SOURCING = "Sourcing"
    QUOTED = "Quoted"
    SUBMITTED = "Submitted"
    WON = "Won"
    LOST = "Lost"


STATUS_VALUES = [s.value for s in BidStatus]


class Category(str, Enum):
    MRO = "MRO"            # Industrial / facility MRO (HVAC, electrical, plumbing, tools, janitorial)
    MEDICAL = "MEDICAL"    # Medical / surgical & DME
    IT = "IT"              # IT & COTS hardware
    GENERAL = "GENERAL"    # Could not classify


class Contact(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = ""
    email: str = ""
    phone: str = ""
    type: str = ""


class OpportunityIn(BaseModel):
    """A notice normalised from a SAM.gov v2 search record."""

    model_config = ConfigDict(extra="forbid")

    notice_id: str = Field(min_length=1)
    solicitation_number: Optional[str] = None
    title: str = Field(min_length=1)
    agency: str = ""
    sub_agency: str = ""
    office: str = ""
    office_code: str = ""
    naics: str = ""
    psc: str = ""
    set_aside_code: str = ""
    set_aside_desc: str = ""
    notice_type: str = ""
    ptype: str = ""
    posted_date: Optional[str] = None
    response_deadline: Optional[str] = None
    pop_city: str = ""
    pop_state: str = ""
    pop_zip: str = ""
    description_url: str = ""
    description_text: str = ""
    resource_links: list[str] = Field(default_factory=list)
    contacts: list[Contact] = Field(default_factory=list)
    ui_link: str = ""
    is_mock: bool = False
    raw: dict[str, Any] = Field(default_factory=dict)


class LineItem(BaseModel):
    clin: str = ""
    description: str = ""
    quantity: Optional[float] = None
    unit: str = ""
    part_number: str = ""
    nsn: str = ""
    brand: str = ""


class DistributorRecommendation(BaseModel):
    name: str
    url: str
    score: float
    reasons: list[str]
    drop_ship: str
    account_notes: str


class NmrFlag(BaseModel):
    level: str  # "alert" | "warning" | "info"
    title: str
    detail: str


class SourcingAnalysis(BaseModel):
    category: Category
    subcategory: str = ""
    line_items: list[LineItem] = Field(default_factory=list)
    brands: list[str] = Field(default_factory=list)
    large_brands: list[str] = Field(default_factory=list)
    brand_name_or_equal: bool = False
    brand_name_only: bool = False
    nmr_flags: list[NmrFlag] = Field(default_factory=list)
    distributors: list[DistributorRecommendation] = Field(default_factory=list)
    drop_ship_note: str = ""
    total_quantity: Optional[float] = None


class AwardBenchmark(BaseModel):
    award_key: str
    award_id: str = ""
    recipient_name: str = ""
    award_amount: Optional[float] = None
    start_date: Optional[str] = None
    awarding_sub_agency: str = ""
    office_code: str = ""
    naics: str = ""
    psc: str = ""
    description: str = ""
    pop_state: str = ""
    pop_zip: str = ""
    match_basis: str = ""
    est_quantity: Optional[float] = None
    est_unit_price: Optional[float] = None
    url: str = ""


class BenchmarkSummary(BaseModel):
    count: int = 0
    min_amount: Optional[float] = None
    median_amount: Optional[float] = None
    max_amount: Optional[float] = None
    incumbents: list[str] = Field(default_factory=list)
    median_unit_price: Optional[float] = None


class PricingInput(BaseModel):
    """Inputs for the bid pricing & margin calculator."""

    unit_cost: float = Field(ge=0, description="Distributor unit cost (USD)")
    quantity: float = Field(gt=0)
    shipping_total: float = Field(0, ge=0, description="Total freight for the order (USD)")
    other_costs: float = Field(0, ge=0, description="Any other fixed costs (USD)")
    markup_pct: float = Field(18, ge=0, le=500)
    card_fee_pct: float = Field(0, ge=0, le=10, description="Purchase-card processing fee %")


class PricingResult(BaseModel):
    cost_total: float
    unit_price: float
    price_total: float
    card_fee: float
    net_profit: float
    margin_pct: float
    markup_pct: float
    breakeven_unit_price: float
    acquisition_band: str
    warnings: list[str] = Field(default_factory=list)


class QuoteCreate(PricingInput):
    distributor: str = Field(min_length=1, max_length=120)
    part_number: str = Field("", max_length=120)
    item_description: str = Field("", max_length=500)
    notes: str = Field("", max_length=2000)


class Quote(QuoteCreate):
    id: int
    opportunity_id: int
    unit_price: float
    price_total: float
    net_profit: float
    margin_pct: float
    created_at: str


class StatusUpdate(BaseModel):
    status: BidStatus
    note: str = Field("", max_length=1000)


class NotesUpdate(BaseModel):
    notes: str = Field("", max_length=10000)


class OpportunityOut(BaseModel):
    id: int
    notice_id: str
    solicitation_number: Optional[str]
    title: str
    agency: str
    sub_agency: str
    office: str
    office_code: str
    naics: str
    psc: str
    set_aside_code: str
    set_aside_desc: str
    notice_type: str
    ptype: str
    posted_date: Optional[str]
    response_deadline: Optional[str]
    pop_city: str
    pop_state: str
    pop_zip: str
    description_text: str
    ui_link: str
    relevance_score: float
    matched_terms: str
    category: Optional[str]
    estimated_value: Optional[float]
    status: BidStatus
    amendment_count: int
    is_mock: bool
    notes: str
    created_at: str
    updated_at: str

    @field_validator("is_mock", mode="before")
    @classmethod
    def _int_to_bool(cls, value: Any) -> bool:
        return bool(value)


class OpportunityDetail(OpportunityOut):
    contacts: list[Contact] = Field(default_factory=list)
    resource_links: list[str] = Field(default_factory=list)
    analysis: Optional[SourcingAnalysis] = None
    benchmarks: list[AwardBenchmark] = Field(default_factory=list)
    benchmark_summary: BenchmarkSummary = Field(default_factory=BenchmarkSummary)
    quotes: list[Quote] = Field(default_factory=list)


class ScanResult(BaseModel):
    mode: str
    started_at: datetime
    finished_at: Optional[datetime] = None
    sam_calls: int = 0
    usaspending_calls: int = 0
    fetched: int = 0
    new: int = 0
    amendments: int = 0
    duplicates: int = 0
    filtered_in: int = 0
    descriptions_fetched: int = 0
    enriched: int = 0
    errors: list[str] = Field(default_factory=list)


class QuotaStatus(BaseModel):
    date: str
    sam_calls_used: int
    sam_daily_limit: int
    sam_remaining: int
    usaspending_calls: int
    has_sam_key: bool


# ---------------------------------------------------------------------------
# Fixed-rule estimator
# ---------------------------------------------------------------------------


class ProductType(str, Enum):
    """Product types with a fixed markup each (see PRODUCT_TYPE_MARKUPS in config)."""

    JANITORIAL = "janitorial"
    PAPER_TOILETRIES = "paper_toiletries"
    HVAC_FILTERS = "hvac_filters"
    ELECTRICAL_LIGHTING = "electrical_lighting"
    FURNITURE = "furniture"
    GENERAL_MRO = "general_mro"
    MEDICAL = "medical"
    IT = "it"


PRODUCT_TYPE_LABELS = {
    ProductType.JANITORIAL: "Janitorial",
    ProductType.PAPER_TOILETRIES: "Paper & toiletries",
    ProductType.HVAC_FILTERS: "HVAC filters",
    ProductType.ELECTRICAL_LIGHTING: "Electrical & lighting",
    ProductType.FURNITURE: "Furniture",
    ProductType.GENERAL_MRO: "General MRO",
    ProductType.MEDICAL: "Medical",
    ProductType.IT: "IT",
}


class Verdict(str, Enum):
    PASS = "PASS"
    REJECT = "REJECT"
    INCOMPLETE = "INCOMPLETE"  # a line is missing its quantity or supplier cost
    REVIEW = "REVIEW"          # under the floor on a thin-margin type (medical, IT): your call, not blocked


class EstimateLineIn(BaseModel):
    """What you type (or what extraction fills in) for one line."""

    model_config = ConfigDict(str_strip_whitespace=True)

    clin: str = Field("", max_length=40)
    description: str = Field("", max_length=500)
    part_number: str = Field("", max_length=120)
    nsn: str = Field("", max_length=40)
    brand: str = Field("", max_length=120)
    quantity: Optional[float] = Field(None, gt=0)
    unit: str = Field("EA", max_length=20)
    product_type: ProductType = ProductType.GENERAL_MRO
    supplier: str = Field("", max_length=120)
    supplier_unit_cost: Optional[float] = Field(None, ge=0)
    freight: Optional[float] = Field(None, ge=0)  # supplier-quoted freight for this line
    # Lowest delivered unit price a buyer can see (GSA Advantage, Grainger, Amazon Business).
    market_unit_price: Optional[float] = Field(None, ge=0)


class EstimateLine(EstimateLineIn):
    id: int
    line_no: int


class EstimateInputs(BaseModel):
    """Estimate-level inputs."""

    freight_quoted: Optional[float] = Field(None, ge=0)  # one freight quote for the whole order
    other_costs: float = Field(0.0, ge=0)                # labels, packaging, anything else
    notes: str = Field("", max_length=2000)


class PricedLine(BaseModel):
    line_no: int
    clin: str
    description: str
    part_number: str
    quantity: Optional[float]
    unit: str
    product_type: ProductType
    markup_pct: float
    floor_pct: float = 0.0
    market_unit_price: Optional[float] = None
    markup_unit_price: Optional[float] = None    # what the markup rule alone would charge
    price_basis: str = ""                        # "markup" or "market"
    net_profit: Optional[float] = None           # after this line's share of the card fee
    margin_pct: Optional[float] = None
    goods_cost: Optional[float] = None
    freight: Optional[float] = None
    freight_estimated: bool = False
    other_costs: Optional[float] = None
    line_cost: Optional[float] = None
    unit_price: Optional[float] = None
    line_total: Optional[float] = None
    missing: list[str] = Field(default_factory=list)


class EstimateResult(BaseModel):
    lines: list[PricedLine]
    goods_cost: float
    freight_total: float
    other_costs: float
    cost_total: float
    card_fee_pct: float
    card_fee: float
    price_total: float
    net_profit: float
    margin_pct: float
    floor_pct: float = 0.0                       # sales-weighted floor across the lines
    required_profit: float
    verdict: Verdict
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    supplier_cost_cut_needed: Optional[float] = None
    min_passing_price: Optional[float] = None
    acquisition_band: str = ""


class Estimate(BaseModel):
    id: int
    opportunity_id: int
    inputs: EstimateInputs
    lines: list[EstimateLine]
    result: EstimateResult
    created_at: str
    updated_at: str


# ---------------------------------------------------------------------------
# Service / construction estimates (labor, subs, materials, equipment)
# ---------------------------------------------------------------------------


class WorkType(str, Enum):
    SERVICES = "services"                          # janitorial, grounds, inspections, maintenance
    SPECIALTY_TRADE = "specialty_trade"            # roofing, HVAC, electrical, painting (NAICS 238)
    GENERAL_CONSTRUCTION = "general_construction"  # building / renovation as the GC (NAICS 236)


WORK_TYPE_LABELS = {
    WorkType.SERVICES: "Services",
    WorkType.SPECIALTY_TRADE: "Specialty trade construction",
    WorkType.GENERAL_CONSTRUCTION: "General construction",
}


class WageRule(str, Enum):
    SCA = "SCA"    # Service Contract Act wage determination (wage + health & welfare)
    DBA = "DBA"    # Davis-Bacon wage determination (wage + fringe)
    NONE = "none"  # no wage determination applies


class ServiceCategory(str, Enum):
    LABOR = "labor"
    SUBCONTRACTOR = "subcontractor"
    MATERIALS = "materials"
    EQUIPMENT = "equipment"
    OTHER = "other"


SERVICE_CATEGORY_LABELS = {
    ServiceCategory.LABOR: "Labor (your crew)",
    ServiceCategory.SUBCONTRACTOR: "Subcontractor quote",
    ServiceCategory.MATERIALS: "Materials / supplies",
    ServiceCategory.EQUIPMENT: "Equipment / rental",
    ServiceCategory.OTHER: "Other direct cost",
}


class ServiceLineIn(BaseModel):
    """One cost line. Labor uses hours, wage and fringe; every other category uses amount."""
    category: ServiceCategory = ServiceCategory.LABOR
    clin: str = ""
    description: str = ""
    hours: Optional[float] = Field(None, ge=0)        # labor: hours in the base year
    wage_rate: Optional[float] = Field(None, ge=0)    # labor: $/hour (from the wage determination if one applies)
    fringe_rate: Optional[float] = Field(None, ge=0)  # labor: $/hour H&W (SCA) or fringe (DBA)
    amount: Optional[float] = Field(None, ge=0)       # sub quote / materials / equipment / other, base year
    similarly_situated: bool = False                  # sub is also an SDVOSB: its work counts as yours


class ServiceLine(ServiceLineIn):
    id: int
    line_no: int


class ServiceInputs(BaseModel):
    work_type: WorkType = WorkType.SERVICES
    wage_rule: WageRule = WageRule.SCA
    set_aside: bool = False                                # small-business / SDVOSB set-aside
    option_years: int = Field(0, ge=0, le=9)
    escalation_pct: Optional[float] = Field(None, ge=0, le=25)  # None = SERVICE_ESCALATION_PCT
    price_to_beat: Optional[float] = Field(None, gt=0)    # incumbent's base-year price, if known
    notes: str = ""


class PricedServiceLine(BaseModel):
    line_no: int
    clin: str
    category: ServiceCategory
    description: str
    similarly_situated: bool = False
    hours: Optional[float] = None
    cost_per_hour: Optional[float] = None       # labor: wage + leave + payroll burden + fringe
    direct_cost: Optional[float] = None         # base year
    base_price: Optional[float] = None          # this line's share of the base-year price
    billing_rate: Optional[float] = None        # labor: base_price / hours
    year_prices: list[float] = Field(default_factory=list)  # base year, then each option year
    line_total: Optional[float] = None          # all years


class ServiceResult(BaseModel):
    lines: list[PricedServiceLine]
    # base-year cost build-up
    labor_cost: float
    overhead: float
    subcontract_cost: float
    materials_cost: float
    equipment_cost: float
    other_cost: float
    ga: float
    bond_required: bool
    bond_premium: float
    base_cost: float
    # rates used (from settings)
    payroll_burden_pct: float
    paid_leave_pct: float
    overhead_pct: float
    ga_pct: float
    profit_pct: float
    bond_rate_pct: float
    escalation_pct: float
    # price
    rules_base_price: float
    price_to_beat_target: Optional[float] = None
    price_basis: str = "rules"                  # rules | price_to_beat
    base_price: float
    year_labels: list[str] = Field(default_factory=list)
    year_prices: list[float] = Field(default_factory=list)
    year_costs: list[float] = Field(default_factory=list)
    price_total: float                          # whole contract, options included
    cost_total: float
    net_profit: float
    margin_pct: float
    floor_pct: float
    required_profit: float
    min_passing_base_price: Optional[float] = None
    # limitations on subcontracting
    los_pct: Optional[float] = None             # % paid to subs that are not similarly situated
    los_limit_pct: float
    verdict: Verdict
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    acquisition_band: str = ""


class ServiceEstimate(BaseModel):
    id: int
    opportunity_id: int
    inputs: ServiceInputs
    lines: list[ServiceLine]
    result: ServiceResult
    created_at: str
    updated_at: str
