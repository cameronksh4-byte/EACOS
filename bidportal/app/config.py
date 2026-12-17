"""Application settings.

All settings come from environment variables (loaded from a local ``.env`` file
if present). ``Settings`` is a Pydantic model so bad values fail fast with a
clear error instead of surfacing later as a confusing API failure.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

BASE_DIR = Path(__file__).resolve().parent.parent

# Load .env from the project root (no error if it does not exist).
load_dotenv(BASE_DIR / ".env")


def _csv(name: str, default: str) -> list[str]:
    raw = os.getenv(name) or default  # a blank value in .env means "use the default"
    return [part.strip() for part in raw.split(",") if part.strip()]


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw and raw.strip() else default


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw and raw.strip() else default


# Product-focused NAICS codes common on VA supply buys. Edit in .env.
DEFAULT_NAICS = ",".join(
    [
        "423450",  # Medical, dental & hospital equipment wholesalers
        "423430",  # Computer & peripheral equipment wholesalers
        "423610",  # Electrical apparatus wholesalers
        "423710",  # Hardware wholesalers
        "423720",  # Plumbing & heating equipment wholesalers
        "423730",  # HVAC equipment & supplies wholesalers
        "423840",  # Industrial supplies wholesalers
        "423850",  # Service establishment equipment (janitorial) wholesalers
        "424130",  # Industrial & personal service paper wholesalers
        "424690",  # Other chemical wholesalers
        "339112",  # Surgical & medical instrument manufacturing
        "339113",  # Surgical appliance & supplies manufacturing
        "334111",  # Electronic computer manufacturing
        "334118",  # Computer terminal & peripheral manufacturing
        "333415",  # HVAC & commercial refrigeration equipment manufacturing
        "333413",  # Industrial fans, blowers & air purification (filters)
        "322291",  # Sanitary paper product manufacturing
        "325612",  # Polish & other sanitation good manufacturing
    ]
)

# Product Service Code (PSC) prefixes for supplies. A notice matches if its
# PSC starts with any of these.
DEFAULT_PSC_PREFIXES = "41,42,45,51,52,53,59,61,62,65,66,70,72,73,75,79,80,84,85"

DEFAULT_KEYWORDS = (
    "filter,hvac,janitorial,paper towel,toilet tissue,soap,sanitizer,glove,"
    "gloves,supplies,supply,tools,lamp,ballast,battery,batteries,monitor,"
    "laptop,toner,mop,trash liner,can liner,disinfectant,wipes,pump,valve,"
    "thermostat,belt,motor,brand name or equal,medical supplies,dme,"
    "wheelchair,walker,exam table,ppe,mask,gown,cleaning"
)

DEFAULT_EXCLUDE = (
    "construction services,design-build,architect-engineer,a-e services,"
    "hospice,nursing home,dialysis,transportation of beneficiaries,"
    "lease of space,leased space,elevator maintenance,guard services"
)


# Product types used by the fixed-rule estimator, with their default markup %.
# Each can be changed in .env with MARKUP_<TYPE IN CAPITALS>, e.g. MARKUP_IT=8.
# Set from distributor margins and how small VA product buys are decided
# (lowest acceptable price usually wins); retune after about 30 bids per type.
PRODUCT_TYPE_MARKUPS: dict[str, float] = {
    "janitorial": 12.0,
    "paper_toiletries": 12.0,
    "hvac_filters": 18.0,
    "electrical_lighting": 12.0,
    "furniture": 12.0,
    "general_mro": 15.0,
    "medical": 10.0,
    "it": 6.0,
}

# Margin floor % by product type. Types not listed use MARGIN_FLOOR_PCT.
# Change one in .env with MARGIN_FLOOR_<TYPE>, e.g. MARGIN_FLOOR_IT=4.
PRODUCT_TYPE_FLOORS: dict[str, float] = {
    "medical": 5.0,
    "it": 5.0,
}

# Thin-margin types whose under-floor bids are flagged for your review
# instead of rejected (REVIEW_TYPES in .env).
DEFAULT_REVIEW_TYPES = "medical,it"


class Settings(BaseModel):
    """Validated runtime settings."""

    # --- SAM.gov ---------------------------------------------------------
    sam_api_key: str = ""
    sam_base_url: str = "https://api.sam.gov/opportunities/v2/search"
    sam_desc_url: str = "https://api.sam.gov/prod/opportunities/v1/noticedesc"
    sam_daily_call_limit: int = Field(10, ge=1)
    sam_agency_param: str = "organizationName"
    sam_agencies: list[str] = Field(default_factory=lambda: ["Veterans Affairs"])
    sam_agency_match: list[str] = Field(default_factory=lambda: ["VETERANS AFFAIRS"])
    sam_ptypes: list[str] = Field(default_factory=lambda: ["r", "k", "o"])
    sam_split_ptypes: bool = False
    sam_set_asides: list[str] = Field(default_factory=list)
    sam_lookback_days: int = Field(2, ge=1, le=364)
    sam_page_limit: int = Field(1000, ge=1, le=1000)
    sam_max_pages: int = Field(3, ge=1)
    sam_max_desc_fetch: int = Field(7, ge=0)
    sam_download_attachments: bool = False
    sam_max_attachments_per_notice: int = Field(3, ge=0)
    sam_max_attachment_mb: float = Field(10.0, gt=0)
    sam_search_cache_hours: float = Field(12.0, ge=0)

    # --- USAspending -----------------------------------------------------
    usaspending_url: str = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
    usaspending_min_interval: float = Field(1.5, ge=0)
    usaspending_years: int = Field(5, ge=1, le=15)
    usaspending_cache_hours: float = Field(24.0, ge=0)
    usaspending_agency: str = "Department of Veterans Affairs"

    # --- Filtering -------------------------------------------------------
    naics_codes: list[str] = Field(default_factory=list)
    psc_prefixes: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    min_relevance_score: float = 25.0

    # --- Thresholds & pricing -------------------------------------------
    micro_purchase_threshold: float = 15_000.0
    simplified_acquisition_threshold: float = 350_000.0
    default_markup_pct: float = Field(18.0, ge=0, le=500)
    default_card_fee_pct: float = Field(0.0, ge=0, le=10)

    # --- Fixed-rule estimator -------------------------------------------
    markups: dict[str, float] = Field(default_factory=lambda: dict(PRODUCT_TYPE_MARKUPS))
    margin_floor_pct: float = Field(8.0, ge=0, lt=100)          # default floor for every type
    margin_floors: dict[str, float] = Field(default_factory=lambda: dict(PRODUCT_TYPE_FLOORS))  # per-type floors
    review_types: list[str] = Field(default_factory=lambda: DEFAULT_REVIEW_TYPES.split(","))
    market_undercut_pct: float = Field(1.0, ge=0, lt=50)        # quote this % under the market low
    min_profit_dollars: float = Field(75.0, ge=0)
    freight_default_pct: float = Field(8.0, ge=0, le=100)
    freight_min_dollars: float = Field(25.0, ge=0)
    card_fee_pct: float = Field(3.0, ge=0, lt=50)  # added to bids at or under the micro-purchase threshold

    # --- Service / construction estimator -------------------------------
    service_payroll_burden_pct: float = Field(15.0, ge=0, le=100)   # FICA, FUTA, SUTA, workers' comp on wages
    service_paid_leave_pct: float = Field(6.0, ge=0, le=50)         # SCA holidays + vacation on wages and H&W
    service_overhead_pct: float = Field(15.0, ge=0, le=200)         # on direct labor
    service_ga_pct: float = Field(8.0, ge=0, le=100)                # on all costs
    service_profit_pct: float = Field(12.0, ge=0, le=100)           # on total cost
    service_margin_floor_pct: float = Field(10.0, ge=0, lt=100)
    service_escalation_pct: float = Field(3.0, ge=0, le=25)         # per option year
    bond_rate_pct: float = Field(2.5, ge=0, lt=20)                  # performance + payment bond premium
    bond_threshold: float = Field(150_000.0, ge=0)                  # Miller Act bonds on construction

    # --- Briefing & scheduler -------------------------------------------
    brief_window_hours: int = Field(48, ge=1)
    brief_max_items: int = Field(15, ge=1)
    schedule_time: str = "06:30"
    timezone: str = "America/Chicago"
    scheduler_enabled: bool = True

    # --- Company (used in RFQ emails) -----------------------------------
    company_name: str = "Your Company LLC"
    company_uei: str = ""
    company_cage: str = ""
    company_contact_name: str = ""
    company_email: str = ""
    company_phone: str = ""
    company_address: str = ""

    # --- Paths -----------------------------------------------------------
    database_path: Path = BASE_DIR / "data" / "bidportal.db"
    cache_dir: Path = BASE_DIR / "cache"
    briefings_dir: Path = BASE_DIR / "briefings"

    @field_validator("schedule_time")
    @classmethod
    def _check_time(cls, value: str) -> str:
        hour, _, minute = value.partition(":")
        if not (hour.isdigit() and minute.isdigit() and 0 <= int(hour) < 24 and 0 <= int(minute) < 60):
            raise ValueError("SCHEDULE_TIME must look like HH:MM (24-hour clock)")
        return f"{int(hour):02d}:{int(minute):02d}"

    @field_validator("sam_ptypes")
    @classmethod
    def _check_ptypes(cls, value: list[str]) -> list[str]:
        allowed = set("upasogkir")
        bad = [v for v in value if v not in allowed]
        if bad:
            raise ValueError(f"Unknown SAM ptype codes: {bad}. Allowed: {sorted(allowed)}")
        return value

    @field_validator("markups")
    @classmethod
    def _check_markups(cls, value: dict[str, float]) -> dict[str, float]:
        bad = {k: v for k, v in value.items() if not 0 <= v <= 500}
        if bad:
            raise ValueError(f"MARKUP_* values must be between 0 and 500: {bad}")
        missing = set(PRODUCT_TYPE_MARKUPS) - set(value)
        if missing:
            raise ValueError(f"Missing markups for product types: {sorted(missing)}")
        return value

    @field_validator("margin_floors")
    @classmethod
    def _check_floors(cls, value: dict[str, float]) -> dict[str, float]:
        bad = {k: v for k, v in value.items() if k not in PRODUCT_TYPE_MARKUPS or not 0 <= v < 100}
        if bad:
            raise ValueError(f"MARGIN_FLOOR_<TYPE> values must be 0-99 for a known product type: {bad}")
        return value

    @field_validator("review_types")
    @classmethod
    def _check_review_types(cls, value: list[str]) -> list[str]:
        value = [v.strip().lower() for v in value if v.strip()]
        bad = [v for v in value if v not in PRODUCT_TYPE_MARKUPS]
        if bad:
            raise ValueError(f"REVIEW_TYPES has unknown product types {bad}. Use: {', '.join(PRODUCT_TYPE_MARKUPS)}")
        return value

    def floor_for(self, product_type: str) -> float:
        """Margin floor % for one product type (MARGIN_FLOOR_<TYPE>, else MARGIN_FLOOR_PCT)."""
        return self.margin_floors.get(product_type, self.margin_floor_pct)

    @property
    def has_sam_key(self) -> bool:
        return bool(self.sam_api_key.strip())

    def ensure_dirs(self) -> None:
        for path in (self.database_path.parent, self.cache_dir, self.briefings_dir):
            path.mkdir(parents=True, exist_ok=True)


def _default_database_path() -> Path:
    """The database file to use when DATABASE_PATH is not set.

    The app was called fedbid before it was renamed Bid Portal. If an older
    data/fedbid.db is present and no data/bidportal.db exists yet, keep using
    the old file so saved opportunities and estimates carry over.
    """
    new = BASE_DIR / "data" / "bidportal.db"
    old = BASE_DIR / "data" / "fedbid.db"
    if not new.exists() and old.exists():
        return old
    return new


def _path(name: str, default: Path) -> Path:
    raw = os.getenv(name)
    if not raw:
        return default
    path = Path(raw).expanduser()
    return path if path.is_absolute() else BASE_DIR / path


def load_settings() -> Settings:
    """Build settings from the environment."""
    floor_default = _float("MARGIN_FLOOR_PCT", 8.0)
    return Settings(
        sam_api_key=os.getenv("SAM_API_KEY", ""),
        sam_base_url=os.getenv("SAM_BASE_URL") or "https://api.sam.gov/opportunities/v2/search",
        sam_desc_url=os.getenv("SAM_DESC_URL") or "https://api.sam.gov/prod/opportunities/v1/noticedesc",
        sam_daily_call_limit=_int("SAM_DAILY_CALL_LIMIT", 10),
        sam_agency_param=os.getenv("SAM_AGENCY_PARAM") or "organizationName",
        sam_agencies=_csv("SAM_AGENCIES", "Veterans Affairs"),
        sam_agency_match=[a.upper() for a in _csv("SAM_AGENCY_MATCH", "VETERANS AFFAIRS")],
        sam_ptypes=_csv("SAM_PTYPES", "r,k,o"),
        sam_split_ptypes=_bool("SAM_SPLIT_PTYPES", False),
        sam_set_asides=_csv("SAM_SET_ASIDES", ""),
        sam_lookback_days=_int("SAM_LOOKBACK_DAYS", 2),
        sam_page_limit=_int("SAM_PAGE_LIMIT", 1000),
        sam_max_pages=_int("SAM_MAX_PAGES", 3),
        sam_max_desc_fetch=_int("SAM_MAX_DESC_FETCH", 7),
        sam_download_attachments=_bool("SAM_DOWNLOAD_ATTACHMENTS", False),
        sam_max_attachments_per_notice=_int("SAM_MAX_ATTACHMENTS_PER_NOTICE", 3),
        sam_max_attachment_mb=_float("SAM_MAX_ATTACHMENT_MB", 10.0),
        sam_search_cache_hours=_float("SAM_SEARCH_CACHE_HOURS", 12.0),
        usaspending_url=os.getenv(
            "USASPENDING_URL", "https://api.usaspending.gov/api/v2/search/spending_by_award/"
        ),
        usaspending_min_interval=_float("USASPENDING_MIN_INTERVAL", 1.5),
        usaspending_years=_int("USASPENDING_YEARS", 5),
        usaspending_cache_hours=_float("USASPENDING_CACHE_HOURS", 24.0),
        usaspending_agency=os.getenv("USASPENDING_AGENCY") or "Department of Veterans Affairs",
        naics_codes=_csv("NAICS_CODES", DEFAULT_NAICS),
        psc_prefixes=[p.upper() for p in _csv("PSC_PREFIXES", DEFAULT_PSC_PREFIXES)],
        keywords=[k.lower() for k in _csv("KEYWORDS", DEFAULT_KEYWORDS)],
        exclude_keywords=[k.lower() for k in _csv("EXCLUDE_KEYWORDS", DEFAULT_EXCLUDE)],
        min_relevance_score=_float("MIN_RELEVANCE_SCORE", 25.0),
        micro_purchase_threshold=_float("MICRO_PURCHASE_THRESHOLD", 15_000.0),
        simplified_acquisition_threshold=_float("SIMPLIFIED_ACQUISITION_THRESHOLD", 350_000.0),
        default_markup_pct=_float("DEFAULT_MARKUP_PCT", 18.0),
        default_card_fee_pct=_float("DEFAULT_CARD_FEE_PCT", 0.0),
        markups={k: _float(f"MARKUP_{k.upper()}", v) for k, v in PRODUCT_TYPE_MARKUPS.items()},
        margin_floor_pct=floor_default,
        margin_floors={k: _float(f"MARGIN_FLOOR_{k.upper()}", PRODUCT_TYPE_FLOORS.get(k, floor_default))
                       for k in PRODUCT_TYPE_MARKUPS},
        review_types=_csv("REVIEW_TYPES", DEFAULT_REVIEW_TYPES),
        market_undercut_pct=_float("MARKET_UNDERCUT_PCT", 1.0),
        min_profit_dollars=_float("MIN_PROFIT_DOLLARS", 75.0),
        freight_default_pct=_float("FREIGHT_DEFAULT_PCT", 8.0),
        freight_min_dollars=_float("FREIGHT_MIN_DOLLARS", 25.0),
        card_fee_pct=_float("CARD_FEE_PCT", 3.0),
        service_payroll_burden_pct=_float("SERVICE_PAYROLL_BURDEN_PCT", 15.0),
        service_paid_leave_pct=_float("SERVICE_PAID_LEAVE_PCT", 6.0),
        service_overhead_pct=_float("SERVICE_OVERHEAD_PCT", 15.0),
        service_ga_pct=_float("SERVICE_GA_PCT", 8.0),
        service_profit_pct=_float("SERVICE_PROFIT_PCT", 12.0),
        service_margin_floor_pct=_float("SERVICE_MARGIN_FLOOR_PCT", 10.0),
        service_escalation_pct=_float("SERVICE_ESCALATION_PCT", 3.0),
        bond_rate_pct=_float("BOND_RATE_PCT", 2.5),
        bond_threshold=_float("BOND_THRESHOLD", 150_000.0),
        brief_window_hours=_int("BRIEF_WINDOW_HOURS", 48),
        brief_max_items=_int("BRIEF_MAX_ITEMS", 15),
        schedule_time=os.getenv("SCHEDULE_TIME") or "06:30",
        timezone=os.getenv("TIMEZONE") or "America/Chicago",
        scheduler_enabled=_bool("SCHEDULER_ENABLED", True),
        company_name=os.getenv("COMPANY_NAME") or "Your Company LLC",
        company_uei=os.getenv("COMPANY_UEI", ""),
        company_cage=os.getenv("COMPANY_CAGE", ""),
        company_contact_name=os.getenv("COMPANY_CONTACT_NAME", ""),
        company_email=os.getenv("COMPANY_EMAIL", ""),
        company_phone=os.getenv("COMPANY_PHONE", ""),
        company_address=os.getenv("COMPANY_ADDRESS", ""),
        database_path=_path("DATABASE_PATH", _default_database_path()),
        cache_dir=_path("CACHE_DIR", BASE_DIR / "cache"),
        briefings_dir=_path("BRIEFINGS_DIR", BASE_DIR / "briefings"),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings singleton. Tests call ``get_settings.cache_clear()``."""
    settings = load_settings()
    settings.ensure_dirs()
    return settings
