"""Deterministic sourcing analysis: line items, product category, distributor
ranking, drop-ship guidance and Nonmanufacturer Rule (NMR) compliance flags.

Nothing here calls an API. The same input always gives the same output, so
results are explainable and testable.

The compliance notes are reminders, not legal advice. Always confirm with the
contracting officer and the solicitation's own clauses.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from app.config import Settings
from app.schemas import (
    Category,
    DistributorRecommendation,
    LineItem,
    NmrFlag,
    OpportunityIn,
    SourcingAnalysis,
)

# ---------------------------------------------------------------------------
# Brand knowledge
# ---------------------------------------------------------------------------

# Manufacturers that are large businesses (or units of large businesses) and
# commonly named in VA supply solicitations. Matching is case-insensitive on
# whole words.
LARGE_MANUFACTURERS: dict[str, str] = {
    "3M": "3M Company",
    "Honeywell": "Honeywell International",
    "Carrier": "Carrier Global",
    "Trane": "Trane Technologies",
    "Lennox": "Lennox International",
    "Daikin": "Daikin Industries",
    "Rheem": "Rheem Manufacturing",
    "Camfil": "Camfil AB",
    "AAF": "American Air Filter (Daikin)",
    "Flanders": "Flanders (Precisionaire)",
    "Kimberly-Clark": "Kimberly-Clark Corporation",
    "Georgia-Pacific": "Georgia-Pacific (Koch Industries)",
    "Procter & Gamble": "Procter & Gamble",
    "Clorox": "The Clorox Company",
    "Ecolab": "Ecolab",
    "Diversey": "Diversey (Solenis)",
    "Rubbermaid": "Newell Brands",
    "GOJO": "GOJO Industries",
    "Purell": "GOJO Industries",
    "Fluke": "Fluke (Fortive)",
    "Milwaukee": "Milwaukee Tool (Techtronic Industries)",
    "DeWalt": "Stanley Black & Decker",
    "Stanley": "Stanley Black & Decker",
    "Klein Tools": "Klein Tools",
    "Snap-on": "Snap-on Incorporated",
    "Eaton": "Eaton Corporation",
    "Schneider Electric": "Schneider Electric",
    "Square D": "Schneider Electric",
    "Siemens": "Siemens AG",
    "ABB": "ABB Ltd",
    "GE": "General Electric",
    "Philips": "Koninklijke Philips",
    "Kohler": "Kohler Co.",
    "Sloan": "Sloan Valve Company",
    "Grundfos": "Grundfos",
    "Medline": "Medline Industries",
    "Cardinal Health": "Cardinal Health",
    "McKesson": "McKesson Corporation",
    "Owens & Minor": "Owens & Minor",
    "Halyard": "Owens & Minor",
    "Stryker": "Stryker Corporation",
    "Medtronic": "Medtronic",
    "Baxter": "Baxter International",
    "BD": "Becton, Dickinson and Company",
    "Becton Dickinson": "Becton, Dickinson and Company",
    "Johnson & Johnson": "Johnson & Johnson",
    "Hillrom": "Baxter (Hillrom)",
    "Invacare": "Invacare Holdings",
    "Drive Medical": "Drive DeVilbiss Healthcare",
    "Dell": "Dell Technologies",
    "HP": "HP Inc.",
    "HPE": "Hewlett Packard Enterprise",
    "Lenovo": "Lenovo Group",
    "Apple": "Apple Inc.",
    "Microsoft": "Microsoft Corporation",
    "Cisco": "Cisco Systems",
    "Samsung": "Samsung Electronics",
    "LG": "LG Electronics",
    "Logitech": "Logitech International",
    "Xerox": "Xerox Holdings",
    "Canon": "Canon Inc.",
    "Brother": "Brother Industries",
    "Zebra": "Zebra Technologies",
    "APC": "Schneider Electric (APC)",
}

_BRAND_PATTERNS = {
    brand: re.compile(r"(?<![A-Za-z0-9])" + re.escape(brand) + r"(?![A-Za-z0-9])", re.IGNORECASE if len(brand) > 3 else 0)
    for brand in LARGE_MANUFACTURERS
}

BRAND_OR_EQUAL_RE = re.compile(r"brand[\s-]*name\s*(?:or|/)\s*equal|or\s+equal\b", re.IGNORECASE)
BRAND_ONLY_RE = re.compile(
    r"brand[\s-]*name\s*only|no\s+substitut|justification\s+for\s+(?:a\s+)?brand|sole\s+brand|only\s+(?:the\s+)?brand",
    re.IGNORECASE,
)
NMR_TEXT_RE = re.compile(r"non-?manufacturer", re.IGNORECASE)
FOB_DEST_RE = re.compile(r"F\.?O\.?B\.?\s*[-:]?\s*destination", re.IGNORECASE)
TAA_RE = re.compile(r"\bTAA\b|trade\s+agreements\s+act", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Line-item parsing
# ---------------------------------------------------------------------------

NSN_RE = re.compile(r"\b(\d{4}-\d{2}-\d{3}-\d{4})\b")
CLIN_RE = re.compile(r"^\s*(?:CLIN|ITEM|LINE)\s*(?:NO\.?|NUMBER|#)?\s*:?\s*([0-9]{1,4}[A-Z]{0,2})\b", re.IGNORECASE)
BARE_CLIN_RE = re.compile(r"^\s*(0\d{3}[A-Z]{0,2})\b")
QTY_RE = re.compile(
    r"\b(?:QTY|QUANTITY)\s*[:=]?\s*([\d,]+(?:\.\d+)?)\s*([A-Z]{1,4})?\b"
    r"|\b([\d,]+(?:\.\d+)?)\s*(EA|EACH|BX|BOX|BOXES|CS|CASE|CASES|PK|PKG|RL|ROLL|ROLLS|DZ|PR|PAIR|SET|SETS|KT|KIT|GAL|LB|FT)\b",
    re.IGNORECASE,
)
PART_RE = re.compile(
    r"\b(?:P/?N|PART\s*(?:NO\.?|NUMBER|#)|MFR\.?\s*PART\s*(?:NO\.?|#)?|MODEL\s*(?:NO\.?|#)?|ITEM\s*#)\s*[:#]?\s*"
    r"([A-Z0-9][A-Z0-9\-./]{2,30})",
    re.IGNORECASE,
)
# A trailing manufacturer-style code like "MDS19N2" or "50606" right after a brand.
BRAND_CODE_RE = re.compile(r"\b([A-Z]{2,5}\d{2,}[A-Z0-9-]*|\d{5,}(?:-\d+)?)\b")


def _split_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip(" \t-•*")
        if line:
            lines.append(line)
    return lines


def find_brands(text: str) -> list[str]:
    return [brand for brand, pattern in _BRAND_PATTERNS.items() if pattern.search(text)]


def parse_line_items(text: str) -> list[LineItem]:
    """Extract line items (CLIN, description, qty, unit, P/N, NSN, brand)."""
    items: list[LineItem] = []
    for line in _split_lines(text):
        clin_match = CLIN_RE.match(line) or BARE_CLIN_RE.match(line)
        qty_match = QTY_RE.search(line)
        nsn_match = NSN_RE.search(line)
        if not (clin_match or (qty_match and len(line) < 300) or nsn_match):
            continue
        # Skip prose like "within 30 days" — require a unit or explicit QTY or CLIN.
        if not clin_match and not nsn_match and qty_match and not (qty_match.group(1) or qty_match.group(4)):
            continue

        quantity: Optional[float] = None
        unit = ""
        if qty_match:
            number = qty_match.group(1) or qty_match.group(3)
            unit = (qty_match.group(2) or qty_match.group(4) or "").upper()
            try:
                quantity = float(number.replace(",", ""))
            except (AttributeError, ValueError):
                quantity = None
        if quantity is None and not clin_match and not nsn_match:
            continue

        brands = find_brands(line)
        part = ""
        part_match = PART_RE.search(line)
        if part_match:
            part = part_match.group(1).rstrip(".,;")
        elif brands:
            after = line[_BRAND_PATTERNS[brands[0]].search(line).end():]
            code_match = BRAND_CODE_RE.search(after)
            if code_match:
                part = code_match.group(1)

        description = line
        if clin_match:
            description = line[clin_match.end():]
        description = QTY_RE.sub("", description)
        description = re.sub(r"\s{2,}|\t", " ", description).strip(" ,;:-–")

        items.append(
            LineItem(
                clin=clin_match.group(1) if clin_match else "",
                description=description[:300],
                quantity=quantity,
                unit=unit,
                part_number=part,
                nsn=nsn_match.group(1) if nsn_match else "",
                brand=brands[0] if brands else "",
            )
        )
    return items


# ---------------------------------------------------------------------------
# Category classification
# ---------------------------------------------------------------------------

PSC_CATEGORY: list[tuple[str, Category, str]] = [
    ("6505", Category.MEDICAL, "pharmaceuticals"),
    ("6515", Category.MEDICAL, "med-surg"),
    ("6520", Category.MEDICAL, "dental"),
    ("6525", Category.MEDICAL, "imaging"),
    ("6530", Category.MEDICAL, "dme"),
    ("6532", Category.MEDICAL, "med-surg"),
    ("6540", Category.MEDICAL, "med-surg"),
    ("6545", Category.MEDICAL, "med-surg"),
    ("6550", Category.MEDICAL, "lab"),
    ("6640", Category.MEDICAL, "lab"),
    ("65", Category.MEDICAL, "med-surg"),
    ("70", Category.IT, "it-hardware"),
    ("7A", Category.IT, "it-hardware"),
    ("7B", Category.IT, "it-hardware"),
    ("7E", Category.IT, "it-hardware"),
    ("58", Category.IT, "networking"),
    ("41", Category.MRO, "hvac"),
    ("45", Category.MRO, "plumbing"),
    ("59", Category.MRO, "electrical"),
    ("61", Category.MRO, "electrical"),
    ("62", Category.MRO, "lighting"),
    ("53", Category.MRO, "fasteners"),
    ("51", Category.MRO, "tools"),
    ("52", Category.MRO, "tools"),
    ("6625", Category.MRO, "tools"),
    ("66", Category.MRO, "tools"),
    ("42", Category.MRO, "safety"),
    ("79", Category.MRO, "janitorial"),
    ("85", Category.MRO, "janitorial"),
    ("8540", Category.MRO, "janitorial"),
    ("47", Category.MRO, "plumbing"),
    ("48", Category.MRO, "plumbing"),
    ("43", Category.MRO, "plumbing"),
]

NAICS_CATEGORY: list[tuple[str, Category, str]] = [
    ("423450", Category.MEDICAL, "med-surg"),
    ("339112", Category.MEDICAL, "med-surg"),
    ("339113", Category.MEDICAL, "med-surg"),
    ("339114", Category.MEDICAL, "dental"),
    ("325412", Category.MEDICAL, "pharmaceuticals"),
    ("423430", Category.IT, "it-hardware"),
    ("3341", Category.IT, "it-hardware"),
    ("334210", Category.IT, "networking"),
    ("423730", Category.MRO, "hvac"),
    ("333413", Category.MRO, "hvac"),
    ("333415", Category.MRO, "hvac"),
    ("423720", Category.MRO, "plumbing"),
    ("423610", Category.MRO, "electrical"),
    ("423710", Category.MRO, "tools"),
    ("423840", Category.MRO, "tools"),
    ("423850", Category.MRO, "janitorial"),
    ("424130", Category.MRO, "janitorial"),
    ("322291", Category.MRO, "janitorial"),
    ("325612", Category.MRO, "janitorial"),
]

KEYWORD_CATEGORY: dict[str, tuple[Category, str]] = {
    "filter": (Category.MRO, "hvac"),
    "hvac": (Category.MRO, "hvac"),
    "thermostat": (Category.MRO, "hvac"),
    "paper towel": (Category.MRO, "janitorial"),
    "toilet tissue": (Category.MRO, "janitorial"),
    "soap": (Category.MRO, "janitorial"),
    "janitorial": (Category.MRO, "janitorial"),
    "can liner": (Category.MRO, "janitorial"),
    "multimeter": (Category.MRO, "tools"),
    "drill": (Category.MRO, "tools"),
    "screwdriver": (Category.MRO, "tools"),
    "valve": (Category.MRO, "plumbing"),
    "breaker": (Category.MRO, "electrical"),
    "lamp": (Category.MRO, "lighting"),
    "fastener": (Category.MRO, "fasteners"),
    "glove": (Category.MEDICAL, "med-surg"),
    "gown": (Category.MEDICAL, "med-surg"),
    "wheelchair": (Category.MEDICAL, "dme"),
    "walker": (Category.MEDICAL, "dme"),
    "rollator": (Category.MEDICAL, "dme"),
    "wound": (Category.MEDICAL, "med-surg"),
    "dental": (Category.MEDICAL, "dental"),
    "monitor": (Category.IT, "peripherals"),
    "laptop": (Category.IT, "it-hardware"),
    "desktop": (Category.IT, "it-hardware"),
    "toner": (Category.IT, "peripherals"),
    "switch": (Category.IT, "networking"),
}


def classify(opp: OpportunityIn, text: str) -> tuple[Category, str]:
    psc = (opp.psc or "").upper()
    for prefix, category, sub in PSC_CATEGORY:  # specific prefixes listed before general ones
        if psc.startswith(prefix):
            return category, sub
    for prefix, category, sub in NAICS_CATEGORY:
        if (opp.naics or "").startswith(prefix):
            return category, sub
    votes: dict[tuple[Category, str], int] = {}
    lowered = f"{opp.title} {text}".lower()
    for keyword, value in KEYWORD_CATEGORY.items():
        if keyword in lowered:
            votes[value] = votes.get(value, 0) + lowered.count(keyword)
    if votes:
        return max(votes.items(), key=lambda kv: (kv[1], kv[0][1]))[0]
    return Category.GENERAL, ""


# ---------------------------------------------------------------------------
# Distributor catalogue
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Distributor:
    name: str
    url: str
    category: Category
    strengths: tuple[str, ...]
    brands: tuple[str, ...]
    drop_ship: str
    account_notes: str
    base: float = 50.0


DISTRIBUTORS: list[Distributor] = [
    # --- Industrial / facility MRO ---------------------------------------
    Distributor(
        "Grainger (Government)", "https://www.grainger.com", Category.MRO,
        ("hvac", "electrical", "plumbing", "tools", "safety", "janitorial", "lighting", "fasteners"),
        ("3M", "Honeywell", "Fluke", "Milwaukee", "DeWalt", "Klein Tools", "Camfil", "AAF", "Rubbermaid", "Eaton"),
        "Ships to any address on the order; ask your rep to mark the order blind (no pricing or Grainger invoice in the box).",
        "Open a business account and ask for a government/reseller pricing review; send your resale certificate so you are not charged sales tax.",
        base=58,
    ),
    Distributor(
        "HD Supply Facilities Maintenance", "https://hdsupplysolutions.com", Category.MRO,
        ("janitorial", "hvac", "plumbing", "lighting", "electrical"),
        ("Kimberly-Clark", "Georgia-Pacific", "GOJO", "Purell", "Rubbermaid", "Kohler", "Sloan", "Camfil", "AAF", "Flanders"),
        "Next-day delivery in many metros; confirm third-party ship-to and blind packing slip with your account rep.",
        "Strong on janitorial paper, soap, HVAC filters and maintenance parts. Ask for a pro account and volume pricing.",
        base=55,
    ),
    Distributor(
        "Fastenal", "https://www.fastenal.com", Category.MRO,
        ("fasteners", "safety", "tools", "janitorial", "electrical"),
        ("3M", "Milwaukee", "DeWalt", "Klein Tools", "Honeywell"),
        "Local branches can stage and deliver; confirm whether the branch will deliver direct to the VA dock.",
        "Visit or call your nearest branch; they set up accounts locally and can quote same day.",
        base=50,
    ),
    Distributor(
        "MSC Industrial Supply", "https://www.mscdirect.com", Category.MRO,
        ("tools", "fasteners", "safety", "electrical"),
        ("Fluke", "Milwaukee", "DeWalt", "Klein Tools", "Snap-on", "3M"),
        "Ships to third-party addresses; request blind shipment on the PO.",
        "Strong on metalworking, cutting tools and precision measuring. Request a business account and quote desk.",
        base=48,
    ),
    Distributor(
        "McMaster-Carr", "https://www.mcmaster.com", Category.MRO,
        ("fasteners", "plumbing", "tools", "hvac", "electrical"),
        (),
        "Very fast shipping to any address, but packing slips are not blind by default; ask before using for drop-ship.",
        "Prices are listed online and rarely discounted for resellers; best for exact-spec parts, speed and availability.",
        base=44,
    ),
    # --- Medical / surgical & DME -----------------------------------------
    Distributor(
        "McKesson Medical-Surgical", "https://www.mckesson.com", Category.MEDICAL,
        ("med-surg", "lab", "dme", "pharmaceuticals"),
        ("Medline", "Cardinal Health", "BD", "3M", "Halyard", "Kimberly-Clark", "Drive Medical", "Invacare"),
        "Can ship direct to the VA facility; Rx-only devices may require the VA as the licensed ship-to.",
        "Ask whether they sell to government resellers and what end-user documentation they need.",
        base=56,
    ),
    Distributor(
        "Medline", "https://www.medline.com", Category.MEDICAL,
        ("med-surg", "dme"),
        ("Medline",),
        "Drop-ships from regional distribution centers; confirm blind shipping for a reseller order.",
        "Medline is also a large manufacturer: its private-label products are large-business products for NMR purposes.",
        base=54,
    ),
    Distributor(
        "Owens & Minor", "https://www.owens-minor.com", Category.MEDICAL,
        ("med-surg",),
        ("Halyard", "Owens & Minor"),
        "Primarily serves health systems; confirm reseller and drop-ship policy before quoting.",
        "Strong in PPE, gowns and surgical supplies.",
        base=46,
    ),
    Distributor(
        "Henry Schein", "https://www.henryschein.com", Category.MEDICAL,
        ("dental", "lab", "med-surg"),
        ("3M", "BD"),
        "Ships to the end-user address; confirm reseller ship-to and blind packing.",
        "Best for dental, lab and physician-office supplies.",
        base=46,
    ),
    Distributor(
        "Cardinal Health", "https://www.cardinalhealth.com", Category.MEDICAL,
        ("med-surg", "pharmaceuticals", "lab"),
        ("Cardinal Health",),
        "Ships to licensed facilities; confirm drop-ship rules for resellers.",
        "Cardinal is also a manufacturer: its own-brand products count as large-business products.",
        base=44,
    ),
    # --- IT & COTS hardware ------------------------------------------------
    Distributor(
        "D&H Distributing", "https://www.dandh.com", Category.IT,
        ("it-hardware", "peripherals", "networking"),
        ("Dell", "HP", "Lenovo", "Logitech", "Samsung", "LG", "APC", "Microsoft", "Cisco", "Brother", "Zebra"),
        "Blind drop-ship to end users is standard for reseller accounts.",
        "Known for onboarding small resellers; apply for a reseller account (EIN, resale certificate, credit application).",
        base=56,
    ),
    Distributor(
        "TD SYNNEX Public Sector", "https://www.tdsynnex.com", Category.IT,
        ("it-hardware", "peripherals", "networking"),
        ("Dell", "HP", "HPE", "Lenovo", "Cisco", "Apple", "Microsoft", "Samsung", "Xerox"),
        "Blind drop-ship to the government end user is standard for approved resellers.",
        "Apply for a reseller account; ask the public-sector team about government pricing and TAA-compliant SKUs.",
        base=54,
    ),
    Distributor(
        "Ingram Micro Public Sector", "https://www.ingrammicro.com", Category.IT,
        ("it-hardware", "peripherals", "networking"),
        ("Dell", "HP", "HPE", "Lenovo", "Cisco", "Apple", "Microsoft", "Samsung", "Logitech"),
        "Blind drop-ship to the end user is standard for reseller accounts.",
        "Apply for a reseller account; ask for the public-sector desk and country-of-origin (TAA) data on each SKU.",
        base=53,
    ),
]

SET_ASIDE_SOCIOECONOMIC = {"SDVOSBC", "SDVOSBS", "VSA", "VSS", "8A", "8AN", "HZC", "HZS", "WOSB", "WOSBSS", "EDWOSB", "EDWOSBSS"}
SET_ASIDE_SMALL = {"SBA", "SBP"}


def rank_distributors(
    category: Category, subcategory: str, brands: list[str], items: list[LineItem]
) -> list[DistributorRecommendation]:
    target = category if category != Category.GENERAL else Category.MRO
    part_heavy = sum(1 for i in items if i.part_number) >= max(1, len(items) // 2)
    recs: list[DistributorRecommendation] = []
    for index, dist in enumerate(DISTRIBUTORS):
        if dist.category != target:
            continue
        score = dist.base
        reasons: list[str] = []
        if subcategory and subcategory in dist.strengths:
            bonus = 25 - 3 * dist.strengths.index(subcategory)
            score += bonus
            reasons.append(f"strong in {subcategory}")
        brand_hits = [b for b in brands if b in dist.brands]
        if brand_hits:
            score += 10 * len(brand_hits)
            reasons.append("carries " + ", ".join(brand_hits))
        if part_heavy and dist.name == "McMaster-Carr":
            score += 8
            reasons.append("exact part numbers listed")
        if not reasons:
            reasons.append(f"general {target.value} distributor")
        recs.append(
            DistributorRecommendation(
                name=dist.name, url=dist.url, score=round(score - index * 0.01, 2), reasons=reasons,
                drop_ship=dist.drop_ship, account_notes=dist.account_notes,
            )
        )
    recs.sort(key=lambda r: -r.score)
    return recs


# ---------------------------------------------------------------------------
# Compliance flags
# ---------------------------------------------------------------------------


def nmr_flags(
    opp: OpportunityIn,
    text: str,
    category: Category,
    large_brands: list[str],
    brand_or_equal: bool,
    brand_only: bool,
    estimated_value: Optional[float],
    settings: Settings,
) -> list[NmrFlag]:
    flags: list[NmrFlag] = []
    set_aside = (opp.set_aside_code or "").upper()
    is_supply = bool(opp.psc) and opp.psc[0].isdigit() or category in {Category.MRO, Category.MEDICAL, Category.IT}
    socio = set_aside in SET_ASIDE_SOCIOECONOMIC
    small = set_aside in SET_ASIDE_SMALL
    mpt = settings.micro_purchase_threshold
    sat = settings.simplified_acquisition_threshold

    if is_supply and (socio or small) and large_brands:
        names = ", ".join(f"{b} ({LARGE_MANUFACTURERS[b]})" for b in large_brands)
        if brand_only:
            flags.append(NmrFlag(
                level="alert",
                title="Brand-name-only product from a large manufacturer",
                detail=(
                    f"The solicitation names {names} with no substitutes, on a {set_aside} set-aside. As a "
                    "nonmanufacturer you normally must supply a small business manufacturer's product made in the "
                    "U.S. (13 CFR 121.406; FAR 19.505). Check SBA's nonmanufacturer rule class-waiver list for this "
                    "NAICS/PSC, and ask the contracting officer whether an individual waiver was obtained, before you quote."
                ),
            ))
        else:
            flags.append(NmrFlag(
                level="warning",
                title="Large-manufacturer brand named",
                detail=(
                    f"{names} {'is' if len(large_brands) == 1 else 'are'} named"
                    f"{' as brand name or equal' if brand_or_equal else ''}. To meet the nonmanufacturer rule, look "
                    "for an equal product from a small U.S. manufacturer, or confirm an SBA class waiver covers this product."
                ),
            ))

    if is_supply and socio:
        if estimated_value is not None and estimated_value <= mpt:
            flags.append(NmrFlag(level="info", title="At or under the micro-purchase threshold",
                                 detail=f"Estimated value ${estimated_value:,.0f} is at or under ${mpt:,.0f}. "
                                        "Confirm which clauses the order actually includes."))
        else:
            flags.append(NmrFlag(
                level="info",
                title="Nonmanufacturer rule applies to this set-aside",
                detail=(
                    "SBA applies the nonmanufacturer rule to socioeconomic set-asides (SDVOSB, VOSB, 8(a), HUBZone, "
                    "WOSB) above the micro-purchase threshold. Get the manufacturer's name, size status and country "
                    "of origin from your distributor for every line."
                ),
            ))
    elif is_supply and small:
        if estimated_value is not None and mpt < estimated_value <= sat:
            flags.append(NmrFlag(
                level="info",
                title="Nonmanufacturer rule likely does not apply",
                detail=(
                    f"Small-business set-asides valued between ${mpt:,.0f} and ${sat:,.0f} are exempt from the "
                    "nonmanufacturer rule under SBA's regulation (13 CFR 121.406). Confirm the estimated value with "
                    "the solicitation."
                ),
            ))
        else:
            flags.append(NmrFlag(
                level="info",
                title="Check whether the nonmanufacturer rule applies",
                detail=(
                    "On a small-business set-aside above the simplified acquisition threshold, or when the value is "
                    "unknown, assume the nonmanufacturer rule applies until the solicitation says otherwise."
                ),
            ))

    if NMR_TEXT_RE.search(text):
        flags.append(NmrFlag(level="warning", title="Solicitation mentions the nonmanufacturer rule",
                             detail="Read that paragraph closely and keep the manufacturer documentation with your quote."))

    if category == Category.IT or TAA_RE.search(text):
        flags.append(NmrFlag(
            level="warning",
            title="Trade Agreements Act (TAA) country of origin",
            detail=(
                "Products usually must come from the U.S. or a TAA-designated country (for example, not China). Ask "
                "the distributor for the country of origin of each SKU and only quote TAA-compliant items."
            ),
        ))
    elif is_supply:
        flags.append(NmrFlag(
            level="info",
            title="Country of origin (Buy American)",
            detail="Ask the distributor for each item's country of origin; domestic end products may be required or preferred.",
        ))
    return flags


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def analyze(
    opp: OpportunityIn,
    text: str,
    settings: Settings,
    estimated_value: Optional[float] = None,
) -> SourcingAnalysis:
    """Analyse a notice given its full text (title + description + attachments)."""
    full_text = f"{opp.title}\n{text}"
    items = parse_line_items(text)
    category, sub = classify(opp, text)
    brands = find_brands(full_text)
    large = [b for b in brands if b in LARGE_MANUFACTURERS]
    or_equal = bool(BRAND_OR_EQUAL_RE.search(full_text))
    brand_only = bool(BRAND_ONLY_RE.search(full_text))

    drop_ship = (
        "Quote FOB Destination (delivered price) and have the distributor blind drop-ship to the VA delivery "
        "address in the solicitation. Put the PO/solicitation number and your company name on the packing slip, "
        "with no distributor invoice or pricing in the box. Confirm receiving hours and dock instructions."
    )
    if FOB_DEST_RE.search(text):
        drop_ship = "Solicitation says FOB Destination. " + drop_ship

    quantities = [i.quantity for i in items if i.quantity]
    return SourcingAnalysis(
        category=category,
        subcategory=sub,
        line_items=items,
        brands=brands,
        large_brands=large,
        brand_name_or_equal=or_equal,
        brand_name_only=brand_only,
        nmr_flags=nmr_flags(opp, full_text, category, large, or_equal, brand_only, estimated_value, settings),
        distributors=rank_distributors(category, sub, brands, items),
        drop_ship_note=drop_ship,
        total_quantity=sum(quantities) if quantities else None,
    )
