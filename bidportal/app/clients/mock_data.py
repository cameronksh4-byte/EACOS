"""Offline fixtures so the whole system can be exercised without a SAM.gov key.

The notices mirror the structure of real SAM.gov v2 ``opportunitiesData``
records. Every notice id starts with ``MOCK-`` and every record is stored with
``is_mock = 1`` so it is labelled in the UI and can be removed with
``python main.py purge-mock``. Vendor names in mock award history are
deliberately fictional.
"""
from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from app.config import Settings
from app.schemas import AwardBenchmark

VA_PATH = "VETERANS AFFAIRS, DEPARTMENT OF.VETERANS AFFAIRS, DEPARTMENT OF"
NCO17 = "247-NETWORK CONTRACT OFFICE 17 (36C257)"
NCO17_ADDR = {"zipcode": "76102", "city": "Fort Worth", "countryCode": "USA", "state": "TX"}


def _pop(city: str, state: str, zip_code: str) -> dict[str, Any]:
    return {
        "city": {"code": "", "name": city},
        "state": {"code": state, "name": state},
        "zip": zip_code,
        "country": {"code": "USA", "name": "UNITED STATES"},
    }


def _deadline(days: int) -> str:
    when = datetime.now(timezone(timedelta(hours=-6))).replace(hour=14, minute=0, second=0, microsecond=0)
    return (when + timedelta(days=days)).isoformat()


def _posted(days_ago: int) -> str:
    return (date.today() - timedelta(days=days_ago)).isoformat()


def _poc(name: str, email: str) -> list[dict[str, Any]]:
    return [{"type": "primary", "fullName": name, "email": email, "phone": "", "title": "Contract Specialist", "fax": ""}]


def mock_notices() -> list[dict[str, Any]]:
    """Return a fresh list of mock search records (dates relative to today)."""
    base = "https://sam.gov/opp/{}/view"
    desc = "https://api.sam.gov/prod/opportunities/v1/noticedesc?noticeid={}"
    records = [
        {
            "noticeId": "MOCK-0001",
            "title": "HVAC Air Filters - Harlingen VA Health Care Center (Brand Name or Equal)",
            "solicitationNumber": "MOCK-36C25727Q0101",
            "type": "Combined Synopsis/Solicitation",
            "postedDate": _posted(0),
            "responseDeadLine": _deadline(7),
            "naicsCode": "333413",
            "classificationCode": "4130",
            "typeOfSetAside": "SDVOSBC",
            "typeOfSetAsideDescription": "Service-Disabled Veteran-Owned Small Business (SDVOSB) Set-Aside (FAR 19.14)",
            "fullParentPathName": f"{VA_PATH}.{NCO17}",
            "fullParentPathCode": "036.3600.36C257",
            "placeOfPerformance": _pop("Harlingen", "TX", "78550"),
            "officeAddress": NCO17_ADDR,
            "pointOfContact": _poc("Mock Contract Specialist", "mock.specialist@example.gov"),
            "resourceLinks": [],
        },
        {
            "noticeId": "MOCK-0002",
            "title": "Janitorial Paper Products - Paper Towels and Toilet Tissue (Brand Name or Equal)",
            "solicitationNumber": "MOCK-36C25727Q0102",
            "type": "Combined Synopsis/Solicitation",
            "postedDate": _posted(0),
            "responseDeadLine": _deadline(5),
            "naicsCode": "424130",
            "classificationCode": "8540",
            "typeOfSetAside": "SDVOSBC",
            "typeOfSetAsideDescription": "Service-Disabled Veteran-Owned Small Business (SDVOSB) Set-Aside (FAR 19.14)",
            "fullParentPathName": f"{VA_PATH}.{NCO17}",
            "fullParentPathCode": "036.3600.36C257",
            "placeOfPerformance": _pop("McAllen", "TX", "78503"),
            "officeAddress": NCO17_ADDR,
            "pointOfContact": _poc("Mock Contracting Officer", "mock.co@example.gov"),
            "resourceLinks": [],
        },
        {
            "noticeId": "MOCK-0003",
            "title": "Nitrile Exam Gloves - Brand Name Only",
            "solicitationNumber": "MOCK-36C25727Q0103",
            "type": "Solicitation",
            "postedDate": _posted(1),
            "responseDeadLine": _deadline(9),
            "naicsCode": "339113",
            "classificationCode": "6515",
            "typeOfSetAside": "SDVOSBC",
            "typeOfSetAsideDescription": "Service-Disabled Veteran-Owned Small Business (SDVOSB) Set-Aside (FAR 19.14)",
            "fullParentPathName": f"{VA_PATH}.{NCO17}",
            "fullParentPathCode": "036.3600.36C257",
            "placeOfPerformance": _pop("Harlingen", "TX", "78550"),
            "officeAddress": NCO17_ADDR,
            "pointOfContact": _poc("Mock Contract Specialist", "mock.specialist@example.gov"),
            "resourceLinks": [],
        },
        {
            "noticeId": "MOCK-0004",
            "title": "Computer Monitors 27-inch (TAA Compliant)",
            "solicitationNumber": "MOCK-36C25727Q0104",
            "type": "Combined Synopsis/Solicitation",
            "postedDate": _posted(1),
            "responseDeadLine": _deadline(6),
            "naicsCode": "334118",
            "classificationCode": "7025",
            "typeOfSetAside": "SBA",
            "typeOfSetAsideDescription": "Total Small Business Set-Aside (FAR 19.5)",
            "fullParentPathName": f"{VA_PATH}.{NCO17}",
            "fullParentPathCode": "036.3600.36C257",
            "placeOfPerformance": _pop("San Antonio", "TX", "78229"),
            "officeAddress": NCO17_ADDR,
            "pointOfContact": _poc("Mock Contract Specialist", "mock.specialist@example.gov"),
            "resourceLinks": [],
        },
        {
            "noticeId": "MOCK-0005",
            "title": "Sources Sought - Bariatric Wheelchairs and Walkers (DME)",
            "solicitationNumber": "MOCK-36C25727Q0105",
            "type": "Sources Sought",
            "postedDate": _posted(0),
            "responseDeadLine": _deadline(10),
            "naicsCode": "339113",
            "classificationCode": "6530",
            "typeOfSetAside": "",
            "typeOfSetAsideDescription": "",
            "fullParentPathName": f"{VA_PATH}.{NCO17}",
            "fullParentPathCode": "036.3600.36C257",
            "placeOfPerformance": _pop("Harlingen", "TX", "78550"),
            "officeAddress": NCO17_ADDR,
            "pointOfContact": _poc("Mock Contracting Officer", "mock.co@example.gov"),
            "resourceLinks": [],
        },
        {
            "noticeId": "MOCK-0006",
            "title": "Facilities Maintenance Tools - Digital Multimeters and Hand Tools",
            "solicitationNumber": "MOCK-36C25727Q0106",
            "type": "Combined Synopsis/Solicitation",
            "postedDate": _posted(0),
            "responseDeadLine": _deadline(4),
            "naicsCode": "423710",
            "classificationCode": "5120",
            "typeOfSetAside": "SDVOSBC",
            "typeOfSetAsideDescription": "Service-Disabled Veteran-Owned Small Business (SDVOSB) Set-Aside (FAR 19.14)",
            "fullParentPathName": f"{VA_PATH}.{NCO17}",
            "fullParentPathCode": "036.3600.36C257",
            "placeOfPerformance": _pop("Harlingen", "TX", "78550"),
            "officeAddress": NCO17_ADDR,
            "pointOfContact": _poc("Mock Contract Specialist", "mock.specialist@example.gov"),
            "resourceLinks": [],
        },
        {
            "noticeId": "MOCK-0007",
            "title": "Elevator Maintenance Services - Base Plus Four Option Years",
            "solicitationNumber": "MOCK-36C25727Q0107",
            "type": "Solicitation",
            "postedDate": _posted(0),
            "responseDeadLine": _deadline(20),
            "naicsCode": "238290",
            "classificationCode": "J014",
            "typeOfSetAside": "SDVOSBC",
            "typeOfSetAsideDescription": "Service-Disabled Veteran-Owned Small Business (SDVOSB) Set-Aside (FAR 19.14)",
            "fullParentPathName": f"{VA_PATH}.{NCO17}",
            "fullParentPathCode": "036.3600.36C257",
            "placeOfPerformance": _pop("Harlingen", "TX", "78550"),
            "officeAddress": NCO17_ADDR,
            "pointOfContact": _poc("Mock Contracting Officer", "mock.co@example.gov"),
            "resourceLinks": [],
        },
        {
            "noticeId": "MOCK-0008",
            "title": "Design-Build Construction Services - Parking Structure",
            "solicitationNumber": "MOCK-36C77627R0108",
            "type": "Presolicitation",
            "postedDate": _posted(1),
            "responseDeadLine": _deadline(30),
            "naicsCode": "236220",
            "classificationCode": "Y1JZ",
            "typeOfSetAside": "SDVOSBC",
            "typeOfSetAsideDescription": "Service-Disabled Veteran-Owned Small Business (SDVOSB) Set-Aside (FAR 19.14)",
            "fullParentPathName": f"{VA_PATH}.776-CFM CONSTRUCTION FACILITIES MANAGEMENT (36C776)",
            "fullParentPathCode": "036.3600.36C776",
            "placeOfPerformance": _pop("Houston", "TX", "77030"),
            "officeAddress": {"zipcode": "20420", "city": "Washington", "countryCode": "USA", "state": "DC"},
            "pointOfContact": _poc("Mock Contracting Officer", "mock.co@example.gov"),
            "resourceLinks": [],
        },
        {
            # Amendment to MOCK-0001: same solicitation number, new notice id.
            "noticeId": "MOCK-0001-A1",
            "title": "HVAC Air Filters - Harlingen VA Health Care Center (Brand Name or Equal) - Amendment 0001",
            "solicitationNumber": "MOCK-36C25727Q0101",
            "type": "Combined Synopsis/Solicitation",
            "postedDate": _posted(0),
            "responseDeadLine": _deadline(9),
            "naicsCode": "333413",
            "classificationCode": "4130",
            "typeOfSetAside": "SDVOSBC",
            "typeOfSetAsideDescription": "Service-Disabled Veteran-Owned Small Business (SDVOSB) Set-Aside (FAR 19.14)",
            "fullParentPathName": f"{VA_PATH}.{NCO17}",
            "fullParentPathCode": "036.3600.36C257",
            "placeOfPerformance": _pop("Harlingen", "TX", "78550"),
            "officeAddress": NCO17_ADDR,
            "pointOfContact": _poc("Mock Contract Specialist", "mock.specialist@example.gov"),
            "resourceLinks": [],
        },
    ]
    for record in records:
        record["uiLink"] = base.format(record["noticeId"])
        record["description"] = desc.format(record["noticeId"])
        record["active"] = "Yes"
    return records


MOCK_DESCRIPTIONS: dict[str, str] = {
    "MOCK-0001": """
<p>THIS IS A COMBINED SYNOPSIS/SOLICITATION FOR COMMERCIAL PRODUCTS. This requirement is a 100% set-aside
for Service-Disabled Veteran-Owned Small Businesses (SDVOSB). FOB Destination: Harlingen VA Health Care
Center, Warehouse Bldg 2, Harlingen TX 78550. Delivery within 30 days ARO.</p>
<p>Brand Name or Equal: Camfil or equal. Salient characteristics: MERV 13, 2-inch pleated, galvanized frame.</p>
<table>
<tr><td>CLIN 0001</td><td>Pleated air filter 24x24x2 MERV 13, Camfil 30/30 Dual 9 P/N 4000-24242</td><td>QTY 240 EA</td></tr>
<tr><td>CLIN 0002</td><td>Pleated air filter 20x25x2 MERV 13, P/N 4000-20252</td><td>QTY 180 EA</td></tr>
<tr><td>CLIN 0003</td><td>Bag filter 24x24x22 MERV 14, 8 pocket</td><td>QTY 60 EA</td></tr>
</table>
<p>Offerors must be registered in SAM and verified in the SBA VetCert database at time of offer.
Quotes due by email to the contract specialist.</p>
""",
    "MOCK-0002": """
<p>Combined synopsis/solicitation. SDVOSB set-aside. Deliver FOB Destination to McAllen VA Clinic, 901 E Hackberry
Ave, McAllen TX 78503. Brand Name or Equal - Kimberly-Clark Professional or equal.</p>
<ul>
<li>Item 1: Hard roll paper towels, 8 in x 800 ft, white, Kimberly-Clark 50606 or equal - Qty 120 CS</li>
<li>Item 2: Jumbo roll toilet tissue, 2-ply, 1000 ft, Kimberly-Clark 07805 or equal - Qty 90 CS</li>
<li>Item 3: Foam hand soap refill 1200 mL - Qty 48 CS</li>
</ul>
<p>Pricing must include delivery. Partial shipments not accepted.</p>
""",
    "MOCK-0003": """
<p>Solicitation for nitrile examination gloves, powder-free, sizes S/M/L/XL. BRAND NAME ONLY - Medline SensiCare
Silk. No substitutes will be accepted (see attached Justification for Brand Name). Set aside for SDVOSB.
FOB Destination Harlingen VA HCC.</p>
<p>Item 0001 Medline SensiCare Silk Nitrile Exam Glove, Medium, MDS19N2 - QTY 400 BX
Item 0002 Medline SensiCare Silk Nitrile Exam Glove, Large, MDS19N3 - QTY 400 BX
Item 0003 Medline SensiCare Silk Nitrile Exam Glove, Small, MDS19N1 - QTY 200 BX</p>
<p>The nonmanufacturer rule applies. Offerors who are not the manufacturer must supply the product of a
small business manufacturer unless a waiver applies.</p>
""",
    "MOCK-0004": """
<p>Combined synopsis/solicitation for 27-inch monitors. Total small business set-aside. All items must be
TAA compliant and new (no refurbished). Dell P2725H or equal. NSN not applicable.</p>
<p>CLIN 0001 Dell P2725H 27" IPS monitor, Part Number 210-BMKG, Qty 85 EA, 3-year advanced exchange warranty.</p>
<p>Deliver to Audie L. Murphy VA Medical Center, Warehouse, San Antonio TX 78229.</p>
""",
    "MOCK-0005": """
<p>SOURCES SOUGHT NOTICE - This is not a solicitation. The VA is conducting market research to determine whether
two or more capable SDVOSB or VOSB firms exist (Rule of Two) for bariatric wheelchairs (700 lb capacity) and
bariatric rollators. Responses should include company name, UEI, socioeconomic status, whether you are the
manufacturer or a distributor, the manufacturer's size status, and country of origin.</p>
<p>Estimated quantities: 25 EA bariatric wheelchairs; 40 EA bariatric walkers/rollators.</p>
""",
    "MOCK-0006": """
<p>Combined synopsis/solicitation. SDVOSB set-aside for facilities maintenance tools. Brand name or equal.</p>
<p>Line 1: Fluke 117 digital multimeter, Part No. FLUKE-117, Qty 12 EA
Line 2: Klein Tools 11-in-1 screwdriver/nut driver, P/N 32500, Qty 40 EA
Line 3: Milwaukee M18 cordless drill/driver kit, MFR Part # 2801-22CT, Qty 8 EA
Line 4: Insulated tool set 1000V, Qty 6 EA</p>
<p>Deliver FOB Destination to Harlingen VA HCC Engineering Shop.</p>
""",
    "MOCK-0007": "<p>Elevator maintenance services for the Harlingen campus. Base year plus four option years.</p>",
    "MOCK-0008": "<p>Design-build construction of a parking structure. Bonding required.</p>",
    "MOCK-0001-A1": "<p>Amendment 0001 extends the response deadline and answers vendor questions.</p>",
}


class MockSamClient:
    """Drop-in replacement for ``SamClient`` that never touches the network."""

    is_mock = True

    def __init__(self, settings: Settings):
        self.settings = settings
        self.calls_made = 0

    def remaining_quota(self) -> int:
        return 10**6

    def search_recent(self, posted_from: date, posted_to: date) -> Iterable[dict[str, Any]]:
        self.calls_made += 1
        yield from mock_notices()

    def fetch_description(self, notice_id: str, description_url: str) -> str:
        from app.textutil import html_to_text

        self.calls_made += 1
        return html_to_text(MOCK_DESCRIPTIONS.get(notice_id, ""))

    def download_attachments(self, notice_id: str, links: list[str]) -> list[dict[str, Any]]:
        return []


# ---------------------------------------------------------------------------
# Mock USAspending history
# ---------------------------------------------------------------------------

_MOCK_VENDORS = [
    "SAMPLE SUPPLY CO (MOCK)",
    "EXAMPLE FEDERAL DISTRIBUTORS LLC (MOCK)",
    "DEMO VETERAN SOLUTIONS INC (MOCK)",
    "PLACEHOLDER MEDICAL SUPPLY LLC (MOCK)",
    "TEST TECH RESELLER CORP (MOCK)",
]


class MockUsaSpendingClient:
    """Deterministic fake award history keyed on NAICS/PSC."""

    is_mock = True

    def __init__(self, settings: Settings):
        self.settings = settings
        self.calls_made = 0

    def benchmarks_for(
        self, naics: str, psc: str, office_code: str = "", state: str = "", max_results: int = 5
    ) -> list[AwardBenchmark]:
        self.calls_made += 1
        seed = int(hashlib.sha256(f"{naics}|{psc}".encode()).hexdigest(), 16)
        results = []
        for i in range(4):
            amount = round(2_500 + (seed >> (i * 8)) % 9_000 + i * 1_250.0, 2)
            qty = 50 + ((seed >> (i * 5)) % 200)
            office = office_code or "36C257"
            award_id = f"{office}MOCK{i + 1:04d}"
            start = (date.today() - timedelta(days=120 * (i + 1))).isoformat()
            results.append(
                AwardBenchmark(
                    award_key=f"MOCK_AWD_{award_id}",
                    award_id=award_id,
                    recipient_name=_MOCK_VENDORS[(seed + i) % len(_MOCK_VENDORS)],
                    award_amount=amount,
                    start_date=start,
                    awarding_sub_agency="Department of Veterans Affairs",
                    office_code=office,
                    naics=naics,
                    psc=psc,
                    description=f"MOCK AWARD - QTY {qty} EA - PSC {psc}",
                    pop_state=state or "TX",
                    pop_zip="",
                    match_basis=f"same VA office {office} · NAICS + PSC (mock data)",
                    est_quantity=float(qty),
                    est_unit_price=round(amount / qty, 2),
                    url="",
                )
            )
        return results[:max_results]


def mock_benchmarks(settings: Settings, naics: str, psc: str, office_code: str, state: str) -> list[AwardBenchmark]:
    return MockUsaSpendingClient(settings).benchmarks_for(naics, psc, office_code, state)


def is_mock_notice(notice_id: Optional[str]) -> bool:
    return bool(notice_id) and str(notice_id).startswith("MOCK-")
