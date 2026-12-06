"""First-run seed data: launch roadmap, RGV portals, sample bids, prime contacts,
outreach templates and the company profile. Runs only when tables are empty."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import CompanyProfile, LaunchTask, OutreachTemplate, PrimeContact, Solicitation

VERIFY = "Verify on the official site before relying on it."

HHS_WARNING = (
    "MANDATORY PRIOR APPROVAL. Do not operate, bid or advertise until HHS approves this outside activity in writing. "
    "Strict exclusion: no direct or indirect work on HHSC/HHS contracts, subcontracts or HHS-funded projects while "
    "employed (and check post-employment restrictions before any after you leave). The citation supplied for this rule, "
    "34 Tex. Admin. Code § 20.158, could not be verified; confirm the controlling rule with the HHS Ethics Office "
    "(see also Texas Government Code ch. 572)."
)

LAUNCH_TASKS = [
    # ---- Compliance & Legal ---------------------------------------------------------------
    ("Compliance & Legal", "HHS Ethics: outside employment / activity disclosure",
     "Submit the HHS outside employment and activity request describing the business, hours and the HHSC exclusion. Wait for written approval.",
     0, "", HHS_WARNING, 1),
    ("Compliance & Legal", "Texas Veterans Commission: Veteran Verification Letter (VVL)",
     "VVL from the Texas Veterans Commission, required for the veteran-owned business fee waiver and franchise tax exemption.",
     0, "https://tvc.texas.gov/", "", 2),
    ("Compliance & Legal", "Comptroller Form 05-904: Franchise Tax Veteran-Owned Business Certification",
     "File with the Comptroller after formation (with the VVL). A qualifying new veteran-owned business is not subject to franchise "
     "tax and does not file the Public Information Report for its first five years.",
     0, "https://comptroller.texas.gov/taxes/franchise/veteran-business.php", "", 3),
    ("Compliance & Legal", "Secretary of State Form 205: Certificate of Formation (LLC)",
     "File online with the VVL to have the filing fee waived. If filed before the VVL is in hand, the 300 dollar fee is paid and "
     "may be refundable later. The task description named 'SOSUpload'; " + VERIFY,
     0, "https://www.sos.state.tx.us/corp/veterans.shtml", "", 4),
    ("Compliance & Legal", "IRS EIN", "Apply online at irs.gov after the LLC is approved. Free.", 0,
     "https://www.irs.gov/businesses/small-businesses-self-employed/apply-for-an-employer-identification-number-ein-online", "", 5),
    ("Compliance & Legal", "Dedicated business checking account",
     "Open with the certificate of formation and EIN. Keep business and personal money separate.", 0, "", "", 6),
    # ---- Procurement registrations -----------------------------------------------------------
    ("Procurement Registration", "SAM.gov entity registration (UEI and CAGE)",
     "Register at SAM.gov (free) with NAICS 541350 (Building Inspection Services), 541611 (Administrative Management "
     "Consulting), 561210 (Facilities Support Services), 238210 (Electrical Contractors) and 811210 (Electronic and Precision "
     "Equipment Repair). Renew every 12 months. Never pay a third party for 'SAM registration'.",
     0, "https://sam.gov/",
     "NAICS 238210: performing electrical work in Texas requires a TDLR Electrical Contractor License (TECL). Only bid electrical "
     "scope through a licensed partner until the firm holds a TECL. 811210 fit for solar O&M is uncertain; review before listing.", 10),
    ("Procurement Registration", "SBA VetCert (VOSB / SDVOSB)",
     "Federal veteran certification. Requires an active SAM.gov registration (UEI) first. The business must be small for its "
     "primary NAICS code and at least 51% owned and controlled by the veteran; SDVOSB also requires a VA service-connected "
     "disability rating. Documents: DD-214, VA rating letter (SDVOSB), certificate of formation, company agreement, EIN letter, "
     "plus SBA's checklist for an LLC. Free. SBA aims to decide within 90 days; certification lasts 3 years. Rename this task to "
     "'SBA VetCert SDVOSB' or 'SBA VetCert VOSB' so the capability statement shows the right label once Active. " + VERIFY, 0,
     "https://veterans.certify.sba.gov/",
     "Control rule (13 CFR 128.203): the veteran in the highest officer position generally must devote full time to the business "
     "during its normal operating hours, and outside employment must not prevent control. A full-time job elsewhere (such as at "
     "HHSC) can lead to denial. Decide when to apply with an APEX Accelerator counselor.", 11),
    ("Procurement Registration", "Texas Comptroller CMBL registration",
     "Centralized Master Bidders List for state solicitations. NIGP class-items: 918-31, 961-45, 910-52, 941-55 (confirm each "
     "description in the NIGP code list before selecting). Annual fee; HUB/VetHUB-certified vendors are typically exempt. " + VERIFY,
     70, "https://comptroller.texas.gov/purchasing/vendor/cmbl/", "", 13),
    ("Procurement Registration", "Texas VetHUB certification (Comptroller)",
     "Texas state certification for businesses at least 51% owned, managed and operated by a service-disabled veteran with a "
     "service-connected disability rating of 20% or more who is a Texas resident; principal place of business in Texas; for-profit "
     "and within the size standard in 34 TAC 20.294. Rules adopted May 2026 (34 TAC 20.281-20.298). Apply online through the "
     "Comptroller (no paper). Documents: DD-214, disability rating letter, business formation documents. Free; review up to 90 days; "
     "certification lasts up to 4 years. Questions: VetHUBProgram@cpa.texas.gov. " + VERIFY, 0,
     "https://www.comptroller.texas.gov/purchasing/vendor/hub/certification-process.php", "", 12),
    ("Procurement Registration", "TxDOT Pharr District (District 21) vendor outreach",
     "Register for TxDOT procurement notices and meet the Pharr District small-business/procurement contacts.", 0,
     "https://www.txdot.gov/", "", 14),
    # ---- RGV local portals -----------------------------------------------------------------
    *[("RGV Local Portal", f"{name}: vendor registration",
       f"Find the Purchasing / Vendor Registration page and register for bid notifications. {VERIFY}", 0, url, "", 20 + i)
      for i, (name, url) in enumerate([
          ("PSJA ISD", "https://www.psjaisd.us/"), ("McAllen ISD", "https://www.mcallenisd.org/"),
          ("Edinburg CISD", "https://www.ecisd.us/"), ("Weslaco ISD", "https://www.wisd.us/"),
          ("Brownsville ISD", "https://www.bisd.us/"), ("City of Pharr", "https://pharr-tx.gov/"),
          ("City of McAllen", "https://www.mcallen.net/"), ("Hidalgo County", "https://www.hidalgocounty.us/"),
          ("UTRGV", "https://www.utrgv.edu/"), ("South Texas College (STC)", "https://www.southtexascollege.edu/"),
      ])],
    # ---- Training & credentials --------------------------------------------------------------
    ("Training & Credentials", "Syracuse IVMF Onward to Opportunity (PMP / CAPM / Lean Six Sigma)",
     "No-cost career training for eligible veterans. Choose CAPM or PMP (if experience qualifies) and a Lean Six Sigma track.", 0,
     "https://ivmf.syracuse.edu/", "", 40),
    ("Training & Credentials", "USACE Construction Quality Management for Contractors (CQM-C)",
     "Required for many USACE CQC system managers. Offered through USACE districts and partner organizations; certificates are "
     "commonly valid for 5 years. " + VERIFY, None, "https://www.usace.army.mil/", "", 41),
    ("Training & Credentials", "OSHA 30-Hour Construction",
     "Take through an OSHA-authorized Outreach trainer or online provider.", None,
     "https://www.osha.gov/training/outreach", "", 42),
    ("Training & Credentials", "NABCEP PV Associate (then PV Installation Professional / Specialist)",
     "Entry-level PV credential; plan the PV Specialist path after field hours. " + VERIFY, None,
     "https://www.nabcep.org/", "", 43),
    # ---- Insurance -------------------------------------------------------------------------------
    ("Insurance", "General liability 1M per occurrence / 2M aggregate: certificate of insurance",
     "Quote with an accurate operations description (inspection, QA/QC, project controls, PV O&M documentation; no electrical work "
     "without a licensed partner). Renew annually.", None, "", "", 50),
    ("Insurance", "Professional liability (E&O) 1M: certificate of insurance",
     "Covers errors in inspection reports, reconciliations and recommendations. Renew annually.", None, "", "", 51),
]

TEMPLATES = [
    ("Prime intro: QA/QC support", "Email",
     "Veteran-owned QC support for {target_project}",
     "Hi {contact_name},\n\nI'm {my_name}, owner of {my_company}, a veteran-owned construction quality assurance and project "
     "controls firm in Pharr. I saw {company} is working on {target_project} and wanted to offer support where primes often "
     "need extra hands: three-phase QC documentation, daily QC reports with photo logs, punch-list tracking, and pay-application "
     "reconciliation against field-verified progress.\n\nI've attached a one-page sample daily QC report so you can see the "
     "format. If it would help on this job or an upcoming bid, I'd welcome 15 minutes to talk through scope and pricing.\n\n"
     "Thank you,\n{my_name}\n{my_company}\n{my_phone} | {my_email}"),
    ("Follow-up after sample report", "Email",
     "Following up: sample QC report for {company}",
     "Hi {contact_name},\n\nFollowing up on the sample daily QC report I sent for {target_project}. If your team needs QC "
     "documentation, closeout punch lists or a second set of eyes on subcontractor pay apps, I can turn work around quickly. "
     "Is there a good time this week for a short call?\n\nThank you,\n{my_name}\n{my_phone}"),
    ("LinkedIn connection note", "LinkedIn", "",
     "Hi {contact_name}, I run {my_company}, a veteran-owned QA/QC and project controls firm in Pharr. I support RGV primes with "
     "three-phase QC documentation, punch lists and pay-app reconciliation. I'd like to connect and learn what {company} needs "
     "on {target_project}."),
    ("Solar EPC: PV O&M and commissioning QA", "Email",
     "PV commissioning QA and O&M support in the Valley",
     "Hi {contact_name},\n\nI'm {my_name} with {my_company} in Pharr. Before founding the firm I installed and ran crews on "
     "residential solar. We support solar EPCs in the Rio Grande Valley with installation QA walkdowns, punch lists, production "
     "analysis and O&M documentation (electrical work is performed by licensed contractors). If {company} needs local QA "
     "coverage on {target_project}, I'd be glad to send a sample report.\n\n{my_name}\n{my_phone} | {my_email}"),
]


def _company_profile() -> dict:
    return {
        "company_name": "Harrington Infrastructure & Facility Group, LLC",
        "tagline": "Roofing · Spray Foam · Solar · Inspections · Facility Supplies · Grease Trap Service · Facility Maintenance",
        "city": "Pharr, Texas",
        "service_area": "Rio Grande Valley: Hidalgo, Cameron, Starr and Willacy counties",
        "poc_name": "",
        "poc_title": "Owner",
        "phone": "",
        "email": "",
        "website": "harringtonifg.com",
        "uei": "",
        "cage": "",
        "naics": [
            "238160 Roofing Contractors",
            "238310 Insulation Contractors (spray foam)",
            "238210 Electrical Contractors (solar PV)",
            "236220 Commercial Building Construction",
            "541350 Building Inspection Services",
            "423330 Roofing and Insulation Materials Supply",
            "423850 Janitorial Supplies",
            "424130 Restroom Paper Products",
            "423730 HVAC Supplies (filters)",
            "423840 Industrial (MRO) Supplies",
            "562998 Grease Trap Service",
            "561210 Facilities Support Services",
            "238910 Site Preparation Contractors",
            "541620 Environmental Consulting",
            "541611 Management Consulting",
        ],
        "nigp": ["918-31", "961-45", "910-52", "941-55"],
        "overview": ("Veteran-owned construction and facility services firm in Pharr, Texas. We support government agencies "
                     "and prime contractors in the Rio Grande Valley with roofing, spray foam insulation and roof coatings, "
                     "solar PV, building and construction inspections, facility supplies, grease trap service, and site and facility maintenance."),
        "core_competencies": [
            "Roofing: repairs, re-roofs, metal and low-slope systems, roof coatings and leak response",
            "Spray polyurethane foam (SPF): roofing, wall and attic insulation, and elastomeric coatings",
            "Solar PV: installation, module and racking work, O&M and installation QA (electrical work by Texas-licensed electricians)",
            "Inspections: roof condition surveys, building and facility inspections, USACE Three-Phase QC and SWPPP inspections",
            "Facility supplies and purchasing: janitorial supplies, restroom paper and soap, HVAC filters, roofing and insulation materials and other MRO items; vendor quotes, purchase orders and delivery tracking",
            "Grease trap cleaning and pumping for kitchens and cafeterias, with service logs and waste manifests",
            "General construction and facility repair, site and right-of-way maintenance, erosion control",
            "Project controls: pay-application review, job cost tracking, schedule and KPI reporting",
        ],
        "differentiators": [
            "U.S. Marine Corps veteran-owned",
            "9+ years in construction, solar installation and restoration operations, including solar installation foreman",
            "Certified Texas Contract Manager (CTCM)",
            "Excel and Tableau reporting; AI-assisted documentation with mandatory human review",
            "Based in Pharr; same-day coverage across the Valley with no mobilization fees",
        ],
        "past_performance": [
            "Operations manager, residential exterior and restoration contractor (2022 to present): scheduling, billing, job costing, vendor reconciliation and weekly KPI reporting",
            "Solar installation foreman (2019 to 2021): crew productivity, material usage, safety and quality records",
            "Apprentice electrician and project coordinator, restoration contractor: scheduling, compliance and inspection documentation",
            "U.S. Marine Corps bulk fuel specialist: logistics, inventory accountability and compliance reporting",
        ],
    }


def _sample_bids() -> list[dict]:
    today = date.today()
    return [
        dict(agency="SAMPLE - City of Pharr", solicitation_number="SAMPLE-RFQ-001", title="Construction QA inspection services, park pavilion (example record)",
             level="Texas Local", naics="541350", nigp="918-31", due_date=today + timedelta(days=14), estimated_value=18000),
        dict(agency="SAMPLE - USACE Galveston District", solicitation_number="SAMPLE-W912HY", title="CQC system manager support, RGV levee repairs (example record)",
             level="Federal", naics="541350", due_date=today + timedelta(days=30), estimated_value=9500),
        dict(agency="SAMPLE - Texas HHSC", solicitation_number="SAMPLE-HHS-1", title="Facility inspection services (example: shows the HHSC conflict flag)",
             level="Texas State", naics="541350", due_date=today + timedelta(days=21), estimated_value=40000),
    ]


# Public business listings found in research (no individual contact names).
PRIMES = [
    ("ProElectric LLC", "Electrical Contractor", "McAllen", "Directory listings show solar repair, batteries and generators."),
    ("Albarado Electric", "Electrical Contractor", "Mission", "Listing mentions solar troubleshooting."),
    ("RGV Solar Electric LLC", "Solar EPC", "Mission", "Local installer since 2019; former SunPower dealer."),
    ("Gallegos Electric Inc", "Electrical Contractor", "Brownsville", "Long-established; generator transfer switch work."),
    ("Solergy", "Solar EPC", "McAllen", "Residential installer since 2015; batteries."),
]


def default_checklist() -> dict:
    return {q: False for q in GO_NO_GO_QUESTIONS}


GO_NO_GO_QUESTIONS = [
    "Scope matches our NAICS / NIGP codes and capabilities",
    "We are registered in the required portal (SAM, CMBL, local)",
    "No HHSC / HHS funding or conflict of interest",
    "Required licenses held (TECL if electrical work is in scope)",
    "Insurance and bonding requirements can be met",
    "Pre-bid / site visit attended or not required",
    "Enough time to prepare a compliant response",
    "Price leaves an acceptable margin",
    "Past performance / references requirements can be met",
]


def seed_if_empty(db: Session) -> dict:
    counts = {}
    if db.scalar(select(func.count()).select_from(LaunchTask)) == 0:
        for cat, title, desc, cost, url, warning, order in LAUNCH_TASKS:
            status = "Active" if "Veteran Verification Letter" in title else "Not Started"
            db.add(LaunchTask(category=cat, title=title, description=desc, cost=cost, portal_url=url,
                              warning=warning, sort_order=order, status=status,
                              notes="Already held." if status == "Active" else ""))
        counts["launch_tasks"] = len(LAUNCH_TASKS)
    if db.scalar(select(func.count()).select_from(OutreachTemplate)) == 0:
        for name, channel, subject, body in TEMPLATES:
            db.add(OutreachTemplate(name=name, channel=channel, subject=subject, body=body))
        counts["templates"] = len(TEMPLATES)
    if db.scalar(select(func.count()).select_from(PrimeContact)) == 0:
        for company, ctype, city, notes in PRIMES:
            db.add(PrimeContact(company=company, company_type=ctype, city=city, notes=notes, stage="Research"))
        counts["prime_contacts"] = len(PRIMES)
    if db.scalar(select(func.count()).select_from(Solicitation)) == 0:
        for b in _sample_bids():
            db.add(Solicitation(**b, stage="Identified", checklist=default_checklist(), is_sample=True,
                                notes="Example record for testing; delete when you add real solicitations."))
        counts["solicitations"] = 3
    if db.get(CompanyProfile, 1) is None:
        db.add(CompanyProfile(id=1, data=_company_profile()))
        counts["company_profile"] = 1
    db.commit()
    return counts
