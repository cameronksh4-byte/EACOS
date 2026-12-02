# RGV CQA & Project Controls Toolkit

A local-first web app and command-line toolkit for a veteran-owned Construction Quality Assurance (CQA), Solar PV O&M and Project Controls firm in Pharr, Texas, serving Hidalgo, Cameron, Starr and Willacy counties.

Everything runs on your computer. Data lives in one SQLite file (`data/cqa.db`). Nothing is sent anywhere unless you turn on an AI provider for QC reports.

| Module | What it does |
|---|---|
| **Launch & Compliance** | Pre-loaded roadmap: HHS outside-employment approval, VVL, Form 05-904, Form 205, EIN, banking, SAM.gov, SBA VetCert, CMBL, VetHUB, TxDOT District 21, 10 RGV local portals, IVMF / CQM-C / OSHA 30 / NABCEP, insurance. Tracks status, target date, cost, portal, renewal and expiration. |
| **Bids** | Solicitation pipeline with micro-purchase labels, a 9-question go/no-go checklist, and an automatic **No-Go** on anything tied to HHSC/HHS. |
| **Prime CRM** | GCs, electrical contractors and solar EPCs, outreach stage, follow-up dates, and editable email / LinkedIn templates merged per contact. |
| **Daily QC Reports** | Field notes + photo filenames into a Daily QC & Deficiency Report: USACE Three-Phase Control, NEC / IBC / OSHA citations, severity, owner and closeout date. Uses Claude when a key is set, or an offline rule-based extractor. **Nothing is client-ready until a named reviewer finalizes it.** |
| **Pay-App Reconciliation** | Two CSVs in (AIA G703 pay app + field-verified % / vendor invoices). Deterministic variance math, front-loading flags, duplicate-invoice detection, unsupported stored materials, PDF/CSV out. No AI. |
| **Capability & Site** | One-page capability statement editor with PDF export, and a static `site/index.html` for Cloudflare Pages or Vercel. Lists only credentials marked **Active** in the tracker. |

---

## Setup on Windows (PowerShell)

You need **Python 3.11 or newer** (install from python.org and tick "Add python.exe to PATH").

```powershell
# 1. Open PowerShell in the folder that contains this README
cd C:\path\to\cqa-platform

# 2. Create and activate a virtual environment
py -3.11 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # lets this window run the activate script
.\.venv\Scripts\Activate.ps1

# 3. Install dependencies
python -m pip install --upgrade pip
pip install -r requirements.txt

# 4. Settings (optional: works offline with the defaults)
Copy-Item .env.example .env
notepad .env        # add ANTHROPIC_API_KEY to use Claude for QC reports

# 5. Create and seed the database
python -m backend.cli init

# 6. Start the dashboard, then open http://127.0.0.1:8000
python -m backend.cli serve
```

Next time, only steps 2 (activate) and 6 are needed. Press `Ctrl+C` to stop the server. API docs are at http://127.0.0.1:8000/docs.

On macOS or Linux, use `python3 -m venv .venv` and `source .venv/bin/activate`; everything else is the same.

### Run the tests

```powershell
python -m pytest
```

24 tests cover the reconciliation math (variance, threshold boundary, duplicates, stored materials, header aliases), every CRUD endpoint, the human-review gate, CSV/PDF exports, the QC extractor (including AI-failure fallback) and page rendering.

---

## Using it

### First steps in the dashboard
1. **Capability & Site**: fill in your name, phone, email, website, UEI and CAGE. Templates and the capability statement use these.
2. **Launch & Compliance**: change statuses as you go; they save instantly. Add target dates so they show on the dashboard.
3. **Bids**: delete the three `SAMPLE` records once you add real solicitations.

### QC reports and human review
1. **Daily QC Reports**: paste notes or a voice transcript, list photo filenames, and choose **Generate draft report**. The sample notes are pre-filled.
2. On the report page, fix any deficiency (severity, location, owner, close-by date, corrective action, citations) and save it.
3. Under **Human review and finalization**, tick each review flag once it's resolved, enter your name, and confirm the attestation. The app refuses to finalize if any flag, the reviewer name or the attestation is missing.
4. Draft PDFs are stamped **DRAFT: NOT CLIENT-READY**. Final PDFs show the reviewer and the date. To edit a final report, **Reopen** it; it goes back to Needs Review.

AI-suggested code citations are a starting point only. Verify each against the code edition your jurisdiction adopted; RGV cities do not all adopt the same NEC/IBC edition.

### AI providers (`.env`)
| `LLM_PROVIDER` | Behavior |
|---|---|
| `auto` (default) | Claude if `ANTHROPIC_API_KEY` is set, else an OpenAI-compatible endpoint if `OPENAI_API_KEY` and `OPENAI_MODEL` are set, else offline. |
| `anthropic` | Claude through the official Anthropic SDK with Pydantic structured outputs (`claude-opus-5-5`, effort `medium` by default). Server-side refusal fallback is enabled. |
| `openai` | Any OpenAI-compatible `/chat/completions` endpoint with a JSON schema. |
| `mock` | Offline keyword rules. Always used if an AI call fails, and the report says so in its review flags. |

### Reconciliation CSV formats
**A. Pay application (AIA G703 columns)**: `item_no, description, scheduled_value, work_completed_previous, work_completed_this_period, materials_presently_stored, retainage_pct`. Common G703 headers like "Scheduled Value" or "From Previous Application" also work.

**B. Field verification and invoices**: `item_no, field_verified_pct, vendor, invoice_number, invoice_date, invoice_amount, material_description`. Use one row per invoice; put `field_verified_pct` on at least one row per item.

| Flag | Meaning |
|---|---|
| `FRONT_LOADED` | Billed % exceeds field-verified % by more than the threshold (default 10 points, strictly greater). |
| `STORED_EXCEEDS_INVOICES` | Stored materials billed are more than the vendor invoices on file for that item. |
| `DUPLICATE_INVOICE` | Same vendor and the same invoice number after normalizing (`INV-000873` = `873`). |
| `POSSIBLE_DUPLICATE` | Same vendor and amount within 30 days under different invoice numbers. Confirm these are separate deliveries. |
| `OVER_100_PCT`, `NOT_VERIFIED`, `UNKNOWN_ITEM`, `DUPLICATE_SOV_ITEM`, `UNDERBILLED`, `CONFLICTING_FIELD_PCT` | As named. |

"Suggested withholding" adds up front-loaded billing and unsupported stored materials. It is a reviewer's starting point, not a payment decision.

### Command line
```powershell
python -m backend.cli recon data\samples\sample_pay_app_g703.csv data\samples\sample_field_verification_invoices.csv --out recon.pdf
python -m backend.cli qa data\samples\sample_field_notes.txt --project "Carport" --photos IMG_0412.jpg --out qc-draft.pdf
python -m backend.cli capability --out capability-statement.pdf
python -m backend.cli site                     # writes site\index.html and site\capability-statement.pdf
python -m backend.cli export tasks --out tasks.csv   # tasks | bids | primes
```

### Publish the static site
Run `python -m backend.cli site` (or **Generate static site** in the app). Then upload the `site` folder to Cloudflare Pages (Create project, Direct Upload, choose the folder) or Vercel (`vercel deploy site`). It is plain HTML with no build step.

---

## Project layout
```
backend/        FastAPI app (app/), CLI (cli.py)
  app/routers/  api.py (JSON API), pages.py (dashboard)
  app/services/ reconciliation, QC extraction, review rules, PDF/CSV/site rendering
frontend/       Jinja2 + HTMX templates, built Tailwind CSS, vendored htmx
templates/      PDF and site templates (QC report, reconciliation, capability statement, site)
site/           generated static website
data/           SQLite database (created on first run) and samples/
tests/          pytest suite
```

Tailwind is prebuilt into `frontend/static/app.css`. Rebuild only if you change templates (needs Node):
`npx tailwindcss@3.4.17 -c frontend/tailwind.config.js -i frontend/tailwind.input.css -o frontend/static/app.css --minify`

---

## Facts to verify before relying on them
The seed data marks items that need checking on the official site. The important ones:

- **34 Tex. Admin. Code § 20.158** (cited for the HHSC exclusion) could not be found. The exclusion is kept as a hard rule in the app; confirm the controlling rule with the HHS Ethics Office.
- **Veteran fee waiver and franchise-tax exemption**: the Comptroller's [veteran business page](https://comptroller.texas.gov/taxes/franchise/veteran-business.php) and the [SOS veterans page](https://www.sos.state.tx.us/corp/veterans.shtml) describe the 5-year exemption with the VVL and Form 05-904. The "SOSUpload" portal name in the original spec could not be confirmed.
- **Federal micro-purchase threshold** is **15,000** since October 1, 2025 ([FAR inflation adjustment](https://www.acquisition.gov/threshold-changes)), not 10,000. It's configurable as `FEDERAL_MPT`.
- **VetHUB** replaced the Texas HUB program by emergency rule in December 2025; check the final rule.
- **NIGP code descriptions** (918-31, 961-45, 910-52, 941-55) are as provided; confirm each in the NIGP list.
- **NAICS 238210** (electrical contractors) requires a TDLR Electrical Contractor License to perform electrical work in Texas.
